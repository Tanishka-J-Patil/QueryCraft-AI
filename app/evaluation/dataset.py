"""
app/evaluation/dataset.py

Loads and samples the Spider development split for offline benchmarking.
Creates and validates the fixed manifest (75 questions, seed 42).
Never exposes gold SQL or gold results to model prompts.
"""
from __future__ import annotations

import json
import logging
import random
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class SpiderQuestion:
    question_id: int
    db_id: str
    question: str
    query: str                  # Gold SQL — evaluator ONLY


@dataclass
class BenchmarkManifest:
    dataset_version: str
    sample_size: int
    seed: int
    creation_date: str
    questions: list[dict[str, Any]]
    required_databases: list[str]


def load_spider_dev(spider_dir: Path) -> list[SpiderQuestion]:
    """Load all questions from dev.json."""
    dev_path = spider_dir / "dev.json"
    if not dev_path.exists():
        raise FileNotFoundError(f"Missing dev.json at {dev_path}")

    with open(dev_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    questions = []
    for idx, item in enumerate(data):
        questions.append(
            SpiderQuestion(
                question_id=idx,
                db_id=item["db_id"],
                question=item["question"],
                query=item["query"],
            )
        )
    return questions


def generate_manifest(
    spider_dir: Path,
    sample_size: int = 75,
    seed: int = 42,
    output_path: Path | None = None,
) -> BenchmarkManifest:
    """
    Select deterministic sample of questions with seed 42.
    Verifies that every selected database exists.
    """
    all_questions = load_spider_dev(spider_dir)
    rng = random.Random(seed)

    # Filter to questions whose database sqlite file exists
    valid_questions = []
    db_root = spider_dir / "database"

    for q in all_questions:
        sqlite_file = db_root / q.db_id / f"{q.db_id}.sqlite"
        if sqlite_file.exists():
            valid_questions.append(q)
        else:
            logger.warning("Database file missing for question %d: %s", q.question_id, q.db_id)

    # Deterministic sample
    selected = rng.sample(valid_questions, min(sample_size, len(valid_questions)))
    # Sort deterministically by question_id
    selected.sort(key=lambda x: x.question_id)

    required_dbs = sorted(set(q.db_id for q in selected))

    manifest = BenchmarkManifest(
        dataset_version="spider_dev_split",
        sample_size=len(selected),
        seed=seed,
        creation_date=datetime.now(timezone.utc).isoformat(),
        questions=[asdict(q) for q in selected],
        required_databases=required_dbs,
    )

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(asdict(manifest), f, indent=2)
        logger.info("Saved manifest (%d questions) to %s", len(selected), output_path)

    return manifest


def load_manifest(manifest_path: Path) -> BenchmarkManifest:
    """Load an existing manifest."""
    with open(manifest_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return BenchmarkManifest(**data)
