"""
Unit tests for Groq provider and budget manager — Phase 4.
All tests use mocks — zero real API calls.
"""
from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.providers.api_budget import ApiBudgetManager, _ModelBudget
from app.providers.groq_client import GroqClient, CompletionResult


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _settings(**overrides) -> Settings:
    base = dict(
        groq_api_key="test-key-not-real",
        small_model="openai/gpt-oss-20b",
        strong_model="openai/gpt-oss-120b",
        app_small_rpm=20,
        app_strong_rpm=20,
        app_small_daily_request_budget=700,
        app_strong_daily_request_budget=700,
        app_small_tpm_target=6000,
        app_strong_tpm_target=6000,
        app_max_concurrent_llm_requests=1,
    )
    base.update(overrides)
    return Settings(**base)


def _mock_response(content="Working", prompt_tokens=5, completion_tokens=3):
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = content
    response.usage = MagicMock()
    response.usage.prompt_tokens = prompt_tokens
    response.usage.completion_tokens = completion_tokens
    response.usage.total_tokens = prompt_tokens + completion_tokens
    return response


def _make_client(settings: Settings) -> tuple[GroqClient, ApiBudgetManager]:
    budget = ApiBudgetManager(settings)
    client = GroqClient(settings=settings, budget=budget)
    return client, budget


# ---------------------------------------------------------------------------
# Budget manager tests
# ---------------------------------------------------------------------------

def test_budget_allows_first_request():
    s = _settings()
    bm = ApiBudgetManager(s)
    bm.check(s.small_model)  # should not raise


def test_budget_daily_exhaustion_raises():
    s = _settings(app_small_daily_request_budget=2)
    bm = ApiBudgetManager(s)
    bm.record(s.small_model, 10)
    bm.record(s.small_model, 10)
    with pytest.raises(AppError) as exc_info:
        bm.check(s.small_model)
    assert exc_info.value.code == ErrorCode.MODEL_DAILY_QUOTA


def test_budget_rpm_exhaustion_raises():
    s = _settings(app_small_rpm=1)
    bm = ApiBudgetManager(s)
    bm.record(s.small_model, 0)   # 1 request used
    with pytest.raises(AppError) as exc_info:
        bm.check(s.small_model)
    assert exc_info.value.code == ErrorCode.MODEL_RATE_LIMIT


def test_budget_tracks_per_model_separately():
    s = _settings(app_small_daily_request_budget=1)
    bm = ApiBudgetManager(s)
    bm.record(s.small_model, 100)
    # Small exhausted, strong still ok
    with pytest.raises(AppError):
        bm.check(s.small_model)
    bm.check(s.strong_model)  # should not raise


def test_budget_concurrency_slot_acquired_and_released():
    s = _settings(app_max_concurrent_llm_requests=1)
    bm = ApiBudgetManager(s)
    assert bm.acquire_slot()
    bm.release_slot()
    assert bm.acquire_slot()  # still works after release
    bm.release_slot()


def test_daily_requests_used_counter():
    s = _settings()
    bm = ApiBudgetManager(s)
    assert bm.daily_requests_used(s.small_model) == 0
    bm.record(s.small_model, 50)
    assert bm.daily_requests_used(s.small_model) == 1


# ---------------------------------------------------------------------------
# GroqClient success tests (mocked SDK)
# ---------------------------------------------------------------------------

def test_gpt_oss_passes_reasoning_effort_and_non_gpt_oss_does_not():
    s = _settings(llm_reasoning_effort="low")
    client, _ = _make_client(s)
    mock_resp = _mock_response("Working")

    with patch.object(client, "_get_client") as mock_get:
        mock_groq = MagicMock()
        mock_groq.chat.completions.create.return_value = mock_resp
        mock_get.return_value = mock_groq

        client.complete(
            model="openai/gpt-oss-20b",
            messages=[{"role": "user", "content": "Working"}],
            max_tokens=1024,
        )
        gpt_call = mock_groq.chat.completions.create.call_args
        assert gpt_call.kwargs["max_completion_tokens"] == 1024
        assert gpt_call.kwargs["reasoning_effort"] == "low"

        mock_groq.chat.completions.create.reset_mock()
        client.complete(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": "Working"}],
            max_tokens=512,
        )
        other_call = mock_groq.chat.completions.create.call_args
        assert other_call.kwargs["max_completion_tokens"] == 512
        assert "reasoning_effort" not in other_call.kwargs

def test_successful_completion():
    s = _settings()
    client, budget = _make_client(s)
    mock_resp = _mock_response("Working", prompt_tokens=5, completion_tokens=2)

    with patch.object(client, "_get_client") as mock_get:
        mock_groq = MagicMock()
        mock_groq.chat.completions.create.return_value = mock_resp
        mock_get.return_value = mock_groq

        result = client.complete(
            model=s.small_model,
            messages=[{"role": "user", "content": "Reply with only: Working"}],
            max_tokens=10,
        )

    assert isinstance(result, CompletionResult)
    assert result.content == "Working"
    assert result.prompt_tokens == 5
    assert result.completion_tokens == 2
    assert result.total_tokens == 7
    assert result.latency_ms >= 0


def test_token_usage_recorded_in_budget():
    s = _settings()
    client, budget = _make_client(s)
    mock_resp = _mock_response("Test", prompt_tokens=10, completion_tokens=5)

    with patch.object(client, "_get_client") as mock_get:
        mock_groq = MagicMock()
        mock_groq.chat.completions.create.return_value = mock_resp
        mock_get.return_value = mock_groq

        client.complete(model=s.small_model,
                        messages=[{"role": "user", "content": "hi"}], max_tokens=10)

    assert budget.daily_requests_used(s.small_model) == 1


def test_api_key_not_in_logs(caplog):
    """The API key must never appear in log output."""
    import logging
    s = _settings(groq_api_key="super-secret-key-12345")
    client, budget = _make_client(s)

    with caplog.at_level(logging.DEBUG):
        try:
            with patch.object(client, "_get_client") as mock_get:
                mock_groq = MagicMock()
                mock_groq.chat.completions.create.side_effect = RuntimeError("failed with key super-secret-key-12345")
                mock_get.return_value = mock_groq
                client.complete(model=s.small_model,
                                messages=[{"role": "user", "content": "x"}], max_tokens=5)
        except AppError:
            pass

    for record in caplog.records:
        assert "super-secret-key-12345" not in record.getMessage()


# ---------------------------------------------------------------------------
# Error normalization tests
# ---------------------------------------------------------------------------

def test_auth_error_normalized():
    s = _settings()
    client, budget = _make_client(s)

    try:
        from groq import AuthenticationError
        import httpx
        r = httpx.Response(401, request=httpx.Request("POST", "http://test"))
        auth_exc = AuthenticationError("Invalid API Key", response=r, body=None)
    except ImportError:
        pytest.skip("groq not installed")

    with patch.object(client, "_get_client") as mock_get:
        mock_groq = MagicMock()
        mock_groq.chat.completions.create.side_effect = auth_exc
        mock_get.return_value = mock_groq

        with pytest.raises(AppError) as exc_info:
            client.complete(model=s.small_model,
                            messages=[{"role": "user", "content": "x"}], max_tokens=5)

    assert exc_info.value.code == ErrorCode.MODEL_AUTH_ERROR


def test_rate_limit_error_normalized():
    s = _settings()
    client, budget = _make_client(s)

    try:
        from groq import RateLimitError
        import httpx
        r = httpx.Response(429, request=httpx.Request("POST", "http://test"), headers={"retry-after": "5"})
        rl_exc = RateLimitError("Rate limit exceeded", response=r, body=None)
    except ImportError:
        pytest.skip("groq not installed")

    with patch.object(client, "_get_client") as mock_get, patch("app.providers.groq_client.time.sleep"):
        mock_groq = MagicMock()
        mock_groq.chat.completions.create.side_effect = rl_exc
        mock_get.return_value = mock_groq

        with pytest.raises(AppError) as exc_info:
            client.complete(model=s.small_model,
                            messages=[{"role": "user", "content": "x"}], max_tokens=5)

    assert exc_info.value.code in (ErrorCode.MODEL_RATE_LIMIT, ErrorCode.MODEL_DAILY_QUOTA)


def test_missing_key_raises_auth_error():
    s = _settings(groq_api_key="")
    client, budget = _make_client(s)
    with pytest.raises(AppError) as exc_info:
        client.complete(model=s.small_model,
                        messages=[{"role": "user", "content": "x"}], max_tokens=5)
    assert exc_info.value.code == ErrorCode.MODEL_AUTH_ERROR


def test_daily_quota_stops_before_api_call():
    """Budget exhaustion should raise BEFORE any API call is made."""
    s = _settings(app_small_daily_request_budget=0)
    client, budget = _make_client(s)

    with patch.object(client, "_get_client") as mock_get:
        mock_groq = MagicMock()
        mock_get.return_value = mock_groq

        with pytest.raises(AppError) as exc_info:
            client.complete(model=s.small_model,
                            messages=[{"role": "user", "content": "x"}], max_tokens=5)

        # API was never called
        mock_groq.chat.completions.create.assert_not_called()

    assert exc_info.value.code == ErrorCode.MODEL_DAILY_QUOTA


def test_retry_cap_on_provider_error():
    """Transient 5xx errors retry up to _MAX_TRANSIENT_RETRIES times, then fail."""
    s = _settings()
    client, budget = _make_client(s)

    try:
        from groq import APIStatusError
        err = MagicMock(spec=APIStatusError)
        err.__class__ = APIStatusError
        err.status_code = 503
        err.__str__ = lambda self: "Service Unavailable"
        err.response = MagicMock()
        err.response.headers = {}
    except ImportError:
        pytest.skip("groq not installed")

    call_count = 0

    def _side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        raise err

    with patch.object(client, "_get_client") as mock_get:
        with patch("app.providers.groq_client.time") as mock_time:
            mock_time.monotonic = time.monotonic
            mock_time.sleep = MagicMock()   # don't actually sleep in tests
            mock_groq = MagicMock()
            mock_groq.chat.completions.create.side_effect = _side_effect
            mock_get.return_value = mock_groq

            with pytest.raises(AppError) as exc_info:
                client.complete(model=s.small_model,
                                messages=[{"role": "user", "content": "x"}], max_tokens=5)

    assert exc_info.value.code == ErrorCode.MODEL_PROVIDER_ERROR
    # Retried _MAX_TRANSIENT_RETRIES times
    from app.providers.groq_client import _MAX_TRANSIENT_RETRIES
    assert call_count == _MAX_TRANSIENT_RETRIES
