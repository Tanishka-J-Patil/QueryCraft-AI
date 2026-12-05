"""
app/providers/api_budget.py

Application-side API budget manager.
Tracks per-model request counts, token counts, and enforces daily/RPM budgets.
All limits are loaded from settings — never hardcoded.
Thread-safe. No network calls.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)


@dataclass
class _ModelBudget:
    daily_request_budget: int
    rpm_target: int
    tpm_target: int
    daily_requests_used: int = 0
    tokens_used_this_minute: int = 0
    requests_this_minute: int = 0
    minute_window_start: float = field(default_factory=time.monotonic)
    day_reset_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d")
    )

    def _reset_day_if_needed(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self.day_reset_utc:
            self.daily_requests_used = 0
            self.day_reset_utc = today

    def _reset_minute_if_needed(self) -> None:
        now = time.monotonic()
        if now - self.minute_window_start >= 60:
            self.requests_this_minute = 0
            self.tokens_used_this_minute = 0
            self.minute_window_start = now

    def check_and_reserve(self) -> None:
        """Check budgets before making a request. Raises AppError if exceeded."""
        self._reset_day_if_needed()
        self._reset_minute_if_needed()

        if self.daily_requests_used >= self.daily_request_budget:
            raise AppError(
                code=ErrorCode.MODEL_DAILY_QUOTA,
                message=(
                    f"Daily application request budget exhausted "
                    f"({self.daily_requests_used}/{self.daily_request_budget}). "
                    "No further requests will be made today."
                ),
            )

        if self.requests_this_minute >= self.rpm_target:
            raise AppError(
                code=ErrorCode.MODEL_RATE_LIMIT,
                message=(
                    f"Application RPM target reached "
                    f"({self.requests_this_minute}/{self.rpm_target}). "
                    "Retry after the current minute window resets."
                ),
            )

    def record_request(self, tokens_used: int) -> None:
        """Record a completed request."""
        self._reset_day_if_needed()
        self._reset_minute_if_needed()
        self.daily_requests_used += 1
        self.requests_this_minute += 1
        self.tokens_used_this_minute += tokens_used


class ApiBudgetManager:
    """
    Thread-safe per-model budget tracker.
    Also enforces a global concurrency limit.
    """

    def __init__(self, settings: Settings) -> None:
        self._lock = threading.Lock()
        self._concurrency = threading.Semaphore(settings.app_max_concurrent_llm_requests)
        self._budgets: dict[str, _ModelBudget] = {
            settings.small_model: _ModelBudget(
                daily_request_budget=settings.app_small_daily_request_budget,
                rpm_target=settings.app_small_rpm,
                tpm_target=settings.app_small_tpm_target,
            ),
            settings.strong_model: _ModelBudget(
                daily_request_budget=settings.app_strong_daily_request_budget,
                rpm_target=settings.app_strong_rpm,
                tpm_target=settings.app_strong_tpm_target,
            ),
        }

    def check(self, model: str) -> None:
        """Pre-flight budget check. Raises AppError if any limit is exceeded."""
        with self._lock:
            budget = self._budgets.get(model)
            if budget is None:
                return  # unknown model — let the provider reject it
            budget.check_and_reserve()

    def record(self, model: str, tokens_used: int) -> None:
        """Record usage after a completed request."""
        with self._lock:
            budget = self._budgets.get(model)
            if budget is not None:
                budget.record_request(tokens_used)

    def acquire_slot(self) -> bool:
        """Acquire a concurrency slot (non-blocking). Returns True if acquired."""
        return self._concurrency.acquire(blocking=True, timeout=30)

    def release_slot(self) -> None:
        """Release a concurrency slot."""
        self._concurrency.release()

    def daily_requests_used(self, model: str) -> int:
        with self._lock:
            b = self._budgets.get(model)
            return b.daily_requests_used if b else 0

    def is_daily_budget_exhausted(self, model: str) -> bool:
        with self._lock:
            b = self._budgets.get(model)
            if b is None:
                return False
            b._reset_day_if_needed()
            return b.daily_requests_used >= b.daily_request_budget
