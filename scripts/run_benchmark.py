"""
scripts/run_benchmark.py

Benchmark runner for A0, A1, and A2 configurations.
Features:
- Resumable: skips questions already recorded in benchmark/results/{config}_results.jsonl
- Enforces application rate limits and budget
- Isolated gold SQL execution for evaluation only
- Exports per-configuration metrics
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Add repo root to sys.path
repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(repo_root))

from app.core.config import get_settings
from app.evaluation.dataset import load_manifest
from app.evaluation.evaluator import compare_results
from app.providers.api_budget import ApiBudgetManager
from app.providers.groq_client import GroqClient
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.pipeline_a2 import execute_pipeline_a2
from app.services.schema_inspector import get_inspector
from app.services.sql_executor import execute_read_only
from app.services.sql_generator import generate_and_execute_a0
from app.storage.usage_ledger import get_usage_ledger

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("benchmark")


def run_benchmark(
    config_name: str,
    limit: int | None = None,
    manifest_path: str = "benchmark/manifest_75.json",
    results_dir: str = "benchmark/results_v2",
    experiment_version: str = "v2",
) -> dict:
    _validate_results_dir(results_dir)
    settings = get_settings()
    budget = ApiBudgetManager(settings)
    client = GroqClient(settings, budget)
    ledger = get_usage_ledger(settings)
    inspector = get_inspector()

    manifest = load_manifest(Path(manifest_path))
    spider_root = Path(settings.spider_dir)
    db_root = spider_root / "database"

    res_dir = Path(results_dir)
    res_dir.mkdir(parents=True, exist_ok=True)
    res_file = res_dir / f"{config_name}_results.jsonl"

    # Load already completed question IDs (resumability)
    completed_ids = _load_completed_ids(res_file, experiment_version)

    logger.info(
        "Config: %s | Total in manifest: %d | Already completed: %d | Limit: %s",
        config_name, len(manifest.questions), len(completed_ids), str(limit),
    )

    questions_to_run = [q for q in manifest.questions if q["question_id"] not in completed_ids]
    if limit is not None:
        questions_to_run = questions_to_run[:limit]

    logger.info("Questions to run in this pass: %d", len(questions_to_run))

    total_attempted = 0
    correct_count = 0
    executed_count = 0
    run_id = uuid.uuid4().hex

    for idx, item in enumerate(questions_to_run, 1):
        q_id = item["question_id"]
        db_id = item["db_id"]
        question = item["question"]
        gold_sql = item["query"]
        sqlite_path = db_root / db_id / f"{db_id}.sqlite"

        schema = inspector.inspect(db_id, sqlite_path)

        logger.info(
            "[%d/%d] Q#%d (%s): %s",
            idx, len(questions_to_run), q_id, db_id, question[:60],
        )

        # 1. Run pipeline with retry on MODEL_RATE_LIMIT
        gen_res = None
        for attempt_idx in range(4):
            if config_name == "A0":
                gen_res = generate_and_execute_a0(
                    question, schema, settings=settings, groq_client=client, ledger=ledger,
                )
            elif config_name == "A1":
                gen_res = execute_pipeline_a1(
                    question, schema, settings=settings, groq_client=client, ledger=ledger,
                )
            elif config_name == "A2":
                gen_res = execute_pipeline_a2(
                    question, schema, settings=settings, groq_client=client, ledger=ledger,
                )
            else:
                raise ValueError(f"Unknown config {config_name}")

            if gen_res.error_code and gen_res.error_code.value == "MODEL_RATE_LIMIT":
                logger.warning("Rate limit hit on Q#%d, waiting 10s (attempt %d/4)...", q_id, attempt_idx + 1)
                time.sleep(10.0)
            else:
                break

        stop_error_codes = {"MODEL_DAILY_QUOTA", "MODEL_AUTH_ERROR"}
        error_code = gen_res.error_code.value if gen_res.error_code else None
        if error_code in stop_error_codes:
            logger.error(
                "Stopping benchmark because %s occurred on Q#%d. "
                "No record was written for this question. Resume with the same --version and --results-dir.",
                error_code,
                q_id,
            )
            break

        # 2. Run gold query in evaluator
        gold_rows: list[list] = []
        gold_error: str | None = None
        try:
            gold_exec = execute_read_only(gold_sql, sqlite_path, timeout_seconds=10, max_rows=500)
            gold_rows = gold_exec.rows
        except Exception as exc:
            gold_error = str(exc)

        # 3. Compare results
        is_correct = False
        if gen_res.status == "success" and gold_error is None:
            is_correct = compare_results(gen_res.rows, gold_rows, gold_sql=gold_sql)

        total_attempted += 1
        if gen_res.status == "success":
            executed_count += 1
        if is_correct:
            correct_count += 1

        record = {
            "question_id": q_id,
            "db_id": db_id,
            "question": question,
            "gold_sql": gold_sql,
            "generated_sql": gen_res.sql,
            "status": gen_res.status,
            "model_used": gen_res.model_used,
            "is_correct": is_correct,
            "row_count": gen_res.row_count,
            "gold_row_count": len(gold_rows),
            "tokens_used": gen_res.tokens_used,
            "latency_ms": gen_res.latency_ms,
            "error_code": gen_res.error_code.value if gen_res.error_code else None,
            "error_message": gen_res.error_message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "experiment_version": experiment_version,
            "run_id": run_id,
            "repair_attempts": gen_res.repair_attempts,
            "escalated": gen_res.escalated,
            "routing_reason": gen_res.routing_reason,
            "plan_status": _plan_status(gen_res.plan, gen_res.error_code),
            "replan_count": (gen_res.plan or {}).get("replan_count", 0),
            "is_fallback": bool((gen_res.plan or {}).get("is_fallback", False)),
            "validation_warnings": (gen_res.plan or {}).get("validation_warnings", []),
            "gold_error": gold_error,
            "result_capped": bool(gen_res.truncated or len(gold_rows) >= 200),
            "small_model": settings.small_model,
            "strong_model": settings.strong_model,
            "a1_model": settings.a1_model,
        }

        with open(res_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")

        # Rate limit pause to stay well within 20 RPM
        time.sleep(2.0)

    logger.info(
        "Pass completed. Executed: %d/%d (%.1f%%) | Correct: %d/%d (%.1f%%)",
        executed_count, total_attempted,
        (executed_count / total_attempted * 100) if total_attempted else 0,
        correct_count, total_attempted,
        (correct_count / total_attempted * 100) if total_attempted else 0,
    )

    return {
        "config": config_name,
        "attempted": total_attempted,
        "executed": executed_count,
        "correct": correct_count,
    }


def _load_completed_ids(results_file: Path, experiment_version: str) -> set[int]:
    latest: dict[int, dict] = {}
    if not results_file.exists():
        return set()
    with open(results_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if record.get("experiment_version") != experiment_version:
                raise ValueError(
                    f"Refusing to mix benchmark version "
                    f"{record.get('experiment_version')!r} with {experiment_version!r} "
                    f"in {results_file}."
                )
            latest[int(record["question_id"])] = record
    rerunnable = {
        "MODEL_RATE_LIMIT",
        "MODEL_DAILY_QUOTA",
        "MODEL_AUTH_ERROR",
        "MODEL_UNAVAILABLE",
        "MODEL_PROVIDER_ERROR",
    }
    return {
        question_id
        for question_id, record in latest.items()
        if record.get("error_code") not in rerunnable
    }


def _validate_results_dir(results_dir: str) -> None:
    path = Path(results_dir)
    if "archive" in {part.lower() for part in path.parts}:
        raise ValueError("Refusing benchmark results dir containing 'archive'.")


def _plan_status(plan: dict | None, error_code=None) -> str:
    if error_code is not None and getattr(error_code, "value", error_code) == "PLANNER_FAILED":
        return "failed"
    if not plan:
        return "n/a"
    if plan.get("replan_count", 0) > 0:
        return "replanned"
    if plan.get("blocking_issues") or plan.get("is_fallback"):
        return "failed"
    return "ok"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", choices=["A0", "A1", "A2"], required=True)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--manifest", default="benchmark/manifest_75.json")
    parser.add_argument("--results-dir", default="benchmark/results_v2")
    parser.add_argument("--experiment-version", "--version", dest="experiment_version", default="v2")
    args = parser.parse_args()

    run_benchmark(
        args.config,
        limit=args.limit,
        manifest_path=args.manifest,
        results_dir=args.results_dir,
        experiment_version=args.experiment_version,
    )
