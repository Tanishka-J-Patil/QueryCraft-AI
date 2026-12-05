from __future__ import annotations

from pathlib import Path

from app.api.schemas import DatabaseInfo
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode


class DatabaseRegistry:
    """Scans a Spider-layout directory and provides safe path resolution."""

    def __init__(self, settings: Settings) -> None:
        self._db_map: dict[str, Path] = {}
        spider_root = Path(settings.spider_dir)
        search_dirs: list[Path] = []
        if (spider_root / "database").is_dir():
            search_dirs.append(spider_root / "database")
        if spider_root.is_dir():
            search_dirs.append(spider_root)

        for root in search_dirs:
            for db_dir in root.iterdir():
                if not db_dir.is_dir() or db_dir.name == "database":
                    continue
                db_id = db_dir.name
                if db_id in self._db_map:
                    continue
                candidate = db_dir / f"{db_id}.sqlite"
                if candidate.is_file():
                    self._db_map[db_id] = candidate
                else:
                    for ext in ("*.sqlite", "*.db"):
                        matches = list(db_dir.glob(ext))
                        if matches:
                            self._db_map[db_id] = matches[0]
                            break

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def list_databases(self) -> list[DatabaseInfo]:
        return [
            DatabaseInfo(id=db_id, display_name=db_id.replace("_", " ").title())
            for db_id in sorted(self._db_map)
        ]

    def resolve_path(self, db_id: str) -> Path:
        """Return the trusted Path for *db_id*.

        Validates against the scanned set BEFORE touching the filesystem so
        path-traversal attempts (e.g. '../../../etc/passwd') are rejected as
        DATABASE_NOT_FOUND rather than a filesystem error.
        """
        if db_id not in self._db_map:
            raise AppError(
                code=ErrorCode.DATABASE_NOT_FOUND,
                message=f"Database '{db_id}' is not registered.",
            )
        return self._db_map[db_id]

    def is_registered(self, db_id: str) -> bool:
        return db_id in self._db_map


# ---------------------------------------------------------------------------
# Singleton helpers
# ---------------------------------------------------------------------------

_registry: DatabaseRegistry | None = None


def get_registry(settings: Settings) -> DatabaseRegistry:
    global _registry
    if _registry is None:
        _registry = DatabaseRegistry(settings)
    return _registry
