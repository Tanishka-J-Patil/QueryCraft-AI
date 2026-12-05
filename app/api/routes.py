"""
app/api/routes.py

FastAPI route handlers for QueryCraft AI.
Endpoints:
- POST /api/query: Natural-language query interface (handles DB and general questions)
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from fastapi import APIRouter
from fastapi.responses import JSONResponse
import sqlglot

from app.api.schemas import (
    DatabaseQueryResponse,
    GeneralResponse,
    QueryRequest,
    SecurityValidateRequest,
    SecurityValidateResponse,
)
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.providers.api_budget import ApiBudgetManager
from app.providers.groq_client import GroqClient
from app.services.coordinator import coordinate_query
from app.services.db_registry import get_registry
from app.services.schema_inspector import get_inspector
from app.services.sql_validator import validate_sql
from app.storage.usage_ledger import get_usage_ledger

logger = logging.getLogger(__name__)

router = APIRouter()
_FINAL_BENCHMARK_DIR = Path(__file__).resolve().parents[2] / "benchmark" / "final"


def _read_final_benchmark_file(filename: str) -> JSONResponse | dict:
    file_path = _FINAL_BENCHMARK_DIR / filename
    try:
        with file_path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        logger.error("Final benchmark data file is missing: %s", filename)
        return JSONResponse(
            status_code=503,
            content={"error": f"Final benchmark data is unavailable: {filename} is missing."},
        )
    except (OSError, json.JSONDecodeError):
        logger.exception("Failed to read final benchmark data file: %s", filename)
        return JSONResponse(
            status_code=503,
            content={"error": f"Final benchmark data could not be read: {filename}."},
        )


@router.post("/api/query")
async def query(body: QueryRequest) -> JSONResponse:
    """Natural language query endpoint."""
    if not body.question.strip():
        raise AppError(
            code=ErrorCode.INTENT_UNCLEAR,
            message="Question must not be empty or whitespace.",
        )

    settings = get_settings()
    registry = get_registry(settings)
    budget = ApiBudgetManager(settings)
    client = GroqClient(settings, budget)
    ledger = get_usage_ledger(settings)

    # Validate database_id if provided
    if body.database_id is not None and not registry.is_registered(body.database_id):
        raise AppError(
            code=ErrorCode.DATABASE_NOT_FOUND,
            message=f"Database '{body.database_id}' is not registered.",
        )

    result = coordinate_query(
        body,
        settings=settings,
        registry=registry,
        groq_client=client,
        ledger=ledger,
    )

    return JSONResponse(status_code=200, content=result.model_dump())


@router.get("/api/benchmark/summary")
async def benchmark_summary() -> JSONResponse:
    """Return metrics from the final benchmark export."""
    data = _read_final_benchmark_file("summary.json")
    if isinstance(data, JSONResponse):
        return data
    return JSONResponse(status_code=200, content=data)


@router.get("/api/benchmark/replay")
async def benchmark_replay() -> JSONResponse:
    """Return question runs from the final benchmark export."""
    data = _read_final_benchmark_file("data.json")
    if isinstance(data, JSONResponse):
        return data
    return JSONResponse(status_code=200, content=data)


@router.post("/api/security/validate", response_model=SecurityValidateResponse)
async def security_validate(body: SecurityValidateRequest) -> SecurityValidateResponse:
    """Validate a SQL string against the security sandbox AST rules without executing it."""
    known_tables: set[str] | None = None
    known_columns: dict[str, set[str]] | None = None
    if body.database_id:
        settings = get_settings()
        registry = get_registry(settings)
        if registry.is_registered(body.database_id):
            db_path = registry.resolve_path(body.database_id)
            schema = get_inspector().inspect(body.database_id, db_path)
            known_tables = set(schema.table_names())
            known_columns = schema.column_map()

    val_res = validate_sql(
        body.sql,
        known_tables=known_tables,
        known_columns=known_columns if body.database_id else None,
    )

    # Detect statement type safely via AST
    statement_type = "UNKNOWN"
    try:
        parsed = sqlglot.parse_one(body.sql, read="sqlite")
        statement_type = type(parsed).__name__.upper()
    except Exception:
        # Fallback keyword detect
        first_word = body.sql.strip().split()[0].upper() if body.sql.strip() else "EMPTY"
        statement_type = first_word

    return SecurityValidateResponse(
        allowed=val_res.is_valid,
        statement_type=statement_type,
        error_code=val_res.error_code.value if val_res.error_code else None,
        message=val_res.error_message if not val_res.is_valid else "Allowed: Read-only SELECT/CTE statement conforming to safety policies.",
    )
