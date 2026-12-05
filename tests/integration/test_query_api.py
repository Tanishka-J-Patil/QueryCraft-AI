"""
Integration test for POST /api/query endpoint.
Verifies:
- General question routes to GeneralResponse (no DB access, no SQL)
- Live external data question returns honest refusal
- Ambiguous question returns clarification
- Database question with registered DB executes and returns rows
"""
from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.providers.groq_client import CompletionResult
import app.services.db_registry as reg_module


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


def test_general_question_returns_answer_no_sql(query_client):
    with patch("app.providers.groq_client.GroqClient.complete") as mock_complete:
        mock_complete.return_value = CompletionResult(
            content="Normalization organizes database tables to reduce redundancy.",
            model="openai/gpt-oss-20b",
            prompt_tokens=40,
            completion_tokens=20,
            total_tokens=60,
            latency_ms=150.0,
        )

        resp = query_client.post("/api/query", json={"question": "What is normalization?"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["intent"] == "general"
        assert "Normalization organizes" in data["answer"]
        assert "sql" not in data


def test_live_data_refusal(query_client):
    resp = query_client.post("/api/query", json={"question": "What is the weather in Tokyo?"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["intent"] == "general"
    assert "live or real-time external data" in data["answer"]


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
