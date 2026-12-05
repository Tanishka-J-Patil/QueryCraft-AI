from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_default_config_loads() -> None:
    s = Settings()
    assert s.app_env == "development"
    assert s.app_host == "127.0.0.1"
    assert s.app_port == 8000
    assert s.llm_provider == "groq"
    assert s.default_configuration == "A2"
    assert s.max_question_chars == 1000
    assert s.max_result_rows == 200
    assert s.sql_timeout_seconds == 5
    assert s.max_repair_attempts == 2


def test_invalid_configuration_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(default_configuration="A3")  # type: ignore[arg-type]


def test_invalid_repair_attempts() -> None:
    with pytest.raises(ValidationError):
        Settings(max_repair_attempts=3)


def test_key_not_in_repr() -> None:
    s = Settings()
    r = repr(s)
    # SecretStr should redact the value; "api_key" should NOT appear in repr
    assert "api_key" not in r


def test_valid_repair_attempts() -> None:
    for val in (0, 1, 2):
        s = Settings(max_repair_attempts=val)
        assert s.max_repair_attempts == val
