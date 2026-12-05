from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(repo_root))

from app.core.config import get_settings
from app.services.schema_inspector import get_inspector
from app.services.sql_validator import validate_sql


def main() -> None:
    dev_path = repo_root / "data" / "spider" / "dev.json"
    settings = get_settings()
    db_root = repo_root / settings.spider_dir / "database"
    rows = json.loads(dev_path.read_text(encoding="utf-8"))
    accepted = 0
    rejected = []
    codes: Counter[str] = Counter()

    inspector = get_inspector()
    for row in rows:
        db_id = row["db_id"]
        query = row["query"]
        db_path = db_root / db_id / f"{db_id}.sqlite"
        if not db_path.exists():
            rejected.append((db_id, query, "DATABASE_NOT_FOUND", "Database file missing"))
            codes["DATABASE_NOT_FOUND"] += 1
            continue
        schema = inspector.inspect(db_id, db_path)
        result = validate_sql(
            query,
            known_tables=set(schema.table_names()),
            known_columns=schema.column_map(),
        )
        if result.is_valid:
            accepted += 1
        else:
            code = result.error_code.value if result.error_code else "UNKNOWN"
            codes[code] += 1
            rejected.append((db_id, query, code, result.error_message or ""))

    print(f"Gold validation: accepted={accepted} rejected={len(rejected)} total={len(rows)}")
    print("Rejections by code:")
    for code, count in sorted(codes.items()):
        print(f"  {code}: {count}")
    print("First 25 rejections:")
    for db_id, query, code, message in rejected[:25]:
        print(f"  {db_id} | {code} | {message} | {query}")


if __name__ == "__main__":
    main()
