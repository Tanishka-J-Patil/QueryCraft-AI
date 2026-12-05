"""
app/evaluation/runner.py

Runs benchmark evaluation using the fixed manifest.
Executes Gold vs Gold verification to confirm 100% equivalence baseline.
Evaluates A0, A1, A2 pipelines against gold queries.
Saves resumable results to benchmark/results/.
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.evaluation.dataset import BenchmarkManifest, load_manifest
from app.evaluation.evaluator import compare_results
from app.providers.groq_client import GroqClient
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.pipeline_a2 import execute_pipeline_a2
from app.services.schema_inspector import SchemaInfo, get_inspector
from app.services.sql_executor import execute_read_only
from app.services.sql_generator import generate_and_execute_a0
from app.storage.usage_ledger import UsageLedger

logger = logging.getLogger(__name__)


def run_gold_vs_gold_check(manifest: BenchmarkManifest, spider_dir: Path) -> dict[str, Any]:
    """
    Execute each gold query against itself using the evaluator.
    Must score exactly 100% (75/75) to pass the equivalence baseline.
    """
    total = len(manifest.questions)
    passed = 0
    failures = []
    db_root = spider_dir / "database"

    for item in manifest.questions:
        q_id = item["question_id"]
        db_id = item["db_id"]
        gold_sql = item["query"]
        sqlite_path = db_root / db_id / f"{db_id}.sqlite"

        try:
            res1 = execute_read_only(gold_sql, sqlite_path, timeout_seconds=10, max_rows=500)
            res2 = execute_read_only(gold_sql, sqlite_path, timeout_seconds=10, max_rows=500)
            is_match = compare_results(res1.rows, res2.rows, gold_sql=gold_sql)
            if is_match:
                passed += 1
            else:
                failures.append({"question_id": q_id, "db_id": db_id, "error": "Mismatch in self-comparison"})
        except Exception as exc:
            failures.append({"question_id": q_id, "db_id": db_id, "error": str(exc)})

    accuracy = (passed / total) * 100 if total > 0 else 0.0
    return {
        "total": total,
        "passed": passed,
        "failed": len(failures),
        "accuracy": accuracy,
        "failures": failures,
    }
