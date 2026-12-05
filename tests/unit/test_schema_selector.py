"""
Unit tests for schema_selector.py — Phase 7.
Tests all required join topology cases from PLAN.md §6:
- One direct foreign key
- Two-hop join
- Multiple possible paths
- Self-referencing relationship
- Disconnected tables
"""
from __future__ import annotations

import sqlite3

import pytest

from app.services.schema_inspector import (
    ColumnInfo,
    ForeignKeyInfo,
    SchemaInfo,
    TableInfo,
)
from app.services.schema_selector import SchemaGraph, _norm, select_relevant_schema
from app.services.schema_inspector import get_inspector


def _make_schema(tables: list[TableInfo]) -> SchemaInfo:
    return SchemaInfo(db_id="test_db", db_path="dummy.sqlite", tables=tables)


def test_one_direct_fk():
    # dept -> emp
    dept = TableInfo(name="dept", columns=[ColumnInfo("id", "INT", is_pk=True)])
    emp = TableInfo(
        name="emp",
        columns=[ColumnInfo("id", "INT", is_pk=True), ColumnInfo("dept_id", "INT")],
        foreign_keys=[ForeignKeyInfo("dept_id", "dept", "id")],
    )
    schema = _make_schema([dept, emp])
    graph = SchemaGraph(schema)

    path = graph.find_shortest_path("emp", "dept")
    assert path is not None
    assert len(path.edges) == 1
    assert path.edges[0].from_table.lower() == "emp"
    assert path.edges[0].to_table.lower() == "dept"


def test_two_hop_join():
    # customer -> order -> item
    cust = TableInfo(name="customer", columns=[ColumnInfo("cust_id", "INT", is_pk=True)])
    order = TableInfo(
        name="order",
        columns=[ColumnInfo("order_id", "INT", is_pk=True), ColumnInfo("cust_id", "INT")],
        foreign_keys=[ForeignKeyInfo("cust_id", "customer", "cust_id")],
    )
    item = TableInfo(
        name="item",
        columns=[ColumnInfo("item_id", "INT", is_pk=True), ColumnInfo("order_id", "INT")],
        foreign_keys=[ForeignKeyInfo("order_id", "order", "order_id")],
    )
    schema = _make_schema([cust, order, item])
    graph = SchemaGraph(schema)

    path = graph.find_shortest_path("customer", "item")
    assert path is not None
    assert len(path.edges) == 2
    edge_tables = [(e.from_table.lower(), e.to_table.lower()) for e in path.edges]
    assert ("customer", "order") in edge_tables or ("order", "customer") in edge_tables
    assert ("order", "item") in edge_tables or ("item", "order") in edge_tables


def test_multiple_possible_paths():
    # A -> B -> D and A -> C -> D
    A = TableInfo(name="A", columns=[ColumnInfo("id", "INT", is_pk=True)])
    B = TableInfo(name="B", columns=[ColumnInfo("id", "INT", is_pk=True), ColumnInfo("a_id", "INT")],
                  foreign_keys=[ForeignKeyInfo("a_id", "A", "id")])
    C = TableInfo(name="C", columns=[ColumnInfo("id", "INT", is_pk=True), ColumnInfo("a_id", "INT")],
                  foreign_keys=[ForeignKeyInfo("a_id", "A", "id")])
    D = TableInfo(name="D", columns=[ColumnInfo("id", "INT", is_pk=True), ColumnInfo("b_id", "INT"), ColumnInfo("c_id", "INT")],
                  foreign_keys=[ForeignKeyInfo("b_id", "B", "id"), ForeignKeyInfo("c_id", "C", "id")])

    schema = _make_schema([A, B, C, D])
    graph = SchemaGraph(schema)

    paths = graph.find_all_paths("A", "D")
    assert len(paths) >= 2


def test_self_referencing_relationship():
    emp = TableInfo(
        name="employee",
        columns=[ColumnInfo("id", "INT", is_pk=True), ColumnInfo("manager_id", "INT")],
        foreign_keys=[ForeignKeyInfo("manager_id", "employee", "id")],
    )
    schema = _make_schema([emp])
    graph = SchemaGraph(schema)
    path = graph.find_shortest_path("employee", "employee")
    assert path is not None
    assert len(path.edges) == 0  # same table, 0 edges needed


def test_disconnected_tables():
    t1 = TableInfo(name="island1", columns=[ColumnInfo("id", "INT", is_pk=True)])
    t2 = TableInfo(name="island2", columns=[ColumnInfo("id", "INT", is_pk=True)])
    schema = _make_schema([t1, t2])
    graph = SchemaGraph(schema)

    path = graph.find_shortest_path("island1", "island2")
    assert path is None


def test_select_relevant_schema_matching():
    dept = TableInfo(name="department", columns=[ColumnInfo("dept_id", "INT", is_pk=True), ColumnInfo("budget", "REAL")])
    emp = TableInfo(
        name="employee",
        columns=[ColumnInfo("emp_id", "INT", is_pk=True), ColumnInfo("dept_id", "INT"), ColumnInfo("salary", "REAL")],
        foreign_keys=[ForeignKeyInfo("dept_id", "department", "dept_id")],
    )
    schema = _make_schema([dept, emp])

    res = select_relevant_schema("What is the average salary in the department?", schema)
    assert "employee" in res.relevant_tables
    assert "department" in res.relevant_tables
    assert len(res.join_edges) >= 1


def test_generic_operation_words_do_not_match_column_names():
    schema = _make_schema([
        TableInfo(name="stadium", columns=[ColumnInfo("StadiumId", "INT"), ColumnInfo("Average", "REAL")]),
        TableInfo(name="singer", columns=[ColumnInfo("SingerId", "INT"), ColumnInfo("Age", "INT")]),
        TableInfo(name="concert", columns=[ColumnInfo("ConcertId", "INT")]),
        TableInfo(name="singer_in_concert", columns=[ColumnInfo("SingerId", "INT"), ColumnInfo("ConcertId", "INT")]),
    ])

    res = select_relevant_schema(
        "What is the average and maximum age of all singers?",
        schema,
    )

    assert "stadium" not in res.relevant_tables
    assert "concert" not in res.relevant_tables
    assert "singer" in res.relevant_tables
    assert "Age" in res.relevant_columns["singer"]


@pytest.fixture
def world_like_schema(tmp_path):
    db_path = tmp_path / "world_like.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE city (id INTEGER PRIMARY KEY, name TEXT, country_code TEXT);
        CREATE TABLE country (code TEXT PRIMARY KEY, name TEXT, government_form TEXT);
        CREATE TABLE countrylanguage (country_code TEXT, language TEXT);
        INSERT INTO city VALUES (1, 'London', 'GBR'), (2, 'Paris', 'FRA');
        INSERT INTO country VALUES ('GBR', 'United Kingdom', 'Constitutional Monarchy'),
                                  ('FRA', 'France', 'Republic');
        INSERT INTO countrylanguage VALUES ('GBR', 'English'), ('FRA', 'French');
        """
    )
    conn.commit()
    conn.close()
    return get_inspector().inspect("world_like", db_path)


def test_question_values_select_language_table_and_column(world_like_schema):
    res = select_relevant_schema(
        "Give the names of nations that speak both English and French.",
        world_like_schema,
    )
    assert "countrylanguage" in res.relevant_tables
    assert "language" in {name.lower() for name in res.relevant_columns["countrylanguage"]}


def test_plural_question_selects_only_named_table(world_like_schema):
    res = select_relevant_schema("How many cities are there?", world_like_schema)
    assert res.relevant_tables == ["city"]


def test_value_question_selects_country_table(world_like_schema):
    res = select_relevant_schema(
        "Which countries have a republic as their form of government?",
        world_like_schema,
    )
    assert "country" in res.relevant_tables


@pytest.mark.parametrize(
    ("word", "expected"),
    [("cities", "city"), ("countries", "country"), ("pets", "pet"), ("class", "class")],
)
def test_plural_normalization(word, expected):
    assert _norm(word) == expected
