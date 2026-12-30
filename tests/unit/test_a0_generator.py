"""
Unit tests for A0 direct baseline — Phase 6.
Tests:
- Valid database question generates, validates, and executes SQL returning real rows.
- Unsupported schema request is caught and returned honestly.
- Invalid generated SQL is rejected without execution.
"""
from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock
import pytest

from app.core.config import Settings
from app.core.errors import ErrorCode
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.schema_inspector import SchemaInfo, get_inspector
from app.services.sql_generator import generate_and_execute_a0, _A0_SYSTEM_PROMPT
from app.services.pipeline_a1 import _A1_SQL_GEN_PROMPT
from app.storage.usage_ledger import UsageLedger


OUTPUT_COLUMN_RULE = (
    "Select exactly the columns the question asks for, in the order asked. "
    "Do not add extra columns (such as counts) unless the question asks for them."
)
RANKING_OUTPUT_RULE = (
    "For a question like 'which X has the most/least ...', return only X (never the count) "
    "and use ORDER BY the count DESC (or ASC) LIMIT 1."
)


def test_output_column_rule_is_in_a0_and_a1_prompts():
    assert OUTPUT_COLUMN_RULE in _A0_SYSTEM_PROMPT
    assert OUTPUT_COLUMN_RULE in _A1_SQL_GEN_PROMPT
    assert RANKING_OUTPUT_RULE in _A0_SYSTEM_PROMPT
    assert RANKING_OUTPUT_RULE in _A1_SQL_GEN_PROMPT


@pytest.fixture
def test_db(tmp_path):
    db_path = tmp_path / "company.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE department (dept_id INTEGER PRIMARY KEY, dept_name TEXT)")
    conn.execute("CREATE TABLE employee (emp_id INTEGER PRIMARY KEY, dept_id INTEGER, name TEXT, salary REAL)")
    conn.execute("INSERT INTO department VALUES (1, 'Engineering'), (2, 'Sales')")
    conn.execute("INSERT INTO employee VALUES (101, 1, 'Alice', 95000), (102, 1, 'Bob', 80000), (103, 2, 'Charlie', 70000)")
    conn.commit()
    conn.close()
    return db_path


def test_a0_successful_query_execution(test_db, tmp_path):
    settings = Settings(
        groq_api_key="mock-key",
        spider_dir=str(tmp_path),
        usage_ledger_path=str(tmp_path / "usage.jsonl"),
    )
    ledger = UsageLedger(settings.usage_ledger_path)
    schema = get_inspector().inspect("company", test_db)

    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.return_value = CompletionResult(
        content="SELECT name, salary FROM employee WHERE salary > 75000 ORDER BY salary DESC",
        model=settings.small_model,
        prompt_tokens=80,
        completion_tokens=20,
        total_tokens=100,
        latency_ms=350.0,
    )

    res = generate_and_execute_a0(
        "Who earns more than 75000?",
        schema,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "success"
    assert res.sql is not None
    assert "employee" in res.sql
    assert res.columns == ["name", "salary"]
    assert len(res.rows) == 2
    assert res.rows[0] == ["Alice", 95000.0]
    assert res.rows[1] == ["Bob", 80000.0]
    durations = {step["step"]: step["duration_ms"] for step in res.trajectory}
    assert durations["generation"] is not None
    assert durations["generation"] >= 0
    assert durations["validation"] is not None
    assert durations["validation"] >= 0
    assert durations["execution"] is not None
    assert durations["execution"] >= 0
    mock_client.complete.assert_called_once()
    assert mock_client.complete.call_args.kwargs["max_tokens"] == 1024


def test_a0_schema_unsupported_rejection(test_db, tmp_path):
    settings = Settings(
        groq_api_key="mock-key",
        spider_dir=str(tmp_path),
        usage_ledger_path=str(tmp_path / "usage.jsonl"),
    )
    ledger = UsageLedger(settings.usage_ledger_path)
    schema = get_inspector().inspect("company", test_db)

    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.return_value = CompletionResult(
        content="UNSUPPORTED: Passport numbers are not tracked in this database.",
        model=settings.small_model,
        prompt_tokens=80,
        completion_tokens=15,
        total_tokens=95,
        latency_ms=250.0,
    )

    res = generate_and_execute_a0(
        "Show employee passport numbers",
        schema,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "unsupported"
    assert res.error_code == ErrorCode.SCHEMA_CANNOT_ANSWER
    assert "passport" in res.error_message.lower()
    schema_check = next(step for step in res.trajectory if step["step"] == "schema_check")
    assert schema_check["duration_ms"] is not None
    assert schema_check["duration_ms"] >= 0
    assert res.rows == []


def test_a0_invalid_sql_never_executes(test_db, tmp_path):
    settings = Settings(
        groq_api_key="mock-key",
        spider_dir=str(tmp_path),
        usage_ledger_path=str(tmp_path / "usage.jsonl"),
    )
    ledger = UsageLedger(settings.usage_ledger_path)
    schema = get_inspector().inspect("company", test_db)

    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.return_value = CompletionResult(
        content="DROP TABLE employee; --",
        model=settings.small_model,
        prompt_tokens=80,
        completion_tokens=10,
        total_tokens=90,
        latency_ms=180.0,
    )

    res = generate_and_execute_a0(
        "Delete all employees",
        schema,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "error"
    assert res.error_code == ErrorCode.UNSAFE_SQL

    # Ensure table was NOT dropped
    conn = sqlite3.connect(str(test_db))
    count = conn.execute("SELECT COUNT(*) FROM employee").fetchone()[0]
    conn.close()
    assert count == 3


def test_a0_rejects_sql_that_omits_a_question_value(test_db, tmp_path):
    settings = Settings(
        groq_api_key="mock-key",
        spider_dir=str(tmp_path),
        usage_ledger_path=str(tmp_path / "usage.jsonl"),
    )
    ledger = UsageLedger(settings.usage_ledger_path)
    schema = get_inspector().inspect("company", test_db)
    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.return_value = CompletionResult(
        content="SELECT COUNT(*) FROM employee",
        model=settings.small_model,
        prompt_tokens=80,
        completion_tokens=20,
        total_tokens=100,
        latency_ms=350.0,
    )

    res = generate_and_execute_a0(
        "How many employees earn more than 75000?",
        schema,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "error"
    assert res.error_code == ErrorCode.INVALID_SQL
    assert "75000" in res.error_message
    assert res.rows == []
