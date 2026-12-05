from __future__ import annotations

import argparse
import json
import urllib.request


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--config", choices=["A0", "A1", "A2"], required=True)
    parser.add_argument("question")
    args = parser.parse_args()
    payload = json.dumps({
        "question": args.question,
        "database_id": args.db,
        "configuration": args.config,
    }).encode("utf-8")
    request = urllib.request.Request(
        "http://127.0.0.1:8000/api/query",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        status = response.status
        body = json.loads(response.read().decode("utf-8"))
    print(f"status={status}")
    print(f"model={body.get('model_used')}")
    print(f"tokens={body.get('tokens_used')}")
    print(f"error={body.get('error')}")
    print(f"sql={body.get('sql')}")
    print(f"rows={body.get('rows')}")
    print("trajectory:")
    for step in body.get("trajectory", []):
        print(f"  step={step.get('step')} status={step.get('status')} detail={step.get('detail')}")
    plan = body.get("plan") or {}
    for field in (
        "is_fallback",
        "fallback_reason",
        "replan_count",
        "validation_warnings",
        "tables",
        "filters",
        "requirements",
        "exclusions",
        "set_operation",
    ):
        print(f"plan.{field}={plan.get(field)}")


if __name__ == "__main__":
    main()
