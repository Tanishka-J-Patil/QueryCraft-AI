from __future__ import annotations

import json
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(repo_root))

from app.core.config import get_settings
from app.services.model_router import decide_route
from app.services.schema_inspector import get_inspector


def main() -> None:
    manifest_path = repo_root / "benchmark" / "manifest_75.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    settings = get_settings()
    db_root = repo_root / settings.spider_dir / "database"
    inspector = get_inspector()
    small_ids = []
    strong_ids = []
    for item in manifest["questions"]:
        db_id = item["db_id"]
        db_path = db_root / db_id / f"{db_id}.sqlite"
        schema = inspector.inspect(db_id, db_path)
        decision = decide_route(item["question"], schema, settings)
        if decision.initial_model == settings.strong_model:
            strong_ids.append(int(item["question_id"]))
        else:
            small_ids.append(int(item["question_id"]))
    print(f"Small model: {len(small_ids)}")
    print(f"Strong model: {len(strong_ids)}")
    print("Strong IDs: " + ", ".join(str(value) for value in sorted(strong_ids)))


if __name__ == "__main__":
    main()
