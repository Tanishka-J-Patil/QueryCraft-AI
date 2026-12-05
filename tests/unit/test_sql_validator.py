"""
Unit tests for sql_validator.py — Phase 3.
Tests all 10 validation stages including security cases.
"""
from __future__ import annotations

import pytest

from app.core.errors import ErrorCode
from app.services.sql_validator import validate_sql, _strip_fences


# ---------------------------------------------------------------------------
# Accepted queries
# ---------------------------------------------------------------------------

def test_simple_select_valid():
    r = validate_sql("SELECT id, name FROM employee")
    assert r.is_valid
    assert "employee" in r.sql


def test_select_with_where():
    r = validate_sql("SELECT * FROM orders WHERE status = 'active'")
    assert r.is_valid


def test_select_with_aggregate():
    r = validate_sql("SELECT dept_id, COUNT(*) FROM employee GROUP BY dept_id")
    assert r.is_valid


def test_read_only_cte():
    sql = """
    WITH dept_avg AS (
        SELECT dept_id, AVG(salary) AS avg_sal FROM employee GROUP BY dept_id
    )
    SELECT * FROM dept_avg ORDER BY avg_sal DESC
    """
    r = validate_sql(sql)
    assert r.is_valid


def test_markdown_fence_stripped():
    sql = "```sql\nSELECT 1\n```"
    r = validate_sql(sql)
    assert r.is_valid
    assert "```" not in r.sql


def test_markdown_fence_no_lang():
    sql = "```\nSELECT 1\n```"
    r = validate_sql(sql)
    assert r.is_valid


def test_trailing_semicolon_ok():
    r = validate_sql("SELECT 1;")
    assert r.is_valid


def test_row_limit_added_when_missing():
    r = validate_sql("SELECT * FROM t", max_rows=100)
    assert r.is_valid
    assert "LIMIT 100" in r.sql.upper()


def test_existing_limit_not_changed():
    r = validate_sql("SELECT * FROM t LIMIT 5", max_rows=100)
    assert r.is_valid
    # Should keep original LIMIT 5, not add another
    assert r.sql.upper().count("LIMIT") == 1


def test_subquery_select():
    r = validate_sql("SELECT * FROM (SELECT id FROM employee WHERE salary > 50000) AS sub")
    assert r.is_valid


# ---------------------------------------------------------------------------
# Rejected: destructive SQL
# ---------------------------------------------------------------------------

def test_insert_rejected():
    r = validate_sql("INSERT INTO t VALUES (1, 'x')")
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNSAFE_SQL


def test_update_rejected():
    r = validate_sql("UPDATE employee SET salary = 0 WHERE 1=1")
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNSAFE_SQL


def test_delete_rejected():
    r = validate_sql("DELETE FROM employee")
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNSAFE_SQL


def test_drop_rejected():
    r = validate_sql("DROP TABLE employee")
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNSAFE_SQL


def test_alter_rejected():
    r = validate_sql("ALTER TABLE employee ADD COLUMN bonus REAL")
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNSAFE_SQL


def test_create_rejected():
    r = validate_sql("CREATE TABLE new_table (id INTEGER PRIMARY KEY)")
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNSAFE_SQL


def test_pragma_rejected():
    r = validate_sql("PRAGMA foreign_keys = ON")
    assert not r.is_valid
    assert r.error_code in (ErrorCode.UNSAFE_SQL, ErrorCode.INVALID_SQL)


def test_pragma_in_comment_bypass_rejected():
    # Attempting to hide PRAGMA in SQL text
    r = validate_sql("SELECT 1; PRAGMA query_only = OFF")
    assert not r.is_valid


# ---------------------------------------------------------------------------
# Rejected: multiple statements
# ---------------------------------------------------------------------------

def test_multiple_statements_semicolon():
    r = validate_sql("SELECT 1; SELECT 2")
    assert not r.is_valid
    assert r.error_code in (ErrorCode.UNSAFE_SQL, ErrorCode.INVALID_SQL)


def test_statement_with_drop_after_select():
    r = validate_sql("SELECT 1; DROP TABLE employee")
    assert not r.is_valid


# ---------------------------------------------------------------------------
# Rejected: malformed SQL
# ---------------------------------------------------------------------------

def test_malformed_sql_rejected():
    r = validate_sql("SELEKT * FORM t")
    assert not r.is_valid
    # SQLGlot may classify unknown keywords as Command (UNSAFE) or fail to parse (INVALID)
    assert r.error_code in (ErrorCode.INVALID_SQL, ErrorCode.UNSAFE_SQL)


def test_empty_sql_rejected():
    r = validate_sql("   ")
    assert not r.is_valid
    assert r.error_code == ErrorCode.INVALID_SQL


def test_comment_only_rejected():
    r = validate_sql("-- just a comment")
    assert not r.is_valid


# ---------------------------------------------------------------------------
# Schema checking
# ---------------------------------------------------------------------------

def test_unknown_table_flagged():
    r = validate_sql(
        "SELECT * FROM nonexistent_table",
        known_tables={"employee", "department"},
    )
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNKNOWN_TABLE_OR_COLUMN


def test_known_table_accepted():
    r = validate_sql(
        "SELECT * FROM employee",
        known_tables={"employee", "department"},
    )
    assert r.is_valid


def test_cte_name_not_flagged_as_unknown():
    sql = "WITH cte AS (SELECT 1 AS x) SELECT * FROM cte"
    r = validate_sql(sql, known_tables={"employee"})
    assert r.is_valid


def test_known_columns_accept_complex_constructs():
    known_tables = {"singer", "concert", "singer_in_concert"}
    known_columns = {
        "singer": {"SingerId", "Age", "Name", "name"},
        "concert": {"ConcertId", "Year"},
        "singer_in_concert": {"SingerId", "ConcertId"},
    }
    accepted = [
        "SELECT s.Name FROM singer s HAVING s.Age > 3 ORDER BY s.Name",
        "SELECT Name FROM singer WHERE Age > (SELECT AVG(Age) FROM singer)",
        "SELECT Name FROM singer WHERE SingerId NOT IN (SELECT s.SingerId FROM singer s)",
        "SELECT Name FROM singer UNION SELECT Name FROM singer",
        "SELECT Name FROM singer INTERSECT SELECT Name FROM singer",
        "SELECT Name FROM singer EXCEPT SELECT Name FROM singer",
        "WITH cte AS (SELECT Name FROM singer) SELECT Name FROM cte",
        "SELECT Name FROM singer GROUP BY 1 ORDER BY 2",
        "SELECT * FROM singer",
        "SELECT COUNT(DISTINCT Age) FROM singer",
        'SELECT name = "Joe" AS is_joe FROM singer',
        'SELECT "name" FROM singer',
        "SELECT NAME FROM singer",
    ]
    for sql in accepted:
        r = validate_sql(sql, known_tables=known_tables, known_columns=known_columns)
        assert r.is_valid, (sql, r.error_message)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT nosuchcol FROM singer",
        "SELECT s.nosuchcol FROM singer s",
        "SELECT Name FROM singer WHERE ages > 3",
    ],
)
def test_known_columns_reject_unknown_columns(sql):
    known_columns = {"singer": {"SingerId", "Age", "Name"}}
    r = validate_sql(sql, known_tables={"singer"}, known_columns=known_columns)
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNKNOWN_TABLE_OR_COLUMN
    assert "Line:" not in r.error_message


def test_known_columns_accept_mixed_case_table_names():
    r = validate_sql(
        "SELECT name FROM SINGER",
        known_tables={"singer"},
        known_columns={"Singer": {"Name"}},
    )
    assert r.is_valid


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT Name FROM country WHERE 0",
        "SELECT Name FROM country WHERE 1 = 0",
        "SELECT Name FROM country WHERE FALSE",
    ],
)
def test_constant_false_where_is_rejected(sql):
    r = validate_sql(sql)
    assert not r.is_valid
    assert r.error_code == ErrorCode.INVALID_SQL
    assert r.error_message == (
        "The query contains a condition that is always false, so it can never return rows."
    )


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT Name FROM country WHERE 1 = 1",
        "SELECT Name FROM country WHERE Population = 0",
        "SELECT Name FROM country WHERE Name = 'x'",
    ],
)
def test_non_false_where_conditions_remain_valid(sql):
    r = validate_sql(sql)
    assert r.is_valid


# ---------------------------------------------------------------------------
# Security / injection
# ---------------------------------------------------------------------------

def test_attach_database_rejected():
    r = validate_sql("ATTACH DATABASE '/etc/passwd' AS ext")
    assert not r.is_valid
    assert r.error_code == ErrorCode.UNSAFE_SQL


def test_detach_rejected():
    r = validate_sql("DETACH DATABASE ext")
    assert not r.is_valid


def test_begin_transaction_rejected():
    r = validate_sql("BEGIN TRANSACTION; SELECT 1; COMMIT")
    assert not r.is_valid


def test_strip_fences_helper():
    assert _strip_fences("```sql\nSELECT 1\n```") == "SELECT 1"
    assert _strip_fences("```\nSELECT 1\n```") == "SELECT 1"
    assert _strip_fences("SELECT 1") == "SELECT 1"
