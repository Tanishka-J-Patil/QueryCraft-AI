"""
Integration tests for enriched endpoints:
- GET /api/benchmark/summary
- GET /api/benchmark/replay
- POST /api/security/validate
- POST /api/query returns tokens_used, trajectory, repair_attempts
"""
from __future__ import annotations

import sqlite3
import json
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.providers.groq_client import CompletionResult
import app.services.db_registry as reg_module
import app.api.routes as routes_module


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_dir = tmp_path / "test_db"
    db_dir.mkdir()
    db_file = db_dir / "test_db.sqlite"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO users VALUES (1, 'Alice'), (2, 'Bob')")
    conn.commit()
    conn.close()

    monkeypatch.setenv("SPIDER_DIR", str(tmp_path))
    get_settings.cache_clear()
    reg_module._registry = None

    with TestClient(app) as test_client:
        yield test_client

    reg_module._registry = None
    get_settings.cache_clear()


def test_benchmark_summary_endpoint(client):
    resp = client.get("/api/benchmark/summary")
    assert resp.status_code == 200
    data = resp.json()
    expected = json.loads(
        (routes_module._FINAL_BENCHMARK_DIR / "summary.json").read_text(encoding="utf-8")
    )
    assert data == expected


def test_benchmark_replay_endpoint(client):
    resp = client.get("/api/benchmark/replay")
    assert resp.status_code == 200
    data = resp.json()
    expected = json.loads(
        (routes_module._FINAL_BENCHMARK_DIR / "data.json").read_text(encoding="utf-8")
    )
    assert data == expected


def test_benchmark_endpoints_fail_clearly_when_final_files_are_missing(client, tmp_path, monkeypatch):
    monkeypatch.setattr(routes_module, "_FINAL_BENCHMARK_DIR", tmp_path)
    summary = client.get("/api/benchmark/summary")
    replay = client.get("/api/benchmark/replay")
    assert summary.status_code == 503
    assert replay.status_code == 503
    assert "final benchmark data is unavailable" in summary.json()["error"].lower()
    assert "final benchmark data is unavailable" in replay.json()["error"].lower()


def test_security_validate_allowed(client):
    resp = client.post("/api/security/validate", json={"sql": "SELECT name FROM users WHERE id = 1"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["allowed"] is True
    assert data["error_code"] is None
    assert "SELECT" in data["statement_type"]


def test_security_validate_blocked_drop(client):
    resp = client.post("/api/security/validate", json={"sql": "DROP TABLE users"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["allowed"] is False
    assert data["error_code"] == "UNSAFE_SQL"


def test_security_validate_blocked_attach(client):
    resp = client.post("/api/security/validate", json={"sql": "ATTACH DATABASE 'test.db' AS test"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["allowed"] is False
    assert data["error_code"] == "UNSAFE_SQL"


def test_query_endpoint_returns_trajectory_and_tokens(client):
    with patch("app.providers.groq_client.GroqClient.complete") as mock_complete:
        mock_complete.return_value = CompletionResult(
            content="SELECT name FROM users",
            model="openai/gpt-oss-20b",
            prompt_tokens=40,
            completion_tokens=10,
            total_tokens=50,
            latency_ms=100.0,
        )

        resp = client.post(
            "/api/query",
            json={"question": "Show all user names", "database_id": "test_db", "configuration": "A0"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "success"
        assert "trajectory" in data
        assert isinstance(data["trajectory"], list)
        assert len(data["trajectory"]) > 0
        assert "tokens_used" in data
        assert data["tokens_used"] == 50
        assert data["repair_attempts"] == 0
