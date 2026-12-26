"""
Unit tests for deterministic intent classification — Phase 5.
Covers database questions, unsupported questions, ambiguous/unclear inputs,
live data requests, and paraphrases.
"""
from __future__ import annotations

import pytest

from app.services.intent import classify_intent


def test_database_questions():
    cases = [
        "Which department has the highest average salary?",
        "List all employees who joined in 2023",
        "How many customers are in California?",
        "Count the total number of orders by month",
        "Find the top 5 students ordered by grade",
        "Show me all products with price > 100",
        "Who earns the maximum salary in each team?",
    ]
    for q in cases:
        res = classify_intent(q, has_selected_database=True)
        assert res.intent == "database", f"Failed for query: {q}"
        assert res.is_live_data_request is False


def test_conceptual_questions_are_unsupported():
    cases = [
        "Explain supervised vs unsupervised learning",
        "What is normalization?",
        "Explain SQL joins conceptually",
        "How does gradient descent work?",
        "What are neural networks?",
        "Define ACID properties",
    ]
    for q in cases:
        res = classify_intent(q, has_selected_database=True)
        assert res.intent == "unsupported", f"Failed for query: {q}"
        assert res.is_live_data_request is False


def test_live_data_requests():
    cases = [
        "Show the weather in Pune right now",
        "What is the current temperature in Mumbai?",
        "What is the bitcoin price today?",
        "Show me the live score of the cricket match",
        "What is today's breaking news?",
    ]
    for q in cases:
        res = classify_intent(q, has_selected_database=True)
        assert res.intent == "unsupported"
        assert res.is_live_data_request is True
        assert "live" in res.reason.lower() or "external" in res.reason.lower()


def test_ambiguous_unclear_questions():
    cases = [
        "Show the best one",
        "Give me it",
        "help",
        "tell me more",
        "what is the best",
    ]
    for q in cases:
        res = classify_intent(q, has_selected_database=True)
        assert res.intent == "unclear", f"Failed for query: {q}"
        assert res.clarification_question is not None


def test_known_table_match():
    res = classify_intent("Check records in employee table", known_table_names=["employee", "department"])
    assert res.intent == "database"


def test_empty_question():
    res = classify_intent("   ")
    assert res.intent == "unclear"


@pytest.mark.parametrize(
    ("question", "table_names", "column_names"),
    [
        ("What is the number of continents?", ["CONTINENTS"], ["ContId", "Continent"]),
        ("What is the number of makers of care in France?", ["CAR_MAKERS", "COUNTRIES"], ["CountryName"]),
        ("List all employees", ["employee", "department"], ["name", "department_id"]),
    ],
)
def test_database_starting_phrases_reach_database_path(question, table_names, column_names):
    res = classify_intent(
        question,
        has_selected_database=True,
        known_table_names=table_names,
        known_column_names=column_names,
    )
    assert res.intent == "database"


@pytest.mark.parametrize(
    "question",
    ["What is machine learning?", "hello", "Thanks"],
)
def test_clear_unrelated_requests_are_unsupported(question):
    res = classify_intent(
        question,
        has_selected_database=True,
        known_table_names=["employee"],
        known_column_names=["name"],
    )
    assert res.intent == "unsupported"
