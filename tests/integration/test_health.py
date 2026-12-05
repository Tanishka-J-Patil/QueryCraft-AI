"""
Integration tests for /health and /api/databases HTTP endpoints.

Runnable in any standard Python environment using Starlette/FastAPI TestClient.
"""
from __future__ import annotations

import json
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
import app.services.db_registry as reg_module


@pytest.fixture
def test_client(tmp_path, monkeypatch):
    """Create a test client pointing to a clean temporary spider directory."""
    # Create a dummy database in tmp_path
    db_dir = tmp_path / "test_db"
    db_dir.mkdir()
    (db_dir / "test_db.sqlite").write_bytes(b"SQLite format 3\x00")

    # Set environment and clear caches
    monkeypatch.setenv("SPIDER_DIR", str(tmp_path))
    get_settings.cache_clear()
    reg_module._registry = None

    with TestClient(app) as client:
        yield client

    # Cleanup caches
    reg_module._registry = None
    get_settings.cache_clear()


def test_health_endpoint_http(test_client):
    """GET /health returns 200 with HealthResponse schema and no secrets."""
    response = test_client.get("/health")
    assert response.status_code == 200

    data = response.json()
    # Verify response schema fields
    assert data["status"] == "ok"
    assert data["provider"] == "groq"
    assert data["models_configured"] is True
    assert "database_registry_loaded" in data

    # Verify no secret leakage
    text = response.text
    assert "groq_api_key" not in text
    assert "api_key" not in text
    assert "sk-" not in text
    assert "gsk_" not in text


def test_databases_endpoint_http(test_client):
    """GET /api/databases returns 200 with list of DatabaseInfo objects."""
    response = test_client.get("/api/databases")
    assert response.status_code == 200

    data = response.json()
    assert isinstance(data, list)
    assert len(data) == 1

    db_item = data[0]
    assert db_item["id"] == "test_db"
    assert db_item["display_name"] == "Test Db"
    # Verify no filesystem paths are leaked
    assert "/" not in db_item["id"]
    assert "\\" not in db_item["id"]
    assert "/" not in db_item["display_name"]
    assert "\\" not in db_item["display_name"]
