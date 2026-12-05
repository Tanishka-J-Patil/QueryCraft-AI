"""
scripts/check_groq.py

Smoke-test script for Groq API access.
Loads GROQ_API_KEY from .env and fails clearly if missing.
Makes one tiny completion to each model (prompt "Reply with only: Working").
Prints model ID, success/failure, latency and token usage.
NEVER prints the API key or any secret.

Run ONLY after the user approves live API calls (Phase 4 gate).
Usage: python scripts/check_groq.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Ensure repo root is on sys.path
repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(repo_root))

from app.core.config import get_settings
from app.providers.api_budget import ApiBudgetManager
from app.providers.groq_client import smoke_test


def main() -> int:
    settings = get_settings()

    key_val = settings.groq_api_key.get_secret_value()
    if not key_val:
        print("ERROR: GROQ_API_KEY is not set in .env")
        print("       Copy .env.example to .env and add your key.")
        return 1

    print(f"Provider : {settings.llm_provider}")
    print(f"Small    : {settings.small_model}")
    print(f"Strong   : {settings.strong_model}")
    print("-" * 50)

    budget = ApiBudgetManager(settings)
    results = smoke_test(settings, budget)

    all_ok = True
    for model, info in results.items():
        status = "OK" if info["ok"] else "FAILED"
        latency = f"{info['latency_ms']:.0f}ms" if info["latency_ms"] is not None else "N/A"
        tokens = str(info["tokens"]) if info["tokens"] is not None else "N/A"
        error = f" | error: {info['error']}" if info["error"] else ""
        print(f"[{status:6}] {model:<40} latency={latency} tokens={tokens}{error}")
        if not info["ok"]:
            all_ok = False

    print("-" * 50)
    if all_ok:
        print("Both models accessible. Phase 4 gate: PASS")
        return 0
    else:
        print("One or more models FAILED. Do not proceed to Phase 5.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
