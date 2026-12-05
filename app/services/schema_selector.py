"""
app/services/schema_selector.py

Selects relevant tables/columns and computes evidence-based join paths.
Uses a lightweight adjacency graph with Breadth-First Search (BFS).
No heavy external graph libraries — purely stdlib collections.
"""
from __future__ import annotations

import collections
import functools
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.services.schema_inspector import ForeignKeyInfo, SchemaInfo, TableInfo


@dataclass
class JoinEdge:
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    source: str = "declared"    # "declared" | "inferred" | "tables_json"

    def sql_clause(self) -> str:
        return f"{self.from_table}.{self.from_column} = {self.to_table}.{self.to_column}"


@dataclass
class JoinPath:
    edges: list[JoinEdge] = field(default_factory=list)

    @property
    def tables(self) -> list[str]:
        t = []
        for e in self.edges:
            if e.from_table not in t:
                t.append(e.from_table)
            if e.to_table not in t:
                t.append(e.to_table)
        return t

    def is_connected(self) -> bool:
        return len(self.edges) > 0 or len(self.tables) <= 1


class SchemaGraph:
    """
    Adjacency graph representing database tables and foreign-key edges.
    Supports BFS shortest path finding between tables.
    """

    def __init__(self, schema: SchemaInfo) -> None:
        self.schema = schema
        self.adj: dict[str, list[JoinEdge]] = collections.defaultdict(list)
        self._build_graph()

    def _build_graph(self) -> None:
        for table in self.schema.tables:
            # ensure every table is a known node
            _ = self.adj[table.name.lower()]
            for fk in table.foreign_keys:
                from_tbl = table.name.lower()
                to_tbl = fk.to_table.lower()

                edge_forward = JoinEdge(
                    from_table=table.name,
                    from_column=fk.from_column,
                    to_table=fk.to_table,
                    to_column=fk.to_column,
                    source=fk.source,
                )
                self.adj[from_tbl].append(edge_forward)

                # Undirected edge for traversal (bidirectional join)
                edge_backward = JoinEdge(
                    from_table=fk.to_table,
                    from_column=fk.to_column,
                    to_table=table.name,
                    to_column=fk.from_column,
                    source=fk.source,
                )
                self.adj[to_tbl].append(edge_backward)

    def find_shortest_path(self, start_table: str, target_table: str) -> JoinPath | None:
        """BFS shortest join path between start_table and target_table."""
        start = start_table.lower()
        target = target_table.lower()

        if start == target:
            return JoinPath(edges=[])

        if start not in self.adj or target not in self.adj:
            return None

        queue = collections.deque([(start, [])])
        visited = {start}

        while queue:
            current, path = queue.popleft()
            if current == target:
                return JoinPath(edges=path)

            for edge in self.adj[current]:
                neighbor = edge.to_table.lower()
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, path + [edge]))

        return None

    def find_all_paths(
        self, start_table: str, target_table: str, max_depth: int = 4
    ) -> list[JoinPath]:
        """Find all acyclic join paths between two tables up to max_depth."""
        start = start_table.lower()
        target = target_table.lower()
        results: list[JoinPath] = []

        def dfs(curr: str, path: list[JoinEdge], visited: set[str]):
            if len(path) > max_depth:
                return
            if curr == target:
                results.append(JoinPath(edges=list(path)))
                return
            for edge in self.adj[curr]:
                nxt = edge.to_table.lower()
                if nxt not in visited:
                    visited.add(nxt)
                    path.append(edge)
                    dfs(nxt, path, visited)
                    path.pop()
                    visited.remove(nxt)

        dfs(start, [], {start})
        return results

    def connect_tables(self, tables: list[str]) -> list[JoinEdge]:
        """
        Given a set of relevant tables, find minimal connecting join edges (Steiner-like via BFS).
        """
        if len(tables) <= 1:
            return []

        connected_edges: list[JoinEdge] = []
        visited_tables = {tables[0].lower()}

        for tbl in tables[1:]:
            tbl_lower = tbl.lower()
            if tbl_lower in visited_tables:
                continue

            # Find shortest path from tbl to any already visited table
            best_path: JoinPath | None = None
            for v_tbl in visited_tables:
                p = self.find_shortest_path(tbl, v_tbl)
                if p is not None:
                    if best_path is None or len(p.edges) < len(best_path.edges):
                        best_path = p

            if best_path is not None:
                for edge in best_path.edges:
                    if edge not in connected_edges:
                        connected_edges.append(edge)
                    visited_tables.add(edge.from_table.lower())
                    visited_tables.add(edge.to_table.lower())

        return connected_edges


# ---------------------------------------------------------------------------
# Schema Selector
# ---------------------------------------------------------------------------

@dataclass
class SelectedSchema:
    relevant_tables: list[str]
    relevant_columns: dict[str, list[str]]
    join_edges: list[JoinEdge]
    ambiguous_paths: bool = False


# def select_relevant_schema(question: str, schema: SchemaInfo) -> SelectedSchema:
#     """
#     Identify relevant tables and columns via lexical token matching and join path expansion.
#     """
#     tokens = set(re.findall(r"\b\w+\b", question.lower()))

#     matched_tables: set[str] = set()
#     matched_columns: dict[str, list[str]] = collections.defaultdict(list)

#     for tbl in schema.tables:
#         t_name = tbl.name.lower()
#         # Direct table name mention
#         if t_name in tokens or any(t_name in tok for tok in tokens):
#             matched_tables.add(tbl.name)

#         # Check column mentions
#         for col in tbl.columns:
#             c_name = col.name.lower()
#             if c_name in tokens or any(c_name in tok for tok in tokens):
#                 matched_tables.add(tbl.name)
#                 matched_columns[tbl.name].append(col.name)

#     # If no tables directly matched, take all tables up to a conservative limit (e.g., 5)
#     if not matched_tables:
#         matched_tables = set(schema.table_names()[:5])

#     graph = SchemaGraph(schema)
#     join_edges = graph.connect_tables(list(matched_tables))

#     # Add intermediate tables from join paths to relevant_tables
#     all_needed_tables = set(matched_tables)
#     for edge in join_edges:
#         all_needed_tables.add(edge.from_table)
#         all_needed_tables.add(edge.to_table)

#     # Ensure all included tables have their primary keys and foreign keys in relevant_columns
#     final_cols: dict[str, list[str]] = {}
#     for t_name in all_needed_tables:
#         t_info = schema.get_table(t_name)
#         if t_info:
#             cols = set(matched_columns.get(t_name, []))
#             # Always include primary keys
#             cols.update(t_info.primary_key_columns)
#             # Include FK columns
#             for fk in t_info.foreign_keys:
#                 cols.add(fk.from_column)
#             # If still empty, include all table columns
#             if not cols:
#                 cols.update(t_info.column_names())
#             final_cols[t_name] = sorted(cols)

#     return SelectedSchema(
#         relevant_tables=sorted(all_needed_tables),
#         relevant_columns=final_cols,
#         join_edges=join_edges,
#         ambiguous_paths=False,
#     )

_GENERIC_WORDS = {"average","avg","mean","sum","total","count","number","maximum","minimum","max",
  "min","most","least","highest","lowest","largest","smallest","top","all","each","every","many"}


def _norm(word: str) -> str:
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _name_forms(name: str) -> set[str]:
    """Normalised name plus its underscore parts (len >= 3): Has_Pet -> {has_pet, has, pet}."""
    full = _norm(name)
    parts = {_norm(p) for p in re.split(r"[^A-Za-z0-9]+", name) if len(p) >= 3}
    return {full} | parts


_VALUE_LIMIT = 1000
_STOP_VALUES = {"the","and","for","all","not","who","how","what","that","with","from","are","has","have",
                "give","find","list","show","name","number","none","null"}


def _phrase(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


@functools.lru_cache(maxsize=32)
def _value_index(db_path, mtime, columns):
    index = {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        for table, column in columns:
            try:
                rows = conn.execute(f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL LIMIT {_VALUE_LIMIT + 1}').fetchall()
            except sqlite3.Error:
                continue
            if len(rows) > _VALUE_LIMIT:
                continue
            for (value,) in rows:
                if isinstance(value, str) and 3 <= len(value) <= 40:
                    key = _phrase(value)
                    if key and key not in _STOP_VALUES:
                        index.setdefault(key, set()).add(table)
    finally:
        conn.close()
    return {k: frozenset(v) for k, v in index.items()}


def _tables_with_matching_values(question, schema):
    path = Path(schema.db_path)
    if not path.exists():
        return set()
    columns = tuple((t.name, c.name) for t in schema.tables for c in t.columns
                    if not c.declared_type or any(k in c.declared_type.upper() for k in ("CHAR", "TEXT", "CLOB")))
    index = _value_index(str(path), path.stat().st_mtime, columns)
    words = re.findall(r"[a-z0-9]+", question.lower())
    grams = {" ".join(words[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)}
    found = set()
    for gram in grams:
        found |= index.get(gram, frozenset())
    return found


def select_relevant_schema(question: str, schema: SchemaInfo) -> SelectedSchema:
    tokens = {_norm(t) for t in re.findall(r"[A-Za-z0-9]+", question)}
    column_tokens = tokens - {_norm(w) for w in _GENERIC_WORDS}
    matched_tables: set[str] = set()
    for tbl in schema.tables:
        if _name_forms(tbl.name) & tokens:
            matched_tables.add(tbl.name)
        for col in tbl.columns:
            if len(col.name) >= 3 and _name_forms(col.name) & column_tokens:
                matched_tables.add(tbl.name)
                break
    matched_tables |= _tables_with_matching_values(question, schema)
    if not matched_tables:                       # no guessing of "first 5 tables"
        matched_tables = set(schema.table_names())

    graph = SchemaGraph(schema)
    join_edges = graph.connect_tables(sorted(matched_tables))   # sorted -> deterministic
    all_needed = set(matched_tables)
    for e in join_edges:
        all_needed.add(e.from_table)
        all_needed.add(e.to_table)

    final_cols = {}
    for t in all_needed:
        info = schema.get_table(t)
        if info:
            final_cols[t] = info.column_names()      # ALL columns of every selected table

    return SelectedSchema(relevant_tables=sorted(all_needed), relevant_columns=final_cols,
                          join_edges=join_edges, ambiguous_paths=False)
