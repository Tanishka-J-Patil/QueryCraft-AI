from __future__ import annotations

import pytest

from app.core.errors import AppError, ErrorCode
from app.core.config import Settings
from app.services.db_registry import DatabaseRegistry


def _make_registry(tmp_path) -> DatabaseRegistry:
    # Create a fake Spider dir: tmp_path/academic/academic.sqlite
    db_dir = tmp_path / "academic"
    db_dir.mkdir()
    (db_dir / "academic.sqlite").write_bytes(b"")
    settings = Settings(spider_dir=str(tmp_path))
    return DatabaseRegistry(settings)


def test_known_db_resolves(tmp_path) -> None:
    registry = _make_registry(tmp_path)
    path = registry.resolve_path("academic")
    assert str(path).endswith("academic.sqlite")


def test_unknown_db_raises(tmp_path) -> None:
    registry = _make_registry(tmp_path)
    with pytest.raises(AppError) as exc_info:
        registry.resolve_path("does_not_exist")
    assert exc_info.value.code == ErrorCode.DATABASE_NOT_FOUND


def test_path_traversal_blocked(tmp_path) -> None:
    registry = _make_registry(tmp_path)
    with pytest.raises(AppError) as exc_info:
        registry.resolve_path("../../../etc/passwd")
    assert exc_info.value.code == ErrorCode.DATABASE_NOT_FOUND


def test_list_returns_no_paths(tmp_path) -> None:
    registry = _make_registry(tmp_path)
    databases = registry.list_databases()
    for db_info in databases:
        assert "/" not in db_info.id
        assert "\\" not in db_info.id
        assert "/" not in db_info.display_name
        assert "\\" not in db_info.display_name
