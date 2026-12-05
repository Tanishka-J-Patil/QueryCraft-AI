from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from app.api.schemas import DatabaseInfo, HealthResponse
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.logging_config import setup_logging
from app.services.db_registry import get_registry

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Lifespan (replaces deprecated @app.on_event)
# ---------------------------------------------------------------------------

_registry_loaded: bool = False


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[type-arg]
    global _registry_loaded
    setup_logging()
    settings = get_settings()
    # Registry is initialized lazily on first request; mark loaded after scan.
    registry = get_registry(settings)
    _registry_loaded = bool(registry)
    logger.info("QueryCraft AI started. Databases registered: %d", len(registry.list_databases()))
    yield
    # Shutdown (nothing to clean up in phase 1)


app = FastAPI(title="QueryCraft AI", version="0.1.0", lifespan=lifespan)

# ---------------------------------------------------------------------------
# Global exception handler
# ---------------------------------------------------------------------------

_STATUS_MAP: dict[ErrorCode, int] = {
    ErrorCode.DATABASE_NOT_FOUND: 404,
    ErrorCode.INVALID_SQL: 400,
    ErrorCode.UNSAFE_SQL: 400,
}


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    status_code = _STATUS_MAP.get(exc.code, 500)
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": exc.code.value, "message": exc.message}},
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

from app.api import routes as _routes  # noqa: E402

app.include_router(_routes.router)

_replay_dir = Path("benchmark/replay")
if _replay_dir.exists():
    app.mount("/replay", StaticFiles(directory=str(_replay_dir), html=True), name="replay")


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    registry = get_registry(settings)
    return HealthResponse(
        status="ok",
        provider=settings.llm_provider,
        models_configured=bool(settings.small_model and settings.strong_model),
        database_registry_loaded=_registry_loaded,
    )


# ---------------------------------------------------------------------------
# GET /api/databases
# ---------------------------------------------------------------------------


@app.get("/api/databases", response_model=list[DatabaseInfo])
async def list_databases() -> list[DatabaseInfo]:
    settings = get_settings()
    registry = get_registry(settings)
    return registry.list_databases()


# ---------------------------------------------------------------------------
# SPA frontend or fallback redirect (mounted last so API routes match first)
# ---------------------------------------------------------------------------

_frontend_dist = Path("frontend/dist")
if _frontend_dist.exists() and (_frontend_dist / "index.html").exists():
    app.mount("/", StaticFiles(directory=str(_frontend_dist), html=True), name="spa")
else:
    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse(url="/replay/")
