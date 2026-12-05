"""
Unit tests for app/services/schema_inspector.py — Phase 2.

All tests use real SQLite databases created in tmp_path.
No mocking of SQLite — we test against the actual engine.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from app.services.schema_inspector import (
    SchemaInspector,
    SchemaInfo,
    clear_cache,
    get_inspector,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_db(path: Path, ddl: str) -> Path:
    """Create a SQLite DB at path and run ddl statements."""
    conn = sqlite3.connect(str(path))
    conn.executescript(ddl)
    conn.commit()
    conn.close()
    return path


# ---------------------------------------------------------------------------
# Basic structure tests
# ---------------------------------------------------------------------------

def test_inspect_simple_table(tmp_path):
    db = _make_db(tmp_path / "t.sqlite", """
        CREATE TABLE employee (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            salary REAL
        );
    """)
    clear_cache()
    info = get_inspector().inspect("t", db)
    assert isinstance(info, SchemaInfo)
    assert "employee" in info.table_names()
    tbl = info.get_table("employee")
    assert tbl is not None
    col_names = tbl.column_names()
    assert "id" in col_names
    assert "name" in col_names
    assert "salary" in col_names


def test_primary_key_detected(tmp_path):
    db = _make_db(tmp_path / "pk.sqlite", """
        CREATE TABLE dept (
            dept_id INTEGER PRIMARY KEY,
            dept_name TEXT
        );
    """)
    clear_cache()
    info = get_inspector().inspect("pk", db)
    tbl = info.get_table("dept")
    assert tbl is not None
    assert "dept_id" in tbl.primary_key_columns
    pk_col = next(c for c in tbl.columns if c.name == "dept_id")
    assert pk_col.is_pk is True


def test_declared_types_preserved(tmp_path):
    db = _make_db(tmp_path / "types.sqlite", """
        CREATE TABLE item (
            id INTEGER PRIMARY KEY,
            label TEXT,
            price REAL,
            qty INTEGER,
            blob_data BLOB
        );
    """)
    clear_cache()
    info = get_inspector().inspect("types", db)
    tbl = info.get_table("item")
    type_map = {c.name: c.declared_type for c in tbl.columns}
    assert type_map["label"] == "TEXT"
    assert type_map["price"] == "REAL"
    assert type_map["qty"] == "INTEGER"
    assert type_map["blob_data"] == "BLOB"


def test_foreign_key_declared(tmp_path):
    db = _make_db(tmp_path / "fk.sqlite", """
        PRAGMA foreign_keys = ON;
        CREATE TABLE department (dept_id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE employee (
            emp_id INTEGER PRIMARY KEY,
            dept_id INTEGER REFERENCES department(dept_id),
            name TEXT
        );
    """)
    clear_cache()
    info = get_inspector().inspect("fk", db)
    tbl = info.get_table("employee")
    assert tbl is not None
    assert len(tbl.foreign_keys) == 1
    fk = tbl.foreign_keys[0]
    assert fk.from_column == "dept_id"
    assert fk.to_table == "department"
    assert fk.to_column == "dept_id"
    assert fk.source == "declared"


def test_multiple_tables(tmp_path):
    db = _make_db(tmp_path / "multi.sqlite", """
        CREATE TABLE a (id INTEGER PRIMARY KEY, val TEXT);
        CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER);
        CREATE TABLE c (id INTEGER PRIMARY KEY);
    """)
    clear_cache()
    info = get_inspector().inspect("multi", db)
    names = info.table_names()
    assert "a" in names
    assert "b" in names
    assert "c" in names
    assert len(names) == 3


def test_empty_database(tmp_path):
    db = tmp_path / "empty.sqlite"
    # Create empty DB (no tables)
    sqlite3.connect(str(db)).close()
    clear_cache()
    info = get_inspector().inspect("empty", db)
    assert info.tables == []
    assert info.table_names() == []


def test_sqlite_internal_tables_excluded(tmp_path):
    db = _make_db(tmp_path / "internal.sqlite", """
        CREATE TABLE real_table (id INTEGER PRIMARY KEY);
    """)
    clear_cache()
    info = get_inspector().inspect("internal", db)
    for t in info.table_names():
        assert not t.startswith("sqlite_"), f"Internal table leaked: {t}"


def test_missing_database_raises(tmp_path):
    missing = tmp_path / "does_not_exist.sqlite"
    clear_cache()
    with pytest.raises(FileNotFoundError):
        get_inspector().inspect("missing", missing)


def test_unreadable_database_raises(tmp_path):
    """A non-SQLite file should raise RuntimeError."""
    bad = tmp_path / "bad.sqlite"
    bad.write_bytes(b"this is not a sqlite file at all")
    clear_cache()
    with pytest.raises(RuntimeError):
        get_inspector().inspect("bad", bad)


# ---------------------------------------------------------------------------
# Cache tests
# ---------------------------------------------------------------------------

def test_cache_hit_returns_same_object(tmp_path):
    db = _make_db(tmp_path / "cache.sqlite", "CREATE TABLE x (id INTEGER PRIMARY KEY);")
    clear_cache()
    insp = SchemaInspector()
    info1 = insp.inspect("cache", db)
    info2 = insp.inspect("cache", db)
    # Same object from cache
    assert info1 is info2


def test_cache_invalidated_on_modification(tmp_path):
    db = _make_db(tmp_path / "mod.sqlite", "CREATE TABLE x (id INTEGER PRIMARY KEY);")
    clear_cache()
    insp = SchemaInspector()
    info1 = insp.inspect("mod", db)
    assert "x" in info1.table_names()

    # Modify the database
    time.sleep(0.05)  # ensure mtime differs
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE y (id INTEGER PRIMARY KEY);")
    conn.commit()
    conn.close()
    # Touch mtime explicitly
    db.touch()

    info2 = insp.inspect("mod", db)
    assert info1 is not info2
    assert "y" in info2.table_names()


def test_clear_cache_works(tmp_path):
    db = _make_db(tmp_path / "clr.sqlite", "CREATE TABLE z (id INTEGER PRIMARY KEY);")
    insp = SchemaInspector()
    info1 = insp.inspect("clr", db)
    clear_cache()
    info2 = insp.inspect("clr", db)
    # After clear, a fresh read must be done — objects differ
    assert info1 is not info2


# ---------------------------------------------------------------------------
# Composite PK
# ---------------------------------------------------------------------------

def test_composite_primary_key(tmp_path):
    db = _make_db(tmp_path / "cpk.sqlite", """
        CREATE TABLE enrollment (
            student_id INTEGER,
            course_id INTEGER,
            grade TEXT,
            PRIMARY KEY (student_id, course_id)
        );
    """)
    clear_cache()
    info = get_inspector().inspect("cpk", db)
    tbl = info.get_table("enrollment")
    assert "student_id" in tbl.primary_key_columns
    assert "course_id" in tbl.primary_key_columns


# ---------------------------------------------------------------------------
# Self-referencing FK
# ---------------------------------------------------------------------------

def test_self_referencing_fk(tmp_path):
    db = _make_db(tmp_path / "selfref.sqlite", """
        CREATE TABLE category (
            id INTEGER PRIMARY KEY,
            parent_id INTEGER REFERENCES category(id),
            name TEXT
        );
    """)
    clear_cache()
    info = get_inspector().inspect("selfref", db)
    tbl = info.get_table("category")
    assert len(tbl.foreign_keys) == 1
    fk = tbl.foreign_keys[0]
    assert fk.to_table == "category"
    assert fk.from_column == "parent_id"


# ---------------------------------------------------------------------------
# to_prompt_text safety
# ---------------------------------------------------------------------------

def test_prompt_text_no_filesystem_path(tmp_path):
    db = _make_db(tmp_path / "prompt.sqlite", "CREATE TABLE foo (id INTEGER PRIMARY KEY);")
    clear_cache()
    info = get_inspector().inspect("prompt", db)
    text = info.to_prompt_text()
    assert str(tmp_path) not in text, "Filesystem path leaked into prompt text"
    assert "prompt" in text   # db_id is included


def test_prompt_text_includes_fk(tmp_path):
    db = _make_db(tmp_path / "pfk.sqlite", """
        CREATE TABLE parent (id INTEGER PRIMARY KEY);
        CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES parent(id));
    """)
    clear_cache()
    info = get_inspector().inspect("pfk", db)
    text = info.to_prompt_text()
    assert "FK:" in text
    assert "parent_id" in text
