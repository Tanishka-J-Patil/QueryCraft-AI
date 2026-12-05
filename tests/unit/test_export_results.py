from __future__ import annotations

import json

import pytest

from scripts.export_results import export_metrics
from scripts.run_benchmark import _load_completed_ids, _validate_results_dir, _plan_status
from app.core.errors import ErrorCode


def test_export_metrics_keeps_versions_separate_and_exports_failures(tmp_path):
    results_dir = tmp_path / "results_v2"
    replay_dir = tmp_path / "replay_v2"
    results_dir.mkdir()
    rows = [
        {
            "question_id": 1,
            "db_id": "sample",
            "question": "List records",
            "gold_sql": "SELECT name FROM item",
            "generated_sql": "SELECT name FROM item",
            "status": "success",
            "model_used": "openai/gpt-oss-20b",
            "is_correct": True,
            "row_count": 1,
            "gold_row_count": 1,
            "tokens_used": 20,
            "latency_ms": 100.0,
            "experiment_version": "v2",
        },
        {
            "question_id": 2,
            "db_id": "sample",
            "question": "Show missing column",
            "gold_sql": "SELECT missing FROM item",
            "generated_sql": "SELECT missing FROM item",
            "status": "error",
            "model_used": "openai/gpt-oss-20b",
            "is_correct": False,
            "row_count": 0,
            "gold_row_count": 1,
            "tokens_used": 15,
            "latency_ms": 80.0,
            "error_code": "UNKNOWN_TABLE_OR_COLUMN",
            "error_message": "Unknown column",
            "experiment_version": "v2",
        },
    ]
    (results_dir / "A0_results.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )

    export_metrics(results_dir=results_dir, replay_dir=replay_dir, experiment_version="v2")

    summary = json.loads((results_dir / "summary.json").read_text(encoding="utf-8"))
    replay = json.loads((replay_dir / "data.json").read_text(encoding="utf-8"))
    assert summary["metadata"]["version"] == "v2"
    assert summary["A0"]["total_questions"] == 2
    assert summary["A0"]["executed_count"] == 1
    assert summary["A0"]["correct_count"] == 1
    failed_run = replay["questions"][1]["runs"]["A0"]
    assert failed_run["error_code"] == "UNKNOWN_TABLE_OR_COLUMN"
    assert failed_run["error_message"] == "Unknown column"


def test_export_metrics_rejects_mixed_version_rows(tmp_path):
    results_dir = tmp_path / "results_v2"
    results_dir.mkdir()
    legacy_row = {"question_id": 1, "experiment_version": "v1"}
    (results_dir / "A0_results.jsonl").write_text(
        json.dumps(legacy_row) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="mixed or unexpected benchmark versions"):
        export_metrics(results_dir=results_dir, replay_dir=tmp_path / "replay_v2")


def test_benchmark_resume_refuses_unversioned_historical_results(tmp_path):
    results_file = tmp_path / "A0_results.jsonl"
    results_file.write_text(
        json.dumps({"question_id": 13}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Refusing to mix benchmark version"):
        _load_completed_ids(results_file, "v2")


def test_benchmark_resume_last_record_and_provider_failures(tmp_path):
    results_file = tmp_path / "A0_results.jsonl"
    rows = [
        {"question_id": 1, "experiment_version": "v2", "error_code": "MODEL_RATE_LIMIT"},
        {"question_id": 1, "experiment_version": "v2", "error_code": "INVALID_SQL"},
        {"question_id": 2, "experiment_version": "v2", "error_code": "MODEL_AUTH_ERROR"},
        {"question_id": 3, "experiment_version": "v2", "error_code": None},
    ]
    results_file.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )
    completed = _load_completed_ids(results_file, "v2")
    assert completed == {1, 3}


def test_benchmark_results_dir_archive_is_refused(tmp_path):
    with pytest.raises(ValueError, match="archive"):
        _validate_results_dir(str(tmp_path / "archive" / "v1"))


def test_benchmark_plan_status_values():
    assert _plan_status(None) == "n/a"
    assert _plan_status({"replan_count": 1}) == "replanned"
    assert _plan_status({"blocking_issues": ["no tables"]}, ErrorCode.PLANNER_FAILED) == "failed"
