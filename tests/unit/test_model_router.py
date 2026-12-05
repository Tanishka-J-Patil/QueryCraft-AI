"""
Unit tests for model_router.py — Phase 8.
Tests:
- Clearly simple question routes to small model
- Clearly complex question routes to strong model
- Small failure with recoverable error escalates once
- Non-recoverable errors (safety, quota, auth, schema) NEVER escalate
- No double escalation
"""
from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.errors import ErrorCode
from app.services.model_router import decide_route, should_escalate
from app.services.schema_inspector import (
    ColumnInfo,
    ForeignKeyInfo,
    SchemaInfo,
    TableInfo,
)


@pytest.fixture
def mock_settings():
    return Settings(
        small_model="openai/gpt-oss-20b",
        strong_model="openai/gpt-oss-120b",
    )


@pytest.fixture
def mock_schema():
    # Multi-table schema
    dept = TableInfo("department", [ColumnInfo("dept_id", "INT", is_pk=True), ColumnInfo("name", "TEXT")])
    emp = TableInfo("employee", [ColumnInfo("emp_id", "INT", is_pk=True), ColumnInfo("dept_id", "INT"), ColumnInfo("salary", "REAL")],
                    foreign_keys=[ForeignKeyInfo("dept_id", "department", "dept_id")])
    proj = TableInfo("project", [ColumnInfo("proj_id", "INT", is_pk=True), ColumnInfo("dept_id", "INT")],
                     foreign_keys=[ForeignKeyInfo("dept_id", "department", "dept_id")])
    assign = TableInfo("assignment", [ColumnInfo("emp_id", "INT"), ColumnInfo("proj_id", "INT")],
                       foreign_keys=[ForeignKeyInfo("emp_id", "employee", "emp_id"), ForeignKeyInfo("proj_id", "project", "proj_id")])
    return SchemaInfo("test", "dummy.sqlite", [dept, emp, proj, assign])


def test_simple_question_routes_to_small(mock_schema, mock_settings):
    decision = decide_route("Show all department names", mock_schema, mock_settings)
    assert decision.complexity == "simple"
    assert decision.initial_model == mock_settings.small_model


def test_complex_multi_table_routes_to_strong(mock_schema, mock_settings):
    # Crosses employee, project, and department
    decision = decide_route("List employee names, their project names, and department names", mock_schema, mock_settings)
    assert decision.complexity == "complex"
    assert decision.initial_model == mock_settings.strong_model


def test_complex_phrasing_routes_to_strong(mock_schema, mock_settings):
    decision = decide_route("Find employees whose salary is above the average of their department using a subquery", mock_schema, mock_settings)
    assert decision.complexity == "complex"
    assert decision.initial_model == mock_settings.strong_model


def test_escalate_on_recoverable_syntax_error(mock_settings):
    res = should_escalate(
        error_code=ErrorCode.INVALID_SQL,
        current_model=mock_settings.small_model,
        settings=mock_settings,
        has_escalated_already=False,
    )
    assert res is True


def test_no_escalate_on_auth_or_quota(mock_settings):
    for err in [ErrorCode.MODEL_AUTH_ERROR, ErrorCode.MODEL_DAILY_QUOTA]:
        assert should_escalate(
            error_code=err,
            current_model=mock_settings.small_model,
            settings=mock_settings,
            has_escalated_already=False,
        ) is False


def test_no_escalate_on_unsafe_or_unsupported(mock_settings):
    for err in [ErrorCode.UNSAFE_SQL, ErrorCode.SCHEMA_CANNOT_ANSWER]:
        assert should_escalate(
            error_code=err,
            current_model=mock_settings.small_model,
            settings=mock_settings,
            has_escalated_already=False,
        ) is False


def test_no_double_escalation(mock_settings):
    assert should_escalate(
        error_code=ErrorCode.INVALID_SQL,
        current_model=mock_settings.small_model,
        settings=mock_settings,
        has_escalated_already=True,
    ) is False


def test_no_escalation_if_already_on_strong(mock_settings):
    assert should_escalate(
        error_code=ErrorCode.INVALID_SQL,
        current_model=mock_settings.strong_model,
        settings=mock_settings,
        has_escalated_already=False,
    ) is False


@pytest.fixture
def routing_schemas():
    schemas = {
        "voter": SchemaInfo("voter", "dummy.sqlite", [
            TableInfo("VOTES", [ColumnInfo("vote_id", "INT"), ColumnInfo("phone_number", "TEXT"), ColumnInfo("state", "TEXT")]),
        ]),
        "car": SchemaInfo("car", "dummy.sqlite", [
            TableInfo("cars_data", [ColumnInfo("Id", "INT"), ColumnInfo("Horsepower", "INT"), ColumnInfo("Cylinders", "INT"), ColumnInfo("Year", "INT")]),
            TableInfo("car_names", [ColumnInfo("MakeId", "INT"), ColumnInfo("Model", "TEXT")]),
            TableInfo("continents", [ColumnInfo("ContId", "INT"), ColumnInfo("Continent", "TEXT")]),
            TableInfo("countries", [ColumnInfo("CountryId", "INT"), ColumnInfo("CountryName", "TEXT")]),
        ]),
        "pets": SchemaInfo("pets", "dummy.sqlite", [
            TableInfo("Student", [ColumnInfo("StuID", "INT"), ColumnInfo("Fname", "TEXT"), ColumnInfo("Age", "INT"), ColumnInfo("Major", "TEXT")]),
            TableInfo("Pets", [ColumnInfo("PetID", "INT"), ColumnInfo("PetType", "TEXT")]),
            TableInfo("Has_Pet", [ColumnInfo("StuID", "INT"), ColumnInfo("PetID", "INT")]),
        ]),
        "concert": SchemaInfo("concert", "dummy.sqlite", [
            TableInfo("singer", [ColumnInfo("SingerId", "INT"), ColumnInfo("Age", "INT"), ColumnInfo("Song_Name", "TEXT")]),
            TableInfo("stadium", [ColumnInfo("StadiumId", "INT"), ColumnInfo("Average", "REAL")]),
        ]),
        "flight": SchemaInfo("flight", "dummy.sqlite", [
            TableInfo("flights", [ColumnInfo("FlightId", "INT")]),
        ]),
        "world": SchemaInfo("world", "dummy.sqlite", [
            TableInfo("countrylanguage", [ColumnInfo("CountryCode", "TEXT"), ColumnInfo("Language", "TEXT")]),
            TableInfo("country", [ColumnInfo("Code", "TEXT"), ColumnInfo("Name", "TEXT")]),
        ]),
    }
    return schemas


@pytest.mark.parametrize(
    ("question", "schema_name"),
    [
        ("List the vote ids, phone numbers and states of all votes.", "voter"),
        ("What is the average horsepower of the cars before 1980?", "car"),
        ("What is the number of continents?", "car"),
        ("How many cars has over 6 cylinders?", "car"),
        ("What is the average and maximum age of all singers?", "concert"),
        ("How many flights do we have?", "flight"),
    ],
)
def test_expected_small_routes(question, schema_name, routing_schemas, mock_settings):
    decision = decide_route(question, routing_schemas[schema_name], mock_settings)
    assert decision.initial_model == mock_settings.small_model


@pytest.mark.parametrize(
    ("question", "schema_name"),
    [
        ("How many dog pets are raised by female students?", "pets"),
        ("What model has the most different versions?", "car"),
        ("What are all the song names by singers who are older than average?", "concert"),
        ("Find the first name and age of students who have a dog but do not have a cat as a pet.", "pets"),
        ("Give the names of nations that speak both English and French.", "world"),
        ("Find the major and age of students who do not have a cat pet.", "pets"),
    ],
)
def test_expected_strong_routes(question, schema_name, routing_schemas, mock_settings):
    decision = decide_route(question, routing_schemas[schema_name], mock_settings)
    assert decision.initial_model == mock_settings.strong_model


def test_planner_failure_escalates_only_for_small_model(mock_settings):
    assert should_escalate(
        ErrorCode.PLANNER_FAILED,
        mock_settings.small_model,
        mock_settings,
        False,
    ) is True
    assert should_escalate(
        ErrorCode.PLANNER_FAILED,
        mock_settings.strong_model,
        mock_settings,
        False,
    ) is False
    assert should_escalate(
        ErrorCode.MODEL_RATE_LIMIT,
        mock_settings.small_model,
        mock_settings,
        False,
    ) is False
