"""
Unit tests for pipeline_a1.py — Phase 7.
Tests:
- Full A1 pipeline execution with planner and SQL generator.
- Bounded repair triggered upon recoverable execution failure.
"""
from __future__ import annotations

import json
import sqlite3
from unittest.mock import MagicMock
import pytest

from app.core.config import Settings
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.schema_inspector import get_inspector
from app.storage.usage_ledger import UsageLedger


@pytest.fixture
def company_db(tmp_path):
    db_path = tmp_path / "comp.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE department (dept_id INTEGER PRIMARY KEY, dept_name TEXT)")
    conn.execute("CREATE TABLE employee (emp_id INTEGER PRIMARY KEY, dept_id INTEGER, name TEXT, salary REAL, FOREIGN KEY (dept_id) REFERENCES department(dept_id))")
    conn.execute("INSERT INTO department VALUES (1, 'Engineering'), (2, 'Finance')")
    conn.execute("INSERT INTO employee VALUES (10, 1, 'Alice', 90000), (20, 2, 'Bob', 85000)")
    conn.commit()
    conn.close()
    return db_path


def test_a1_pipeline_successful_run(company_db, tmp_path):
    settings = Settings(
        groq_api_key="mock-key",
        spider_dir=str(tmp_path),
        usage_ledger_path=str(tmp_path / "usage.jsonl"),
    )
    ledger = UsageLedger(settings.usage_ledger_path)
    schema = get_inspector().inspect("comp", company_db)

    # Mock planner and SQL generation completions
    plan_json = json.dumps({
        "intent": "Find employees and their departments",
        "tables": ["employee", "department"],
        "columns": ["employee.name", "department.dept_name"],
        "joins": ["employee.dept_id = department.dept_id"],
        "filters": [],
        "group_by": [],
        "aggregations": [],
        "order_by": ["employee.name"],
        "limit": None,
        "assumptions": [],
        "clarification_question": None,
    })

    generated_sql = (
        "SELECT employee.name, department.dept_name "
        "FROM employee JOIN department ON employee.dept_id = department.dept_id "
        "ORDER BY employee.name"
    )

    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.side_effect = [
        # Call 1: planner
        CompletionResult(content=plan_json, model=settings.small_model, prompt_tokens=60, completion_tokens=80, total_tokens=140, latency_ms=200.0),
        # Call 2: SQL generation
        CompletionResult(content=generated_sql, model=settings.small_model, prompt_tokens=90, completion_tokens=30, total_tokens=120, latency_ms=180.0),
    ]

    res = execute_pipeline_a1(
        "List all employees and their department names",
        schema,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "success"
    assert res.columns == ["name", "dept_name"]
    assert len(res.rows) == 2
    assert res.rows[0] == ["Alice", "Engineering"]
    assert res.rows[1] == ["Bob", "Finance"]
    durations = {step["step"]: step["duration_ms"] for step in res.trajectory}
    for step in ("schema_selection", "query_plan", "sql_generation", "sql_validation", "execution"):
        assert durations[step] is not None
        assert durations[step] >= 0


def test_a1_failed_validation_and_repair_steps_have_durations(company_db, tmp_path):
    settings = Settings(
        groq_api_key="mock-key",
        spider_dir=str(tmp_path),
        usage_ledger_path=str(tmp_path / "usage.jsonl"),
    )
    ledger = UsageLedger(settings.usage_ledger_path)
    schema = get_inspector().inspect("comp", company_db)
    plan_json = json.dumps({
        "intent": "Find employees",
        "tables": ["employee"],
        "columns": ["employee.name"],
        "joins": [],
        "filters": [],
        "group_by": [],
        "aggregations": [],
        "order_by": [],
        "limit": None,
    })

    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.side_effect = [
        CompletionResult(content=plan_json, model=settings.small_model, prompt_tokens=40, completion_tokens=20, total_tokens=60, latency_ms=100.0),
        CompletionResult(content="DELETE FROM employee", model=settings.small_model, prompt_tokens=40, completion_tokens=10, total_tokens=50, latency_ms=100.0),
        CompletionResult(content="SELECT name FROM employee", model=settings.small_model, prompt_tokens=40, completion_tokens=10, total_tokens=50, latency_ms=100.0),
    ]

    res = execute_pipeline_a1(
        "Find employees",
        schema,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    timed_steps = {step["step"]: step["duration_ms"] for step in res.trajectory}
    assert timed_steps["validation_failed"] is not None
    assert timed_steps["validation_failed"] >= 0
    assert timed_steps["repair_1"] is not None
    assert timed_steps["repair_1"] >= 0
