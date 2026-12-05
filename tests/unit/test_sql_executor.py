"""
Unit tests for sql_executor.py — Phase 3.
Tests read-only execution, row cap, timeout, missing DB, and no-modification guarantee.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from app.core.errors import AppError, ErrorCode
from app.services.sql_executor import execute_read_only, ExecutionResult


def _make_db(path: Path, ddl: str, data_sql: str = "") -> Path:
    conn = sqlite3.connect(str(path))
    conn.executescript(ddl)
    if data_sql:
        conn.executescript(data_sql)
    conn.commit()
    conn.close()
    return path


# ---------------------------------------------------------------------------
# Basic execution
# ---------------------------------------------------------------------------

def test_simple_select_returns_rows(tmp_path):
    db = _make_db(tmp_path / "e.sqlite",
                  "CREATE TABLE t (id INTEGER, val TEXT);",
                  "INSERT INTO t VALUES (1,'a'),(2,'b'),(3,'c');")
    result = execute_read_only("SELECT id, val FROM t ORDER BY id", db)
    assert isinstance(result, ExecutionResult)
    assert result.columns == ["id", "val"]
    assert result.rows == [[1, "a"], [2, "b"], [3, "c"]]
    assert result.row_count == 3
    assert not result.truncated


def test_columns_match_query(tmp_path):
    db = _make_db(tmp_path / "c.sqlite", "CREATE TABLE t (x INTEGER, y TEXT, z REAL);",
                  "INSERT INTO t VALUES (1,'hello',3.14);")
    result = execute_read_only("SELECT z, x FROM t", db)
    assert result.columns == ["z", "x"]


def test_empty_result_set(tmp_path):
    db = _make_db(tmp_path / "empty.sqlite", "CREATE TABLE t (id INTEGER);")
    result = execute_read_only("SELECT * FROM t", db)
    assert result.rows == []
    assert result.row_count == 0
    assert not result.truncated


# ---------------------------------------------------------------------------
# Row cap
# ---------------------------------------------------------------------------

def test_row_cap_truncates(tmp_path):
    db = tmp_path / "big.sqlite"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE t (id INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(1, 51)])
    conn.commit()
    conn.close()
    result = execute_read_only("SELECT * FROM t", db, max_rows=10)
    assert result.row_count == 10
    assert result.truncated is True
    result = execute_read_only("SELECT * FROM t", db, max_rows=10)
    assert result.row_count == 10
    assert result.truncated is True


def test_exact_row_cap_not_truncated(tmp_path):
    db = _make_db(tmp_path / "exact.sqlite",
                  "CREATE TABLE t (id INTEGER);",
                  "INSERT INTO t VALUES (1),(2),(3);")
    result = execute_read_only("SELECT * FROM t", db, max_rows=3)
    assert result.row_count == 3
    assert not result.truncated


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------

def test_missing_database_raises(tmp_path):
    with pytest.raises(AppError) as exc_info:
        execute_read_only("SELECT 1", tmp_path / "missing.sqlite")
    assert exc_info.value.code == ErrorCode.DATABASE_NOT_FOUND


def test_bad_sql_raises_read_error(tmp_path):
    db = _make_db(tmp_path / "b.sqlite", "CREATE TABLE t (id INTEGER);")
    with pytest.raises(AppError) as exc_info:
        execute_read_only("SELECT * FROM nonexistent_table_xyz", db)
    assert exc_info.value.code == ErrorCode.DATABASE_READ_ERROR


# ---------------------------------------------------------------------------
# Read-only guarantee: no writes possible
# ---------------------------------------------------------------------------

def test_write_attempt_raises(tmp_path):
    """Even if a write SQL somehow slips through validation, the executor must refuse it."""
    db = _make_db(tmp_path / "ro.sqlite",
                  "CREATE TABLE t (id INTEGER);",
                  "INSERT INTO t VALUES (1);")
    # Try to execute a write directly — the read-only URI must block it
    with pytest.raises((AppError, Exception)):
        execute_read_only("INSERT INTO t VALUES (99)", db)

    # Verify the row count is unchanged
    conn = sqlite3.connect(str(db))
    count = conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    conn.close()
    assert count == 1, "Write must NOT have succeeded"


def test_database_not_modified_after_query(tmp_path):
    db = _make_db(tmp_path / "nm.sqlite",
                  "CREATE TABLE t (id INTEGER);",
                  "INSERT INTO t VALUES (10);")
    before = db.stat().st_mtime
    time.sleep(0.05)
    execute_read_only("SELECT * FROM t", db)
    after = db.stat().st_mtime
    assert before == after, "Database file must not be modified by read-only query"


# ---------------------------------------------------------------------------
# Latency field
# ---------------------------------------------------------------------------

def test_latency_recorded(tmp_path):
    db = _make_db(tmp_path / "lat.sqlite", "CREATE TABLE t (id INTEGER);",
                  "INSERT INTO t VALUES (1);")
    result = execute_read_only("SELECT * FROM t", db)
    assert result.latency_ms >= 0
    assert isinstance(result.latency_ms, float)


# ---------------------------------------------------------------------------
# Timeout
# ---------------------------------------------------------------------------

def test_timeout_raises(tmp_path):
    """
    A query that generates a very large cross-join should exceed a 1-second timeout.
    Uses WITH RECURSIVE to create 1000 rows without generate_series.
    """
    db = tmp_path / "timeout.sqlite"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE big (x INTEGER)")
    conn.executemany("INSERT INTO big VALUES (?)", [(i,) for i in range(1000)])
    conn.commit()
    conn.close()

    with pytest.raises(AppError) as exc_info:
        execute_read_only(
            "SELECT a.x, b.x, c.x FROM big a, big b, big c",
            db,
            timeout_seconds=1,
            max_rows=9999999,
        )
    assert exc_info.value.code == ErrorCode.QUERY_TIMEOUT

    with pytest.raises(AppError) as exc_info:
        execute_read_only(
            "SELECT a.x, b.x, c.x FROM big a, big b, big c",
            db,
            timeout_seconds=1,
            max_rows=9999999,
        )
    assert exc_info.value.code == ErrorCode.QUERY_TIMEOUT
