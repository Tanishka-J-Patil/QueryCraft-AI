"""Phase 0 audit script - no API calls, read-only."""
import json
import pathlib
import sys

repo_root = pathlib.Path(r"c:/Users/HP/OneDrive/Desktop/Tanishka/QueryCraft-AI")
spider_dir = repo_root / "data" / "spider"

# --- Spider dev.json ---
dev_path = spider_dir / "dev.json"
tables_path = spider_dir / "tables.json"
db_root = spider_dir / "database"

if not dev_path.exists():
    print("MISSING: data/spider/dev.json")
    sys.exit(1)
if not tables_path.exists():
    print("MISSING: data/spider/tables.json")

with open(dev_path, encoding="utf-8") as f:
    dev = json.load(f)

print(f"dev.json entries: {len(dev)}")
db_ids = sorted(set(q["db_id"] for q in dev))
print(f"distinct db_ids in dev.json: {len(db_ids)}")

# Check SQLite files
missing = []
present = []
for db_id in db_ids:
    sqlite_path = db_root / db_id / f"{db_id}.sqlite"
    if not sqlite_path.exists():
        missing.append(db_id)
    else:
        present.append(db_id)

print(f"SQLite files present: {len(present)}")
print(f"SQLite files MISSING: {len(missing)}")
for m in missing:
    print(f"  MISSING: {m}")

# Count database folders
db_folders = [d.name for d in db_root.iterdir() if d.is_dir()] if db_root.exists() else []
print(f"\nTotal database folders: {len(db_folders)}")
print(f"Dev db_ids referenced: {len(db_ids)}")
unreferenced = sorted(set(db_folders) - set(db_ids))
print(f"Folders not in dev.json: {len(unreferenced)}")

# Check .gitignore
gitignore_path = repo_root / ".gitignore"
if gitignore_path.exists():
    content = gitignore_path.read_text()
    checks = {
        ".env": ".env" in content,
        "data/": "data/" in content,
        "__pycache__/": "__pycache__/" in content,
        ".venv/": ".venv/" in content,
    }
    print("\n.gitignore checks:")
    for k, v in checks.items():
        print(f"  {k}: {'OK' if v else 'MISSING'}")
else:
    print("\n.gitignore: NOT FOUND")

# Check .env.example / .env
env_example = repo_root / ".env.example"
env_file = repo_root / ".env"
print(f"\n.env.example: {'exists' if env_example.exists() else 'MISSING'}")
print(f".env: {'exists (never read)' if env_file.exists() else 'not present'}")

# Existing code files (non-data)
print("\nExisting non-data files:")
for p in sorted(repo_root.rglob("*")):
    rel = p.relative_to(repo_root)
    parts = rel.parts
    if parts[0] == "data":
        continue
    if p.is_file():
        print(f"  {rel}")
