"""
Unit tests for general_qa.py — Phase 5.
Verifies honest refusal for live data and mock LLM answering for conceptual queries.
"""
from __future__ import annotations

from unittest.mock import MagicMock
import pytest

from app.core.config import Settings
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.general_qa import answer_general_question
from app.services.intent import classify_intent
from app.storage.usage_ledger import UsageLedger


def _settings(tmp_path) -> Settings:
    return Settings(
        groq_api_key="mock-key",
        small_model="openai/gpt-oss-20b",
        strong_model="openai/gpt-oss-120b",
        usage_ledger_path=str(tmp_path / "usage.jsonl"),
    )


def test_live_data_returns_honest_refusal(tmp_path):
    settings = _settings(tmp_path)
    ledger = UsageLedger(settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)

    intent_res = classify_intent("Show me the weather in Pune")
    result = answer_general_question(
        "Show me the weather in Pune",
        intent_res,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert "live or real-time external data" in result.answer
    assert result.model_used == "rule_based"
    # Never called LLM
    mock_client.complete.assert_not_called()

    # Recorded to ledger
    records = ledger.read_records()
    assert len(records) == 1
    assert records[0]["path"] == "general"
    assert records[0]["routing_reason"] == "live_data_refusal"


def test_general_conceptual_calls_llm(tmp_path):
    settings = _settings(tmp_path)
    ledger = UsageLedger(settings.usage_ledger_path)
    mock_client = MagicMock(spec=GroqClient)
    mock_client.complete.return_value = CompletionResult(
        content="Supervised learning uses labeled data...",
        model=settings.small_model,
        prompt_tokens=25,
        completion_tokens=40,
        total_tokens=65,
        latency_ms=120.5,
    )

    intent_res = classify_intent("Explain supervised vs unsupervised learning")
    result = answer_general_question(
        "Explain supervised vs unsupervised learning",
        intent_res,
        settings=settings,
        groq_client=mock_client,
        ledger=ledger,
    )

    assert "Supervised learning" in result.answer
    assert result.model_used == settings.small_model
    mock_client.complete.assert_called_once()

    # Recorded to ledger
    records = ledger.read_records()
    assert len(records) == 1
    assert records[0]["path"] == "general"
    assert records[0]["total_tokens"] == 65
