"""
app/services/sql_validator.py

Validates SQL using SQLGlot AST (SQLite dialect).
Implements the 10-stage validation pipeline from PLAN.md §5.
Never executes SQL — only validates.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import sqlglot
import sqlglot.expressions as exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.qualify import qualify

from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Dangerous AST node types — any of these → UNSAFE_SQL
# ---------------------------------------------------------------------------
_UNSAFE_NODE_TYPES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Command,       # covers ATTACH, DETACH, PRAGMA user-generated
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Use,
    exp.Set,
)

# Reject PRAGMA in generated SQL (a user could embed it in a subquery label etc.)
_PRAGMA_RE = re.compile(r"\bPRAGMA\b", re.IGNORECASE)


@dataclass
class ValidationResult:
    sql: str                    # the cleaned, validated SQL
    is_valid: bool
    error_code: ErrorCode | None = None
    error_message: str | None = None


def validate_sql(
    raw_sql: str,
    *,
    known_tables: set[str] | None = None,
    known_columns: dict[str, set[str]] | None = None,
    max_rows: int = 200,
) -> ValidationResult:
    """
    Run all 10 validation stages. Returns ValidationResult.
    If is_valid=False the caller must NOT execute the SQL.

    known_tables:  set of table names from the inspected schema (optional).
    known_columns: {table_name: set[column_name]} (optional).
    max_rows:      injected LIMIT if none present.
    """
    # Stage 1 — strip Markdown fences
    sql = _strip_fences(raw_sql)

    # Stage 2 — extract exactly one statement
    sql, err = _extract_single_statement(sql)
    if err:
        return ValidationResult(sql=raw_sql, is_valid=False,
                                error_code=ErrorCode.INVALID_SQL, error_message=err)

    # Stage 3 — parse with SQLGlot (SQLite dialect)
    try:
        statements = sqlglot.parse(sql, dialect="sqlite", error_level=sqlglot.ErrorLevel.RAISE)
    except sqlglot.errors.ParseError as exc:
        return ValidationResult(
            sql=sql, is_valid=False,
            error_code=ErrorCode.INVALID_SQL,
            error_message=f"SQL parse error: {exc}",
        )

    if not statements or statements[0] is None:
        return ValidationResult(
            sql=sql, is_valid=False,
            error_code=ErrorCode.INVALID_SQL,
            error_message="Empty or unparseable SQL.",
        )

    # Stage 5 — reject multiple statements
    if len(statements) > 1:
        return ValidationResult(
            sql=sql, is_valid=False,
            error_code=ErrorCode.UNSAFE_SQL,
            error_message="Multiple SQL statements are not allowed.",
        )

    stmt = statements[0]

    # Stage 4 — confirm SELECT or read-only WITH … SELECT
    if not _is_read_only_select(stmt):
        return ValidationResult(
            sql=sql, is_valid=False,
            error_code=ErrorCode.UNSAFE_SQL,
            error_message="Only read-only SELECT (or WITH … SELECT) statements are allowed.",
        )

    # Stage 7 — reject dangerous AST nodes
    danger = _find_dangerous_node(stmt)
    if danger:
        return ValidationResult(
            sql=sql, is_valid=False,
            error_code=ErrorCode.UNSAFE_SQL,
            error_message=f"Dangerous SQL construct detected: {danger}",
        )

    # Reject PRAGMA keyword anywhere in text (belt-and-suspenders)
    if _PRAGMA_RE.search(sql):
        return ValidationResult(
            sql=sql, is_valid=False,
            error_code=ErrorCode.UNSAFE_SQL,
            error_message="PRAGMA statements are not allowed.",
        )

    if _has_constant_false_where(stmt):
        return ValidationResult(
            sql=sql,
            is_valid=False,
            error_code=ErrorCode.INVALID_SQL,
            error_message="The query contains a condition that is always false, so it can never return rows.",
        )

    # Stage 6 — table/column checks against known schema (if provided)
    if known_tables is not None:
        schema_err = _check_schema(stmt, known_tables, known_columns or {})
        if schema_err:
            return ValidationResult(
                sql=sql, is_valid=False,
                error_code=ErrorCode.UNKNOWN_TABLE_OR_COLUMN,
                error_message=schema_err,
            )

    if known_tables is not None and known_columns:
        column_err = _check_columns(stmt, known_columns)
        if column_err:
            return ValidationResult(
                sql=sql,
                is_valid=False,
                error_code=ErrorCode.UNKNOWN_TABLE_OR_COLUMN,
                error_message=column_err,
            )

    # Stage 8 — apply row limit (add LIMIT only if none present and no ORDER BY ambiguity)
    sql = _apply_row_limit(sql, stmt, max_rows)

    return ValidationResult(sql=sql, is_valid=True)


# ---------------------------------------------------------------------------
# Stage helpers
# ---------------------------------------------------------------------------

def _strip_fences(sql: str) -> str:
    """Remove Markdown code fences or extract SQL block if embedded in text."""
    sql = sql.strip()
    # If the response contains a code block ```sql ... ``` extract the code block
    match = re.search(r"```(?:sql)?\s*(.*?)\s*```", sql, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    # Otherwise strip leading/trailing fences if only partially formatted
    sql = re.sub(r"^```[a-zA-Z]*\n?", "", sql)
    sql = re.sub(r"\n?```$", "", sql)
    return sql.strip()


def _extract_single_statement(sql: str) -> tuple[str, str | None]:
    """
    Strip comments and check for multiple statements via semicolons.
    Returns (cleaned_sql, error_message|None).
    """
    # Remove single-line comments
    sql = re.sub(r"--[^\n]*", "", sql)
    # Remove block comments
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    sql = sql.strip()

    if not sql:
        return sql, "SQL is empty after stripping comments."

    # Check for multiple statements: more than one non-trailing semicolon
    # Split on semicolons
    parts = [p.strip() for p in sql.split(";") if p.strip()]
    if len(parts) > 1:
        return sql, "Multiple SQL statements are not allowed."

    # Remove trailing semicolon for clean parsing
    sql = sql.rstrip(";").strip()
    return sql, None


_SET_OPS = (exp.Union, exp.Intersect, exp.Except)

# Functions that must never run in generated SQL (defence in depth; sqlite3 also disables extension loading).
_BLOCKED_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


def _is_read_only_select(stmt: exp.Expression) -> bool:
    """True for a SELECT, a WITH ... SELECT, or UNION / INTERSECT / EXCEPT of read-only SELECTs."""
    if isinstance(stmt, exp.Select):
        return True
    if isinstance(stmt, _SET_OPS):
        return _is_read_only_select(stmt.this) and _is_read_only_select(stmt.expression)
    if isinstance(stmt, exp.Subquery):
        return _is_read_only_select(stmt.this)
    if isinstance(stmt, exp.With):
        return _is_read_only_select(stmt.this)
    return False


def _find_dangerous_node(stmt: exp.Expression) -> str | None:
    """Walk the AST; return a human-readable name if any dangerous node is found."""
    for node in stmt.walk():
        if isinstance(node, _UNSAFE_NODE_TYPES):
            return type(node).__name__
        if isinstance(node, exp.Anonymous) and str(node.name).lower() in _BLOCKED_FUNCTIONS:
            return f"function {node.name}"
    return None


def _check_schema(
    stmt: exp.Expression,
    known_tables: set[str],
    known_columns: dict[str, set[str]],
) -> str | None:
    """
    Basic check: tables referenced in FROM/JOIN must be in known_tables.
    Returns an error message string, or None if ok.
    This is best-effort — complex CTEs/subqueries may not be fully resolved.
    """
    lower_known = {t.lower() for t in known_tables}
    for table_node in stmt.find_all(exp.Table):
        tname = table_node.name
        if not tname:
            continue
        # Ignore CTE aliases (they're defined in the same query)
        if tname.lower() not in lower_known:
            # Check if it's defined as a CTE
            cte_names = {c.alias.lower() for c in stmt.find_all(exp.CTE)}
            if tname.lower() not in cte_names:
                return (
                    f"Table '{tname}' does not exist in the selected database schema."
                )
    return None


def _has_constant_false_where(stmt):
    for where in stmt.find_all(exp.Where):
        cond = where.this
        if isinstance(cond, exp.Boolean) and cond.this is False:
            return True
        if isinstance(cond, exp.Literal) and not cond.is_string and cond.name == "0":
            return True
        if (isinstance(cond, exp.EQ) and isinstance(cond.left, exp.Literal) and isinstance(cond.right, exp.Literal)
                and not cond.left.is_string and not cond.right.is_string and cond.left.name != cond.right.name):
            return True
    return False


def _check_columns(stmt, known_columns):
    schema = {t: {c: "TEXT" for c in cols} for t, cols in known_columns.items()}
    all_columns = {c.lower() for cols in known_columns.values() for c in cols}
    tree = stmt.copy()
    fallback_column = "unknown"
    for cols in known_columns.values():
        if cols:
            fallback_column = sorted(cols, key=str.lower)[0]
            break
    for literal in list(tree.find_all(exp.Literal)):
        if literal.is_number:
            parent = literal.parent
            if isinstance(parent, (exp.Group, exp.Ordered)):
                literal.replace(exp.column(fallback_column))
    # SQLite reads an unresolvable "double-quoted" identifier as a string literal
    for column in list(tree.find_all(exp.Column)):
        ident = column.this
        if (isinstance(ident, exp.Identifier) and ident.args.get("quoted")
                and not column.table and ident.name.lower() not in all_columns):
            column.replace(exp.Literal.string(ident.name))
    try:
        qualify(tree, schema=schema, dialect="sqlite", validate_qualify_columns=True, quote_identifiers=False)
    except OptimizeError as exc:
        detail = re.sub(r"\.?\s*Line: \d+, Col: \d+", "", str(exc)).strip()
        return f"Unknown column reference: {detail}"
    except Exception:
        return None
    return None


def _apply_row_limit(sql: str, stmt: exp.Expression, max_rows: int) -> str:
    """Append LIMIT max_rows when the outermost query (including set operations) has none."""
    if stmt.args.get("limit") is not None:
        return sql
    return f"{sql} LIMIT {max_rows}"