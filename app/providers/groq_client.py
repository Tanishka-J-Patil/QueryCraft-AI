"""
app/providers/groq_client.py

Thin wrapper around the Groq SDK.
- Loads API key and model IDs from settings (never hardcoded)
- Captures real token usage and latency
- Normalizes provider errors to AppError with ErrorCode
- Bounded retry with exponential backoff + jitter for transient 5xx
- Respects Retry-After headers for 429s
- Stops immediately on daily quota exhaustion, auth errors, unknown model
- Enforces concurrency limit via ApiBudgetManager
- Never logs the API key

IMPORTANT: No real API calls are made in this module during import.
           All live calls require the key to be set in .env.
"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings, get_settings
from app.core.errors import AppError, ErrorCode
from app.providers.api_budget import ApiBudgetManager

logger = logging.getLogger(__name__)

# Max retries for transient 5xx errors
_MAX_TRANSIENT_RETRIES = 3
_BASE_BACKOFF_SECONDS = 1.0
_MAX_BACKOFF_SECONDS = 30.0


@dataclass
class CompletionResult:
    content: str
    model: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    latency_ms: float


class GroqClient:
    """
    Wraps the Groq SDK. Never stores the API key in logs or repr.
    All errors are normalized to AppError.
    """

    def __init__(self, settings: Settings, budget: ApiBudgetManager) -> None:
        self._settings = settings
        self._budget = budget
        self._client: Any = None  # lazy init avoids import-time key requirement

    def _get_client(self) -> Any:
        if self._client is None:
            key = self._settings.groq_api_key.get_secret_value()
            if not key:
                raise AppError(
                    code=ErrorCode.MODEL_AUTH_ERROR,
                    message="GROQ_API_KEY is not set. Add it to your .env file.",
                )
            try:
                from groq import Groq
                self._client = Groq(api_key=key)
            except Exception as exc:
                raise AppError(
                    code=ErrorCode.MODEL_PROVIDER_ERROR,
                    message=f"Failed to initialize Groq client: {type(exc).__name__}",
                ) from exc
        return self._client

    def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> CompletionResult:
        """
        Make a chat completion request.
        Applies budget checks, concurrency control, retry logic.
        Returns CompletionResult with real usage values.
        """
        # Pre-flight budget check
        self._budget.check(model)

        # Acquire concurrency slot
        if not self._budget.acquire_slot():
            raise AppError(
                code=ErrorCode.MODEL_RATE_LIMIT,
                message="Concurrency limit reached. Please retry shortly.",
            )

        try:
            return self._complete_with_retry(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        finally:
            self._budget.release_slot()

    def _complete_with_retry(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        client = self._get_client()
        last_exc: Exception | None = None

        for attempt in range(1, _MAX_TRANSIENT_RETRIES + 1):
            t0 = time.monotonic()
            try:
                create_kwargs: dict[str, Any] = dict(
                    model=model,
                    messages=messages,
                    max_completion_tokens=max_tokens,
                    temperature=temperature,
                )
                if model.startswith("openai/gpt-oss"):
                    create_kwargs["reasoning_effort"] = self._settings.llm_reasoning_effort
                response = client.chat.completions.create(**create_kwargs)
                latency_ms = (time.monotonic() - t0) * 1000

                usage = getattr(response, "usage", None)
                prompt_tokens = getattr(usage, "prompt_tokens", None)
                completion_tokens = getattr(usage, "completion_tokens", None)
                total_tokens = getattr(usage, "total_tokens", None)

                tokens_for_budget = total_tokens or 0
                self._budget.record(model, tokens_for_budget)

                content = response.choices[0].message.content or ""
                return CompletionResult(
                    content=content,
                    model=model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    latency_ms=round(latency_ms, 2),
                )

            except Exception as exc:
                latency_ms = (time.monotonic() - t0) * 1000
                normalized = self._normalize_error(exc, model)

                # Non-retriable errors — stop immediately
                if normalized.code in (
                    ErrorCode.MODEL_AUTH_ERROR,
                    ErrorCode.MODEL_DAILY_QUOTA,
                    ErrorCode.MODEL_UNAVAILABLE,
                ):
                    raise normalized from exc

                # 429 rate limit — respect Retry-After if present
                if normalized.code == ErrorCode.MODEL_RATE_LIMIT:
                    retry_after = _extract_retry_after(exc)
                    wait = retry_after if retry_after else _backoff(attempt)
                    logger.warning(
                        "Rate limit on attempt %d/%d for model %s; waiting %.1fs",
                        attempt, _MAX_TRANSIENT_RETRIES, model, wait,
                    )
                    if attempt < _MAX_TRANSIENT_RETRIES:
                        time.sleep(wait)
                        last_exc = normalized
                        continue
                    raise normalized from exc

                # Transient 5xx — exponential backoff
                if normalized.code == ErrorCode.MODEL_PROVIDER_ERROR:
                    wait = _backoff(attempt)
                    logger.warning(
                        "Transient provider error attempt %d/%d for model %s; waiting %.1fs: %s",
                        attempt, _MAX_TRANSIENT_RETRIES, model, wait, normalized.message,
                    )
                    if attempt < _MAX_TRANSIENT_RETRIES:
                        time.sleep(wait)
                        last_exc = normalized
                        continue
                    raise normalized from exc

                raise normalized from exc

        raise last_exc or AppError(
            code=ErrorCode.MODEL_PROVIDER_ERROR,
            message="Max retries exceeded.",
        )

    def _normalize_error(self, exc: Exception, model: str) -> AppError:
        """Map Groq SDK exceptions to AppError with ErrorCode."""
        exc_type = type(exc).__name__
        exc_str = str(exc)

        # Import Groq exception types lazily to avoid import errors if groq not installed
        try:
            from groq import AuthenticationError, RateLimitError, APIStatusError
        except ImportError:
            AuthenticationError = type(None)  # type: ignore[assignment,misc]
            RateLimitError = type(None)       # type: ignore[assignment,misc]
            APIStatusError = type(None)       # type: ignore[assignment,misc]

        try:
            from groq._exceptions import PermissionDeniedError, NotFoundError
        except ImportError:
            PermissionDeniedError = type(None)  # type: ignore[assignment,misc]
            NotFoundError = type(None)           # type: ignore[assignment,misc]

        if isinstance(exc, AuthenticationError):
            return AppError(
                code=ErrorCode.MODEL_AUTH_ERROR,
                message="Invalid or missing Groq API key. Check GROQ_API_KEY in .env.",
            )

        if isinstance(exc, RateLimitError):
            # Distinguish daily quota from per-minute rate limit
            if "daily" in exc_str.lower() or "day" in exc_str.lower():
                return AppError(
                    code=ErrorCode.MODEL_DAILY_QUOTA,
                    message=f"Daily quota exhausted for model '{model}'.",
                )
            return AppError(
                code=ErrorCode.MODEL_RATE_LIMIT,
                message=f"Rate limit hit for model '{model}'.",
                details={"retry_after": _extract_retry_after(exc)},
            )

        if isinstance(exc, (PermissionDeniedError, NotFoundError)):
            return AppError(
                code=ErrorCode.MODEL_UNAVAILABLE,
                message=(
                    f"Model '{model}' is not accessible with the current API key. "
                    "Verify the model ID in .env."
                ),
            )

        if isinstance(exc, APIStatusError):
            status = getattr(exc, "status_code", None)
            if status and status >= 500:
                return AppError(
                    code=ErrorCode.MODEL_PROVIDER_ERROR,
                    message=f"Groq returned a server error (HTTP {status}).",
                )

        # Generic fallback
        return AppError(
            code=ErrorCode.MODEL_PROVIDER_ERROR,
            message=f"Provider error ({exc_type}): check Groq status.",
        )


def _extract_retry_after(exc: Exception) -> float | None:
    """Try to extract Retry-After seconds from the exception or its response headers."""
    response = getattr(exc, "response", None)
    if response is not None:
        headers = getattr(response, "headers", {})
        retry_after = headers.get("retry-after") or headers.get("x-ratelimit-reset-requests")
        if retry_after:
            try:
                return float(retry_after)
            except (ValueError, TypeError):
                pass
    return None


def _backoff(attempt: int) -> float:
    """Exponential backoff with jitter."""
    base = min(_BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)), _MAX_BACKOFF_SECONDS)
    return base + random.uniform(0, base * 0.1)


# ---------------------------------------------------------------------------
# scripts/check_groq.py helper (called only with explicit user approval)
# ---------------------------------------------------------------------------

def smoke_test(settings: Settings, budget: ApiBudgetManager) -> dict[str, dict]:
    """
    Make one tiny completion per model to verify inference access.
    Returns {model_id: {"ok": bool, "latency_ms": float, "tokens": int|None, "error": str|None}}
    NEVER called automatically — only from scripts/check_groq.py after user approval.
    """
    client = GroqClient(settings=settings, budget=budget)
    results: dict[str, dict] = {}
    for model in (settings.small_model, settings.strong_model):
        try:
            result = client.complete(
                model=model,
                messages=[{"role": "user", "content": "Reply with only: Working"}],
                max_tokens=10,
            )
            results[model] = {
                "ok": True,
                "latency_ms": result.latency_ms,
                "tokens": result.total_tokens,
                "error": None,
            }
            logger.info("Model %s: OK (%.0fms, %s tokens)", model, result.latency_ms, result.total_tokens)
        except AppError as exc:
            results[model] = {
                "ok": False,
                "latency_ms": None,
                "tokens": None,
                "error": exc.message,
            }
            logger.error("Model %s: FAILED — %s", model, exc.message)
    return results
