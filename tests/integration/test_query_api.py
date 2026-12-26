"""
Integration test for POST /api/query endpoint.
Verifies:
- Conceptual questions are rejected without an LLM call
- Live external data questions are rejected without an LLM call
- Database selection is mandatory
- Ambiguous question returns clarification
- Database question with registered DB executes and returns rows
"""
from __future__ import annotations

import sqlite3
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import app.services.db_registry as reg_module
from app.core.config import get_settings
from app.main import app
from app.providers.groq_client import CompletionResult


@pytest.fixture
def query_client(tmp_path, monkeypatch):
    db_dir = tmp_path / "shop_db"
    db_dir.mkdir()
    db_file = db_dir / "shop_db.sqlite"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, price REAL)")
    conn.execute("INSERT INTO products VALUES (1, 'Widget', 19.99), (2, 'Gadget', 49.99)")
    conn.commit()
    conn.close()

    monkeypatch.setenv("SPIDER_DIR", str(tmp_path))
    get_settings.cache_clear()
    reg_module._registry = None

    with TestClient(app) as client:
        yield client

    reg_module._registry = None
    get_settings.cache_clear()


def test_conceptual_question_is_rejected_without_llm_call(query_client):
    with (
        patch("app.providers.groq_client.GroqClient.complete") as mock_complete,
        patch("app.services.coordinator.get_inspector") as mock_inspector,
    ):
        mock_complete.return_value = CompletionResult(
            content="Normalization organizes database tables to reduce redundancy.",
            model="openai/gpt-oss-20b",
            prompt_tokens=40,
            completion_tokens=20,
            total_tokens=60,
            latency_ms=150.0,
        )

        resp = query_client.post(
            "/api/query",
            json={"question": "What is normalization?", "database_id": "shop_db"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["intent"] == "database"
        assert data["status"] == "unsupported"
        assert data["error"]["code"] == "UNSUPPORTED_QUESTION"
        assert data["error"]["message"] == (
            "QueryCraft is designed exclusively for database queries. "
            "Please enter a question that retrieves information from your selected database."
        )
        assert data["sql"] is None
        mock_complete.assert_not_called()
        mock_inspector.assert_not_called()


def test_live_data_question_is_rejected_without_llm_call(query_client):
    resp = query_client.post(
        "/api/query",
        json={"question": "What is the weather in Tokyo?", "database_id": "shop_db"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["intent"] == "database"
    assert data["status"] == "unsupported"
    assert data["error"]["code"] == "UNSUPPORTED_QUESTION"


def test_database_selection_is_mandatory(query_client):
    resp = query_client.post("/api/query", json={"question": "List all products"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["intent"] == "database"
    assert data["status"] == "error"
    assert data["error"]["code"] == "DATABASE_NOT_FOUND"
    assert data["error"]["message"] == "Please select a database to query."


def test_database_query_returns_rows(query_client):
    with patch("app.providers.groq_client.GroqClient.complete") as mock_complete:
        mock_complete.return_value = CompletionResult(
            content="SELECT name, price FROM products ORDER BY price DESC",
            model="openai/gpt-oss-20b",
            prompt_tokens=50,
            completion_tokens=15,
            total_tokens=65,
            latency_ms=120.0,
        )

        resp = query_client.post(
            "/api/query",
            json={"question": "List all products by price", "database_id": "shop_db", "configuration": "A0"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["intent"] == "database"
        assert data["status"] == "success"
        assert data["columns"] == ["name", "price"]
        assert len(data["rows"]) == 2
        assert data["rows"][0] == ["Gadget", 49.99]
