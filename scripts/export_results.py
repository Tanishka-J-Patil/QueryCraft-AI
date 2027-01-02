"""
scripts/export_results.py

Aggregates benchmark results from JSONL files and produces:
1. benchmark/results_v2/summary.json (versioned metrics comparison)
2. benchmark/replay_v2/data.json (versioned question replay)
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


def export_metrics(
    results_dir: str | Path = "benchmark/results_v2",
    replay_dir: str | Path = "benchmark/replay_v2",
    experiment_version: str = "v2",
) -> None:
    results_dir = Path(results_dir)
    replay_dir = Path(replay_dir)
    configs = ["A0", "A1", "A2"]
    data_by_config = {}

    for cfg in configs:
        jsonl_path = results_dir / f"{cfg}_results.jsonl"
        items = []
        if jsonl_path.exists():
            with open(jsonl_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        items.append(json.loads(line))
        data_by_config[cfg] = items

    recorded_versions = {
        item.get("experiment_version")
        for items in data_by_config.values()
        for item in items
    }
    if recorded_versions and recorded_versions != {experiment_version}:
        raise ValueError(
            f"Cannot export mixed or unexpected benchmark versions: "
            f"{sorted(str(version) for version in recorded_versions)}"
        )

    summary = {}
    for cfg, items in data_by_config.items():
        total = len(items)
        if total == 0:
            continue
        executed = sum(1 for x in items if x["status"] == "success")
        correct = sum(1 for x in items if x.get("is_correct"))
        latencies = [x["latency_ms"] for x in items if x.get("latency_ms") is not None]
        total_tokens = sum(x.get("tokens_used") or 0 for x in items)

        summary[cfg] = {
            "total_questions": total,
            "executed_count": executed,
            "execution_success_rate": round(executed / total * 100, 1),
            "correct_count": correct,
            "execution_accuracy": round(correct / total * 100, 1),
            "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0,
            "total_tokens": total_tokens,
            "avg_tokens": round(total_tokens / total, 1),
        }

    metadata = {
        "version": experiment_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    summary["metadata"] = metadata

    # Save the summary alongside both the source results and replay data.
    # Keeping a copy in results_dir preserves the command-line export contract,
    # while replay_dir allows the replay viewer to load it directly.
    results_dir.mkdir(parents=True, exist_ok=True)
    with open(results_dir / "summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    replay_dir.mkdir(parents=True, exist_ok=True)
    with open(replay_dir / "summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    # Save replay data aligned by question_id
    q_map = {}
    for cfg in configs:
        for x in data_by_config.get(cfg, []):
            qid = x["question_id"]
            if qid not in q_map:
                q_map[qid] = {
                    "question_id": qid,
                    "db_id": x["db_id"],
                    "question": x["question"],
                    "gold_sql": x["gold_sql"],
                    "runs": {},
                }
            q_map[qid]["runs"][cfg] = {
                "generated_sql": x["generated_sql"],
                "status": x["status"],
                "model_used": x["model_used"],
                "is_correct": x.get("is_correct", False),
                "latency_ms": x.get("latency_ms", 0),
                "tokens_used": x.get("tokens_used", 0),
                "row_count": x.get("row_count", 0),
                "gold_row_count": x.get("gold_row_count", 0),
                "error_code": x.get("error_code"),
                "error_message": x.get("error_message"),
            }

    replay_dir.mkdir(parents=True, exist_ok=True)
    with open(replay_dir / "data.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "metadata": metadata,
                "summary": summary,
                "questions": list(q_map.values()),
            },
            f,
            indent=2,
        )

    print("Exported summary.json and replay data.json successfully.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-dir", default="benchmark/results_v2")
    parser.add_argument("--replay-dir", default="benchmark/replay_v2")
    parser.add_argument("--experiment-version", default="v2")
    args = parser.parse_args()
    export_metrics(
        results_dir=args.results_dir,
        replay_dir=args.replay_dir,
        experiment_version=args.experiment_version,
    )
