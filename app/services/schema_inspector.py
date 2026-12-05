"""
app/services/schema_inspector.py

Reads SQLite schema using sqlite_master, PRAGMA table_info, and
PRAGMA foreign_key_list. Caches results by (db_path, mtime, size).
Never guesses schema — only reports what SQLite actually declares.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class ColumnInfo:
    name: str
    declared_type: str          # e.g. "INTEGER", "TEXT", "REAL", ""
    is_pk: bool = False
    not_null: bool = False
    default_value: str | None = None


@dataclass
class ForeignKeyInfo:
    from_column: str
    to_table: str
    to_column: str
    source: str = "declared"    # "declared" | "inferred" | "tables_json"


@dataclass
class TableInfo:
    name: str
    columns: list[ColumnInfo] = field(default_factory=list)
    primary_key_columns: list[str] = field(default_factory=list)
    foreign_keys: list[ForeignKeyInfo] = field(default_factory=list)

    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]

    def has_column(self, name: str) -> bool:
        return any(c.name.lower() == name.lower() for c in self.columns)


@dataclass
class SchemaInfo:
    db_id: str
    db_path: str
    tables: list[TableInfo] = field(default_factory=list)

    def table_names(self) -> list[str]:
        return [t.name for t in self.tables]

    def column_map(self) -> dict[str, set[str]]:
        return {table.name: {column.name for column in table.columns} for table in self.tables}

    def get_table(self, name: str) -> TableInfo | None:
        for t in self.tables:
            if t.name.lower() == name.lower():
                return t
        return None

    def to_prompt_text(self, max_tables: int = 30) -> str:
        """Safe serialization for LLM prompts — no filesystem paths."""
        lines = [f"Database: {self.db_id}"]
        for tbl in self.tables[:max_tables]:
            col_parts = []
            for c in tbl.columns:
                pk = " PK" if c.is_pk else ""
                col_parts.append(f"{c.name} {c.declared_type}{pk}".strip())
            lines.append(f"  {tbl.name}({', '.join(col_parts)})")
            for fk in tbl.foreign_keys:
                lines.append(
                    f"    FK: {tbl.name}.{fk.from_column} -> "
                    f"{fk.to_table}.{fk.to_column} [{fk.source}]"
                )
        if len(self.tables) > max_tables:
            lines.append(f"  ... ({len(self.tables) - max_tables} more tables omitted)")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

@dataclass
class _CacheKey:
    path: str
    mtime: float
    size: int


_cache: dict[str, tuple[_CacheKey, SchemaInfo]] = {}
_cache_lock = threading.Lock()


def _get_file_key(path: Path) -> _CacheKey:
    stat = path.stat()
    return _CacheKey(path=str(path), mtime=stat.st_mtime, size=stat.st_size)


# ---------------------------------------------------------------------------
# Inspector
# ---------------------------------------------------------------------------

class SchemaInspector:
    """Reads and caches SQLite schema. Never guesses — always reads from SQLite."""

    def inspect(self, db_id: str, db_path: Path) -> SchemaInfo:
        """
        Return SchemaInfo for the given database.
        Uses cache keyed on (path, mtime, size); re-reads on any change.
        Raises RuntimeError if the database cannot be opened or read.
        """
        if not db_path.exists():
            raise FileNotFoundError(f"Database file not found: {db_path}")

        key = _get_file_key(db_path)

        with _cache_lock:
            cached = _cache.get(db_id)
            if cached is not None:
                cached_key, schema = cached
                if (cached_key.mtime == key.mtime
                        and cached_key.size == key.size
                        and cached_key.path == key.path):
                    logger.debug("Schema cache hit for %s", db_id)
                    return schema

        schema = self._read_schema(db_id, db_path)

        with _cache_lock:
            _cache[db_id] = (key, schema)

        return schema

    def _read_schema(self, db_id: str, db_path: Path) -> SchemaInfo:
        """Read schema from SQLite — no network, no guessing."""
        uri = f"file:{db_path}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True)
        except sqlite3.OperationalError as exc:
            raise RuntimeError(f"Cannot open database '{db_id}': {exc}") from exc

        try:
            conn.execute("PRAGMA query_only = ON")
            tables = self._read_tables(conn)
        except sqlite3.DatabaseError as exc:
            conn.close()
            raise RuntimeError(f"Cannot read schema for '{db_id}': {exc}") from exc
        finally:
            conn.close()

        return SchemaInfo(db_id=db_id, db_path=str(db_path), tables=tables)

    def _read_tables(self, conn: sqlite3.Connection) -> list[TableInfo]:
        """Read all user tables (excluding sqlite_ internals)."""
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        table_names = [row[0] for row in cursor.fetchall()]

        tables = []
        for name in table_names:
            tbl = self._read_table(conn, name)
            tables.append(tbl)
        return tables

    def _read_table(self, conn: sqlite3.Connection, table_name: str) -> TableInfo:
        """Read columns and foreign keys for one table."""
        columns = self._read_columns(conn, table_name)
        pk_cols = [c.name for c in columns if c.is_pk]
        fks = self._read_foreign_keys(conn, table_name)
        return TableInfo(
            name=table_name,
            columns=columns,
            primary_key_columns=pk_cols,
            foreign_keys=fks,
        )

    def _read_columns(self, conn: sqlite3.Connection, table_name: str) -> list[ColumnInfo]:
        """PRAGMA table_info returns: cid, name, type, notnull, dflt_value, pk."""
        cursor = conn.execute(f"PRAGMA table_info({_quote_identifier(table_name)})")
        cols = []
        for row in cursor.fetchall():
            _cid, name, typ, notnull, dflt, pk = row
            cols.append(ColumnInfo(
                name=name,
                declared_type=typ or "",
                is_pk=bool(pk),
                not_null=bool(notnull),
                default_value=dflt,
            ))
        return cols

    def _read_foreign_keys(
        self, conn: sqlite3.Connection, table_name: str
    ) -> list[ForeignKeyInfo]:
        """PRAGMA foreign_key_list returns: id, seq, table, from, to, ..."""
        cursor = conn.execute(
            f"PRAGMA foreign_key_list({_quote_identifier(table_name)})"
        )
        fks = []
        for row in cursor.fetchall():
            _id, _seq, to_table, from_col, to_col = row[0], row[1], row[2], row[3], row[4]
            fks.append(ForeignKeyInfo(
                from_column=from_col,
                to_table=to_table,
                to_column=to_col,
                source="declared",
            ))
        return fks


def _quote_identifier(name: str) -> str:
    """Minimal safe quoting for PRAGMA calls — only table names from sqlite_master."""
    # names come from sqlite_master (trusted), but we still sanitize
    return '"' + name.replace('"', '""') + '"'


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_inspector = SchemaInspector()


def get_inspector() -> SchemaInspector:
    return _inspector


def clear_cache() -> None:
    """Clear the schema cache (for testing)."""
    with _cache_lock:
        _cache.clear()
