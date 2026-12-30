"""
tests/unit/test_planner_regression.py

Regression test suite for the A1 planner / pipeline (all model calls are mocked).

Covers:
1. Resilient query planning on malformed JSON with one controlled retry.
2. Fallback plan transparency (is_fallback, fallback_reason, warnings).
3. Missing values: a plan that omits a number or quoted value from the question is rejected,
   replanned ONCE with feedback, and the pipeline returns PLANNER_FAILED (no SQL) if it is
   still incomplete. Incomplete plans never reach SQL generation.
4. Audit cases: Q51, Q54, Q135, Q146, Q393.
5. Plan requirements / exclusions / set operation reach the SQL generator prompt.
6. Repair receives the original question.
7. Model configuration: A0 small_model, A1 settings.a1_model, A2 routes between models.
"""
from __future__ import annotations

import json
import sqlite3
from unittest.mock import MagicMock
import pytest

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.pipeline_a2 import execute_pipeline_a2
from app.services.query_planner import (
    QueryPlan,
    blocking_issues,
    build_query_plan,
    missing_literals,
    missing_literals_in_sql,
)
from app.services.schema_inspector import get_inspector
from app.services.schema_selector import select_relevant_schema
from app.storage.usage_ledger import UsageLedger


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def test_settings(tmp_path):
    return Settings(
        groq_api_key="mock-test-key",
        spider_dir=str(tmp_path),
        usage_ledger_path=str(tmp_path / "usage_test.jsonl"),
        small_model="openai/gpt-oss-20b",
        strong_model="openai/gpt-oss-120b",
        a1_model="openai/gpt-oss-120b",   # explicit so a value in .env cannot change the tests
    )


@pytest.fixture
def pets_schema(tmp_path):
    """Schema for pets_1 (Student, Has_Pet, Pets)"""
    db_path = tmp_path / "pets_1.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE Student (StuID INTEGER PRIMARY KEY, LName TEXT, FName TEXT, Age INTEGER, Sex TEXT, Major INTEGER, Advisor INTEGER, city_code TEXT)")
    conn.execute("CREATE TABLE Pets (PetID INTEGER PRIMARY KEY, PetType TEXT, pet_age INTEGER, weight REAL)")
    conn.execute("CREATE TABLE Has_Pet (StuID INTEGER, PetID INTEGER, PRIMARY KEY (StuID, PetID), FOREIGN KEY (StuID) REFERENCES Student(StuID), FOREIGN KEY (PetID) REFERENCES Pets(PetID))")
    conn.execute("INSERT INTO Student VALUES (1, 'Smith', 'Alice', 22, 'F', 1, 1, 'NYC'), (2, 'Doe', 'Bob', 19, 'M', 1, 1, 'BOS')")
    conn.execute("INSERT INTO Pets VALUES (101, 'dog', 3, 15.0), (102, 'cat', 2, 8.0)")
    conn.execute("INSERT INTO Has_Pet VALUES (1, 101), (2, 102)")
    conn.commit()
    conn.close()
    return get_inspector().inspect("pets_1", db_path)


@pytest.fixture
def cars_schema(tmp_path):
    """Schema for car_1 (cars_data)"""
    db_path = tmp_path / "car_1.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE cars_data (Id INTEGER PRIMARY KEY, MPG REAL, Cylinders INTEGER, Edispl REAL, Horsepower INTEGER, Weight INTEGER, Accelerate REAL, Year INTEGER)")
    conn.execute("INSERT INTO cars_data VALUES (1, 18.0, 8, 307.0, 130, 3504, 12.0, 1970), (2, 28.0, 4, 140.0, 90, 2408, 14.0, 1982)")
    conn.commit()
    conn.close()
    return get_inspector().inspect("car_1", db_path)


@pytest.fixture
def course_teach_schema(tmp_path):
    """Schema for course_teach (teacher)"""
    db_path = tmp_path / "course_teach.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE teacher (Teacher_ID INTEGER PRIMARY KEY, Name TEXT, Age INTEGER, Hometown TEXT)")
    conn.execute("INSERT INTO teacher VALUES (1, 'Dr. Smith', 45, 'New York'), (2, 'Dr. Brown', 50, 'New York'), (3, 'Dr. Green', 38, 'Boston')")
    conn.commit()
    conn.close()
    return get_inspector().inspect("course_teach", db_path)


def _c(text, test_settings, tokens=90):
    """Build a mocked model reply."""
    return CompletionResult(
        content=text, model=test_settings.strong_model,
        prompt_tokens=tokens // 2, completion_tokens=tokens - tokens // 2,
        total_tokens=tokens, latency_ms=100.0,
    )


def _prompt(call):
    """The user message of a mocked complete() call."""
    return call.kwargs["messages"][1]["content"]


PETS_BASE_PLAN = {
    "intent": "Count pets of students",
    "tables": ["Student", "Has_Pet"],
    "columns": ["COUNT(Has_Pet.PetID)"],
    "joins": ["Student.StuID = Has_Pet.StuID"],
}
Q51 = "Find number of pets owned by students who are older than 20."
Q51_SQL = "SELECT COUNT(hp.PetID) FROM Student s JOIN Has_Pet hp ON s.StuID = hp.StuID WHERE s.Age > 20"


# ---------------------------------------------------------------------------
# Planner retry, fallback and missing-value helpers
# ---------------------------------------------------------------------------

def test_planner_controlled_retry_on_malformed_json(test_settings, pets_schema):
    """Planner must retry once when output is malformed, succeeding on valid JSON."""
    selected_schema = select_relevant_schema("Find pets owned by students older than 20", pets_schema)
    mock_client = MagicMock(spec=GroqClient)

    valid_plan = {
        "intent": "Find pets of students older than 20",
        "tables": ["Student", "Has_Pet"],
        "columns": ["Has_Pet.PetID"],
        "joins": ["Student.StuID = Has_Pet.StuID"],
        "filters": ["Student.Age > 20"],
    }

    mock_client.complete.side_effect = [
        CompletionResult(content="Not a valid JSON plan text", model=test_settings.strong_model, prompt_tokens=50, completion_tokens=10, total_tokens=60, latency_ms=100.0),
        CompletionResult(content=json.dumps(valid_plan), model=test_settings.strong_model, prompt_tokens=70, completion_tokens=30, total_tokens=100, latency_ms=150.0),
    ]

    plan = build_query_plan(
        "Find pets owned by students older than 20",
        selected_schema,
        pets_schema,
        settings=test_settings,
        groq_client=mock_client,
    )

    assert mock_client.complete.call_count == 2
    assert plan.is_fallback is False
    assert plan.filters == ["Student.Age > 20"]
    assert "Student" in plan.tables


def test_planner_fallback_marks_warning_and_preserves_context(test_settings, pets_schema):
    """When both attempts fail to produce JSON, fallback must NOT pretend to be a clean plan."""
    selected_schema = select_relevant_schema("Find students older than 20", pets_schema)
    mock_client = MagicMock(spec=GroqClient)

    mock_client.complete.side_effect = [
        CompletionResult(content="Error 500 text", model=test_settings.strong_model, prompt_tokens=50, completion_tokens=5, total_tokens=55, latency_ms=80.0),
        CompletionResult(content="Still invalid text", model=test_settings.strong_model, prompt_tokens=70, completion_tokens=5, total_tokens=75, latency_ms=80.0),
    ]

    plan = build_query_plan(
        "Find students older than 20",
        selected_schema,
        pets_schema,
        settings=test_settings,
        groq_client=mock_client,
    )

    assert plan.is_fallback is True
    assert plan.fallback_reason is not None
    assert any("filter" in w.lower() for w in plan.validation_warnings)
    # A fallback plan is always a blocking issue: it must never reach SQL generation.
    assert blocking_issues("Find students older than 20", plan)


def test_query_plan_field_aliases_and_coercion():
    """QueryPlan must gracefully parse common LLM synonyms ('where', 'conditions', 'select')."""
    data = {
        "intent": "Get high salary employees",
        "tables": "employee",
        "select": ["name", "salary"],
        "where": "salary > 50000",
        "group": "dept_id",
        "order": "salary DESC",
    }
    plan = QueryPlan.model_validate(data)
    assert plan.tables == ["employee"]
    assert plan.columns == ["name", "salary"]
    assert plan.filters == ["salary > 50000"]
    assert plan.group_by == ["dept_id"]
    assert plan.order_by == ["salary DESC"]


def test_query_plan_accepts_requirements_exclusions_and_set_operation():
    plan = QueryPlan.model_validate({
        "tables": ["Student"],
        "requirements": "students who do not have a cat",
        "exclusions": ["students who have a cat"],
        "set_operation": "EXCEPT",
    })
    assert plan.requirements == ["students who do not have a cat"]
    assert plan.exclusions == ["students who have a cat"]
    assert plan.set_operation == "EXCEPT"


def test_missing_literals_finds_numbers_and_quoted_values():
    empty = QueryPlan(tables=["Student"])
    assert missing_literals(Q51, empty) == ["20"]
    assert missing_literals("In 1980, how many cars were made?", empty) == ["1980"]
    assert missing_literals("Which singer has the name 'Joe'?", empty) == ["Joe"]
    # Values present in the plan are fine, and a LIMIT counts too.
    assert missing_literals(Q51, QueryPlan(tables=["Student"], filters=["Student.Age > 20"])) == []
    assert missing_literals("List the top 5 singers", QueryPlan(tables=["singer"], limit=5)) == []
    # No numbers or quoted values in the question: nothing to check.
    assert missing_literals("Which languages are spoken by only one country?", empty) == []


def test_missing_literals_in_sql_requires_the_question_values():
    assert missing_literals_in_sql(Q51, "SELECT COUNT(*) FROM Has_Pet") == ["20"]
    assert missing_literals_in_sql(Q51, "SELECT COUNT(*) FROM Has_Pet WHERE Age > 20") == []
    assert missing_literals_in_sql("Find names equal to 'Mia'", "SELECT name FROM Student") == ["Mia"]
    assert missing_literals_in_sql("Find values over 20", "SELECT * FROM T WHERE value > 200") == ["20"]


def test_blocking_issues_flags_missing_values_but_not_complete_plans():
    incomplete = QueryPlan(tables=["Student", "Has_Pet"], filters=[])
    complete = QueryPlan(tables=["Student", "Has_Pet"], filters=["Student.Age > 20"])
    no_tables = QueryPlan(tables=[], filters=["Student.Age > 20"])
    assert any("20" in issue for issue in blocking_issues(Q51, incomplete))
    assert blocking_issues(Q51, complete) == []
    assert blocking_issues(Q51, no_tables)  # a plan with no valid tables is blocked


# ---------------------------------------------------------------------------
# Model configuration tests
# ---------------------------------------------------------------------------

def test_a1_uses_a1_model_setting(test_settings, cars_schema):
    """A1 must use settings.a1_model for planning and SQL generation."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)

    plan_json = json.dumps({"intent": "Get cars", "tables": ["cars_data"], "columns": ["*"], "filters": []})
    mock_client.complete.side_effect = [
        _c(plan_json, test_settings),
        _c("SELECT * FROM cars_data", test_settings),
    ]

    res = execute_pipeline_a1("Show all cars", cars_schema, settings=test_settings,
                              groq_client=mock_client, ledger=ledger)

    assert res.model_used == test_settings.a1_model
    for call in mock_client.complete.call_args_list:
        assert call.kwargs["model"] == test_settings.a1_model


def test_a1_model_can_be_switched_to_the_small_model(test_settings, cars_schema):
    """Same-model comparison with A0: A1_MODEL=<small model> must reach every call."""
    test_settings.a1_model = test_settings.small_model
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)

    plan_json = json.dumps({"intent": "Get cars", "tables": ["cars_data"], "columns": ["*"], "filters": []})
    mock_client.complete.side_effect = [
        _c(plan_json, test_settings),
        _c("SELECT * FROM cars_data", test_settings),
    ]

    res = execute_pipeline_a1("Show all cars", cars_schema, settings=test_settings,
                              groq_client=mock_client, ledger=ledger)

    assert res.model_used == test_settings.small_model
    for call in mock_client.complete.call_args_list:
        assert call.kwargs["model"] == test_settings.small_model


def test_a2_complexity_routing_and_model_consistency(test_settings, pets_schema, tmp_path):
    """A2 routes simple single-table to 20B, and complex multi-join to 120B."""
    ledger = UsageLedger(test_settings.usage_ledger_path)

    simple_q = "List all students"
    mock_client = MagicMock(spec=GroqClient)
    plan_json = json.dumps({"intent": "All students", "tables": ["Student"], "columns": ["*"], "filters": []})
    mock_client.complete.side_effect = [
        CompletionResult(content=plan_json, model=test_settings.small_model, prompt_tokens=40, completion_tokens=20, total_tokens=60, latency_ms=100.0),
        CompletionResult(content="SELECT * FROM Student", model=test_settings.small_model, prompt_tokens=60, completion_tokens=10, total_tokens=70, latency_ms=100.0),
    ]

    res_simple = execute_pipeline_a2(
        simple_q,
        pets_schema,
        settings=test_settings,
        groq_client=mock_client,
        ledger=ledger,
    )
    assert res_simple.model_used == test_settings.small_model
    assert "routing" in [s["step"] for s in res_simple.trajectory]
    routing_step = next(s for s in res_simple.trajectory if s["step"] == "routing")
    assert routing_step["duration_ms"] is not None
    assert routing_step["duration_ms"] >= 0

    complex_q = "Find all pets owned by students who have multiple pets"
    mock_client_complex = MagicMock(spec=GroqClient)
    mock_client_complex.complete.side_effect = [
        CompletionResult(content=plan_json, model=test_settings.strong_model, prompt_tokens=40, completion_tokens=20, total_tokens=60, latency_ms=100.0),
        CompletionResult(content="SELECT * FROM Student", model=test_settings.strong_model, prompt_tokens=60, completion_tokens=10, total_tokens=70, latency_ms=100.0),
    ]

    res_complex = execute_pipeline_a2(
        complex_q,
        pets_schema,
        settings=test_settings,
        groq_client=mock_client_complex,
        ledger=ledger,
    )
    assert res_complex.model_used == test_settings.strong_model


def test_a2_escalates_planner_failure_once_and_records_only_a2(test_settings, pets_schema):
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    invalid_plan = json.dumps({"intent": "List students", "tables": [], "columns": []})
    valid_plan = json.dumps({"intent": "List students", "tables": ["Student"], "columns": ["Student.FName"]})
    mock_client.complete.side_effect = [
        _c(invalid_plan, test_settings),
        _c(invalid_plan, test_settings),
        _c(valid_plan, test_settings),
        _c("SELECT FName FROM Student", test_settings),
    ]

    res = execute_pipeline_a2(
        "List all students",
        pets_schema,
        settings=test_settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "success"
    assert res.escalated is True
    assert res.model_used == test_settings.strong_model
    assert [call.kwargs["model"] for call in mock_client.complete.call_args_list] == [
        test_settings.small_model,
        test_settings.small_model,
        test_settings.strong_model,
        test_settings.strong_model,
    ]
    assert [step["step"] for step in res.trajectory].count("escalation") == 1
    escalation_step = next(step for step in res.trajectory if step["step"] == "escalation")
    assert escalation_step["duration_ms"] is not None
    assert escalation_step["duration_ms"] >= 0
    records = ledger.read_records()
    assert len(records) == 1
    assert records[0]["configuration"] == "A2"


@pytest.mark.parametrize(
    "repair_error",
    [
        ErrorCode.MODEL_AUTH_ERROR,
        ErrorCode.MODEL_DAILY_QUOTA,
        ErrorCode.MODEL_RATE_LIMIT,
    ],
)
def test_a2_does_not_escalate_provider_errors_from_repair(
    test_settings, pets_schema, repair_error
):
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    valid_plan = json.dumps({"intent": "List students", "tables": ["Student"], "columns": ["Student.FName"]})
    mock_client.complete.side_effect = [
        _c(valid_plan, test_settings),
        _c("DELETE FROM Student", test_settings),
        AppError(code=repair_error, message="provider refused the repair request"),
    ]

    res = execute_pipeline_a2(
        "List all students",
        pets_schema,
        settings=test_settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "error"
    assert res.error_code == repair_error
    assert res.escalated is False
    assert res.model_used == test_settings.small_model
    assert mock_client.complete.call_count == 3
    assert [step["step"] for step in res.trajectory].count("escalation") == 0
    repair_step = next(step for step in res.trajectory if step["step"] == "repair_1")
    assert repair_step["duration_ms"] is not None
    assert repair_step["duration_ms"] >= 0
    records = ledger.read_records()
    assert len(records) == 1
    assert records[0]["configuration"] == "A2"


# ---------------------------------------------------------------------------
# Missing-value handling: replan once, then fail cleanly (Q51, Q146)
# ---------------------------------------------------------------------------

def test_regression_q51_replans_once_and_adds_age_filter(test_settings, pets_schema):
    """Planner omits the age filter -> one replan naming '20' -> generator gets schema and filter."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    no_filter = json.dumps({**PETS_BASE_PLAN, "filters": []})
    with_filter = json.dumps({**PETS_BASE_PLAN, "filters": ["Student.Age > 20"]})
    mock_client.complete.side_effect = [
        _c(no_filter, test_settings), _c(with_filter, test_settings), _c(Q51_SQL, test_settings),
    ]

    res = execute_pipeline_a1(Q51, pets_schema, settings=test_settings,
                              groq_client=mock_client, ledger=ledger)

    calls = mock_client.complete.call_args_list
    assert len(calls) == 3
    replan_prompt = _prompt(calls[1])
    assert "previous plan was rejected" in replan_prompt and "20" in replan_prompt
    gen_prompt = _prompt(calls[2])
    assert Q51 in gen_prompt
    assert "Age" in gen_prompt                  # schema columns reach the generator
    assert "Student.Age > 20" in gen_prompt     # replanned filter reaches the generator
    assert res.plan["replan_count"] == 1
    assert res.status == "success"
    assert "age > 20" in res.sql.lower()
    assert "plan_rejected" in [s["step"] for s in res.trajectory]


def test_a1_repairs_sql_that_drops_a_planned_question_value(test_settings, pets_schema):
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    plan = json.dumps({**PETS_BASE_PLAN, "filters": ["Student.Age > 20"]})
    mock_client.complete.side_effect = [
        _c(plan, test_settings),
        _c("SELECT COUNT(*) FROM Has_Pet", test_settings),
        _c(Q51_SQL, test_settings),
    ]

    res = execute_pipeline_a1(
        Q51,
        pets_schema,
        settings=test_settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "success"
    assert res.repair_attempts == 1
    assert "age > 20" in res.sql.lower()
    assert Q51 in _prompt(mock_client.complete.call_args_list[2])


def test_a1_does_not_execute_repaired_sql_that_omits_a_question_value(test_settings, pets_schema):
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    plan = json.dumps({**PETS_BASE_PLAN, "filters": ["Student.Age > 20"]})
    missing_value_sql = (
        "SELECT COUNT(hp.PetID) FROM Student s "
        "JOIN Has_Pet hp ON s.StuID = hp.StuID"
    )
    mock_client.complete.side_effect = [
        _c(plan, test_settings),
        _c(missing_value_sql, test_settings),
        _c(missing_value_sql, test_settings),
        _c(Q51_SQL, test_settings),
    ]

    res = execute_pipeline_a1(
        Q51,
        pets_schema,
        settings=test_settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert res.status == "success"
    assert res.repair_attempts == 2
    assert "age > 20" in res.sql.lower()
    repair_prompt = _prompt(mock_client.complete.call_args_list[3])
    assert Q51 in repair_prompt
    assert "omitted value" in repair_prompt.lower()


def test_regression_q51_fails_cleanly_when_plan_still_lacks_filter(test_settings, pets_schema):
    """Still no age filter after the replan -> PLANNER_FAILED, no SQL generated."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    no_filter = json.dumps({**PETS_BASE_PLAN, "filters": []})
    mock_client.complete.side_effect = [_c(no_filter, test_settings), _c(no_filter, test_settings)]

    res = execute_pipeline_a1(Q51, pets_schema, settings=test_settings,
                              groq_client=mock_client, ledger=ledger)

    assert len(mock_client.complete.call_args_list) == 2   # no SQL-generation call happened
    assert res.status == "error"
    assert res.error_code.value == "PLANNER_FAILED"
    assert res.sql is None
    assert res.rows == []


def test_regression_q146_replans_when_year_filter_is_missing(test_settings, cars_schema):
    """Q146: the plan forgot 'Year = 1980'; the replan must add it before SQL is generated."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    base = {"intent": "Count cars in 1980", "tables": ["cars_data"], "columns": ["COUNT(*)"]}
    mock_client.complete.side_effect = [
        _c(json.dumps({**base, "filters": []}), test_settings),
        _c(json.dumps({**base, "filters": ["Year = 1980"]}), test_settings),
        _c("SELECT COUNT(*) FROM cars_data WHERE Year = 1980", test_settings),
    ]

    res = execute_pipeline_a1("In 1980, how many cars were made?", cars_schema,
                              settings=test_settings, groq_client=mock_client, ledger=ledger)

    calls = mock_client.complete.call_args_list
    assert len(calls) == 3
    assert "1980" in _prompt(calls[1])
    assert "Year" in _prompt(calls[2])
    assert res.status == "success"
    assert "Year = 1980" in res.sql


def test_malformed_planner_json_twice_then_replan_fails_without_sql(test_settings, pets_schema):
    """Planner JSON unusable on every attempt -> PLANNER_FAILED, never a SELECT * from the fallback."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.side_effect = [_c("garbage", test_settings) for _ in range(4)]

    res = execute_pipeline_a1(Q51, pets_schema, settings=test_settings,
                              groq_client=mock_client, ledger=ledger)

    assert res.status == "error"
    assert res.error_code.value == "PLANNER_FAILED"
    assert res.sql is None
    assert mock_client.complete.call_count == 4   # 2 planner attempts x (first plan + one replan)


# ---------------------------------------------------------------------------
# Negation / set operations and repair
# ---------------------------------------------------------------------------

def test_negation_and_set_operation_reach_the_generator_prompt(test_settings, pets_schema):
    """Q61 style: 'students who do not have a cat' -> exclusions and EXCEPT are passed to the generator."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    plan = json.dumps({
        "intent": "Students without a cat",
        "tables": ["Student", "Has_Pet", "Pets"],
        "columns": ["Student.Major", "Student.Age"],
        "joins": ["Student.StuID = Has_Pet.StuID", "Has_Pet.PetID = Pets.PetID"],
        "requirements": ["students who do not have a cat"],
        "exclusions": ["students who own a pet of type cat"],
        "set_operation": "EXCEPT",
    })
    sql = ("SELECT Major, Age FROM Student WHERE StuID NOT IN "
           "(SELECT hp.StuID FROM Has_Pet hp JOIN Pets p ON hp.PetID = p.PetID WHERE p.PetType = 'cat')")
    mock_client.complete.side_effect = [_c(plan, test_settings), _c(sql, test_settings)]

    res = execute_pipeline_a1("Find the major and age of students who do not have a cat pet.",
                              pets_schema, settings=test_settings, groq_client=mock_client, ledger=ledger)

    gen_prompt = _prompt(mock_client.complete.call_args_list[1])
    assert "students who own a pet of type cat" in gen_prompt   # exclusions
    assert "EXCEPT" in gen_prompt                               # set operation
    assert "students who do not have a cat" in gen_prompt       # requirements
    assert res.status == "success"
    assert "NOT IN" in res.sql.upper()


def test_repair_prompt_includes_the_original_question(test_settings, pets_schema):
    """If execution fails, repair must see the question so it cannot drop the age filter."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    with_filter = json.dumps({**PETS_BASE_PLAN, "filters": ["Student.Age > 20"]})
    bad_sql = "SELECT COUNT(hp.PetID) FROM Student s JOIN Has_Pet hp ON s.StuID = hp.StuID WHERE s.Agee > 20"
    mock_client.complete.side_effect = [
        _c(with_filter, test_settings), _c(bad_sql, test_settings), _c(Q51_SQL, test_settings),
    ]

    res = execute_pipeline_a1(Q51, pets_schema, settings=test_settings,
                              groq_client=mock_client, ledger=ledger)

    repair_call = mock_client.complete.call_args_list[2]
    assert Q51 in _prompt(repair_call)
    assert "Preserve every condition" in repair_call.kwargs["messages"][0]["content"]
    assert res.status == "success"
    assert res.repair_attempts == 1
    assert "age > 20" in res.sql.lower()


# ---------------------------------------------------------------------------
# Remaining audit cases (plans are complete, so no replan is needed)
# ---------------------------------------------------------------------------

def test_regression_q54_multi_table_filtering(test_settings, pets_schema):
    """Q54: 'How many dog pets are raised by female students?'"""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)

    plan_json = json.dumps({
        "intent": "Count dogs owned by female students",
        "tables": ["Student", "Has_Pet", "Pets"],
        "columns": ["COUNT(*)"],
        "joins": ["Student.StuID = Has_Pet.StuID", "Has_Pet.PetID = Pets.PetID"],
        "filters": ["Pets.PetType = 'dog'", "Student.Sex = 'F'"],
    })
    gen_sql = (
        "SELECT COUNT(*) FROM Student s "
        "JOIN Has_Pet hp ON s.StuID = hp.StuID "
        "JOIN Pets p ON hp.PetID = p.PetID "
        "WHERE p.PetType = 'dog' AND s.Sex = 'F'"
    )
    mock_client.complete.side_effect = [_c(plan_json, test_settings), _c(gen_sql, test_settings)]

    res = execute_pipeline_a1("How many dog pets are raised by female students?", pets_schema,
                              settings=test_settings, groq_client=mock_client, ledger=ledger)

    assert res.status == "success"
    assert "WHERE" in res.sql.upper()
    assert "dog" in res.sql.lower()
    assert res.rows == [[1]]
    # PetType and Sex are not named in the question, but must still be visible to the generator.
    gen_prompt = _prompt(mock_client.complete.call_args_list[1])
    assert "PetType" in gen_prompt and "Sex" in gen_prompt


def test_regression_q135_cars_before_1980(test_settings, cars_schema):
    """Q135: 'What is the average horsepower of the cars before 1980?'"""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)

    plan_json = json.dumps({
        "intent": "Average horsepower before 1980",
        "tables": ["cars_data"],
        "columns": ["AVG(Horsepower)"],
        "filters": ["Year < 1980"],
    })
    gen_sql = "SELECT AVG(Horsepower) FROM cars_data WHERE Year < 1980"
    mock_client.complete.side_effect = [_c(plan_json, test_settings), _c(gen_sql, test_settings)]

    res = execute_pipeline_a1("What is the average horsepower of the cars before 1980?", cars_schema,
                              settings=test_settings, groq_client=mock_client, ledger=ledger)

    assert res.status == "success"
    assert "1980" in res.sql
    assert res.rows == [[130.0]]


def test_regression_q146_cars_made_in_1980(test_settings, cars_schema):
    """Q146: 'In 1980, how many cars were made?' with a complete plan."""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)

    plan_json = json.dumps({
        "intent": "Count cars in 1980",
        "tables": ["cars_data"],
        "columns": ["COUNT(*)"],
        "filters": ["Year = 1980"],
    })
    gen_sql = "SELECT COUNT(*) FROM cars_data WHERE Year = 1980"
    mock_client.complete.side_effect = [_c(plan_json, test_settings), _c(gen_sql, test_settings)]

    res = execute_pipeline_a1("In 1980, how many cars were made?", cars_schema,
                              settings=test_settings, groq_client=mock_client, ledger=ledger)

    assert res.status == "success"
    assert "Year = 1980" in res.sql
    assert res.rows == [[0]]  # 1970 and 1982 in the fixture, none in 1980
    assert mock_client.complete.call_count == 2   # complete plan -> no replan


def test_regression_q393_course_teach_group_by(test_settings, course_teach_schema):
    """Q393: 'Show different hometown of teachers and the number of teachers from each hometown.'"""
    ledger = UsageLedger(test_settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)

    plan_json = json.dumps({
        "intent": "Teachers count by hometown",
        "tables": ["teacher"],
        "columns": ["Hometown", "COUNT(*)"],
        "group_by": ["Hometown"],
    })
    gen_sql = "SELECT Hometown, COUNT(*) FROM teacher GROUP BY Hometown"
    mock_client.complete.side_effect = [_c(plan_json, test_settings), _c(gen_sql, test_settings)]

    res = execute_pipeline_a1(
        "Show different hometown of teachers and the number of teachers from each hometown.",
        course_teach_schema, settings=test_settings, groq_client=mock_client, ledger=ledger,
    )

    assert res.status == "success"
    assert "GROUP BY" in res.sql.upper()
    assert len(res.rows) == 2  # Boston (1), New York (2)