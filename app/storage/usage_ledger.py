"""
app/storage/usage_ledger.py

Records each model request to a JSON Lines file.
Thread-safe. Never logs API keys, auth headers, or raw prompts.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass
class UsageRecord:
    request_id: str
    timestamp_utc: str
    path: str                   # "database" | "general"
    configuration: str          # "A0" | "A1" | "A2" | "general"
    model: str
    routing_reason: str | None
    escalated: bool
    attempt: int
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    latency_ms: float
    status: str                 # "success" | "error"
    error_type: str | None = None
    # Benchmark-specific metadata (optional)
    question_id: int | None = None
    db_id: str | None = None
    generated_sql: str | None = None
    execution_status: str | None = None
    result_hash: str | None = None
    evaluator_outcome: str | None = None
    repair_attempts: int | None = None


class UsageLedger:
    """Thread-safe JSONL ledger for tracking usage and benchmark runs."""

    def __init__(self, ledger_path: str) -> None:
        self._path = Path(ledger_path)
        self._lock = threading.Lock()
        self._ensure_parent_dir()

    def _ensure_parent_dir(self) -> None:
        if not self._path.parent.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, entry: UsageRecord) -> None:
        """Append one record to the JSONL ledger."""
        data = asdict(entry)
        line = json.dumps(data) + "\n"
        with self._lock:
            self._ensure_parent_dir()
            with open(self._path, "a", encoding="utf-8") as f:
                f.write(line)

    def read_records(self) -> list[dict[str, Any]]:
        """Read all records from the ledger (for analysis/replay)."""
        if not self._path.exists():
            return []
        records = []
        with self._lock:
            with open(self._path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        records.append(json.loads(line))
        return records


_ledger_instance: UsageLedger | None = None


def get_usage_ledger(settings: Settings) -> UsageLedger:
    global _ledger_instance
    if _ledger_instance is None:
        _ledger_instance = UsageLedger(settings.usage_ledger_path)
    return _ledger_instance
