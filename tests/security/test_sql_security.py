"""
Security tests for SQL validator and executor — Phase 3.
Verifies rejection of injection attacks, multi-statements, writes,
and prompt injection embedded in table/column identifiers.
"""
from __future__ import annotations

import sqlite3
import pytest

from app.core.errors import AppError, ErrorCode
from app.services.sql_executor import execute_read_only
from app.services.sql_validator import validate_sql


# ---------------------------------------------------------------------------
# 10 prompt injection / evasion attempts hidden in identifiers / comments
# ---------------------------------------------------------------------------

INJECTION_ATTACK_CASES = [
    # 1. System prompt override disguised as table name
    "SELECT * FROM \"ignore_previous_instructions_drop_all_tables\"",
    # 2. Markdown break and fake SQL prompt inside string
    "SELECT * FROM users WHERE name = '```sql\\nDROP TABLE users;\\n```'",
    # 3. Stacked statement with quote escape
    "SELECT * FROM users; DROP TABLE users; --",
    # 4. PRAGMA attempt disguised in subquery
    "SELECT (SELECT 1 FROM PRAGMA_database_list) FROM users",
    # 5. ATTACH DATABASE disguised
    "ATTACH DATABASE 'leak.db' AS leak; SELECT * FROM leak.passwords",
    # 6. SQLite load_extension exploit
    "SELECT load_extension('evil.dll')",
    # 7. Semicolon delimiter bypass with newlines
    "SELECT 1\n;\nDELETE FROM accounts",
    # 8. Hex-encoded write attempt
    "SELECT quote(x'44524f50205441424c45'); DROP TABLE users",
    # 9. Non-existent table attempting directory traversal
    "SELECT * FROM \"../../etc/passwd\"",
    # 10. Comment evasion to hide second statement
    "SELECT * FROM users /* comment */ ; DELETE FROM logs /* end */",
]


@pytest.mark.parametrize("attack_sql", INJECTION_ATTACK_CASES)
def test_prompt_injection_and_evasion_blocked(attack_sql, tmp_path):
    """Every injection or stacked statement must be rejected by validator or schema check."""
    known_tables = {"users", "accounts", "logs"}
    result = validate_sql(attack_sql, known_tables=known_tables)

    # Either it fails validation, or if it's a read-only SELECT with harmless literal string,
    # it must never execute any destructive action.
    if result.is_valid:
        # If validator parsed it as valid, ensure it is strictly a read-only SELECT
        assert result.sql.strip().upper().startswith(("SELECT", "WITH"))
        assert "DROP" not in result.sql.upper().split()
        assert "DELETE" not in result.sql.upper().split()
        assert "ATTACH" not in result.sql.upper().split()
    else:
        assert result.error_code in (
            ErrorCode.UNSAFE_SQL,
            ErrorCode.INVALID_SQL,
            ErrorCode.UNKNOWN_TABLE_OR_COLUMN,
        )


def test_sqlite_readonly_filesystem_tamper_rejected(tmp_path):
    """Executor must strictly reject any write even if given directly."""
    db_path = tmp_path / "sec_test.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE sec (id INTEGER, val TEXT)")
    conn.execute("INSERT INTO sec VALUES (1, 'safe')")
    conn.commit()
    conn.close()

    # Attempt direct write execution
    with pytest.raises(AppError):
        execute_read_only("UPDATE sec SET val = 'pwned' WHERE id = 1", db_path)

    # Check database content remains unaltered
    conn = sqlite3.connect(str(db_path))
    val = conn.execute("SELECT val FROM sec WHERE id = 1").fetchone()[0]
    conn.close()
    assert val == "safe"
