"""
app/services/general_qa.py

Handles general conceptual questions and explains limitations honestly.
- Never generates SQL
- Never touches any database
- Never claims live web access or real-time data
- Dispatches to GroqClient (small model by default)
- Records usage to the usage ledger
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
import uuid

from app.core.config import Settings
from app.core.errors import AppError
from app.providers.groq_client import GroqClient
from app.services.intent import IntentResult
from app.storage.usage_ledger import UsageLedger, UsageRecord

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "You are QueryCraft AI's general assistant. "
    "Provide clear, concise, and helpful answers to conceptual and technical questions. "
    "You do NOT have live web access or access to real-time external data (e.g. current weather, "
    "live sports scores, real-time stock prices). Never fabricate current events or real-time facts. "
    "Do not generate SQL or reference database queries."
)

_LIVE_DATA_REFUSAL = (
    "I cannot retrieve live or real-time external data (such as current weather, stock prices, "
    "or live traffic). QueryCraft AI is designed for natural-language database querying and "
    "general knowledge assistance without external web integrations."
)


@dataclass
class GeneralQAResult:
    request_id: str
    answer: str
    model_used: str
    latency_ms: float
    error: str | None = None


def answer_general_question(
    question: str,
    intent_result: IntentResult,
    *,
    settings: Settings,
    groq_client: GroqClient,
    ledger: UsageLedger,
    request_id: str | None = None,
) -> GeneralQAResult:
    """
    Answer a general conceptual question.
    Never generates or executes SQL.
    """
    req_id = request_id or str(uuid.uuid4())
    t0 = time.monotonic()

    # Honest handling of live external data requests
    if intent_result.is_live_data_request:
        latency = (time.monotonic() - t0) * 1000
        # No LLM call needed for standard refusal
        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="general",
                configuration="general",
                model="none",
                routing_reason="live_data_refusal",
                escalated=False,
                attempt=1,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                latency_ms=round(latency, 2),
                status="success",
            )
        )
        return GeneralQAResult(
            request_id=req_id,
            answer=_LIVE_DATA_REFUSAL,
            model_used="rule_based",
            latency_ms=round(latency, 2),
        )

    # General LLM answer via small model
    model = settings.small_model
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]

    try:
        completion = groq_client.complete(
            model=model,
            messages=messages,
            max_tokens=512,
            temperature=0.2,
        )
        latency = (time.monotonic() - t0) * 1000

        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="general",
                configuration="general",
                model=model,
                routing_reason="general_qa",
                escalated=False,
                attempt=1,
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                total_tokens=completion.total_tokens,
                latency_ms=completion.latency_ms,
                status="success",
            )
        )

        return GeneralQAResult(
            request_id=req_id,
            answer=completion.content,
            model_used=model,
            latency_ms=round(latency, 2),
        )

    except AppError as exc:
        latency = (time.monotonic() - t0) * 1000
        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="general",
                configuration="general",
                model=model,
                routing_reason="general_qa",
                escalated=False,
                attempt=1,
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                latency_ms=round(latency, 2),
                status="error",
                error_type=exc.code.value,
            )
        )
        return GeneralQAResult(
            request_id=req_id,
            answer="",
            model_used=model,
            latency_ms=round(latency, 2),
            error=exc.message,
        )
