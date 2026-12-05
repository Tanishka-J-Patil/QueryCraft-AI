"""
app/services/coordinator.py

Request coordinator for QueryCraft AI.
Orchestrates incoming questions:
1. Intent classification (database / general / unclear)
2. Database path:
   - Validates database_id in registry
   - Inspects schema (cached)
   - Runs chosen configuration (A0, A1, A2)
3. General path:
   - Answers conceptual questions without touching DB
   - Refuses live-data requests honestly
4. Unclear path:
   - Returns short clarification question without guessing.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from app.api.schemas import (
    DatabaseQueryResponse,
    ErrorDetail,
    GeneralResponse,
    QueryRequest,
)
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.providers.api_budget import ApiBudgetManager
from app.providers.groq_client import GroqClient
from app.services.db_registry import DatabaseRegistry
from app.services.general_qa import answer_general_question
from app.services.intent import classify_intent
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.pipeline_a2 import execute_pipeline_a2
from app.services.schema_inspector import SchemaInfo, get_inspector
from app.services.sql_generator import GenerationResult, generate_and_execute_a0
from app.storage.usage_ledger import UsageLedger

logger = logging.getLogger(__name__)


def coordinate_query(
    request: QueryRequest,
    *,
    settings: Settings,
    registry: DatabaseRegistry,
    groq_client: GroqClient,
    ledger: UsageLedger,
) -> DatabaseQueryResponse | GeneralResponse:
    """Orchestrate query handling according to detected intent."""
    req_id = str(uuid.uuid4())
    question = request.question.strip()

    # Pre-check database if provided
    db_schema: SchemaInfo | None = None
    known_tables: list[str] = []
    if request.database_id:
        db_path = registry.resolve_path(request.database_id)
        db_schema = get_inspector().inspect(request.database_id, db_path)
        known_tables = db_schema.table_names()

    # 1. Intent classification
    intent_res = classify_intent(
        question,
        has_selected_database=bool(request.database_id),
        known_table_names=known_tables,
        known_column_names=[
            column.name
            for table in (db_schema.tables if db_schema else [])
            for column in table.columns
        ],
    )

    # 2. General path
    if intent_res.intent == "general":
        gen_res = answer_general_question(
            question,
            intent_res,
            settings=settings,
            groq_client=groq_client,
            ledger=ledger,
            request_id=req_id,
        )
        return GeneralResponse(
            request_id=req_id,
            intent="general",
            model_used=gen_res.model_used,
            status="success" if not gen_res.error else "error",
            answer=gen_res.answer,
            latency_ms=gen_res.latency_ms,
            error=ErrorDetail(code="GENERAL_ERROR", message=gen_res.error) if gen_res.error else None,
        )

    # 3. Unclear / ambiguous path
    if intent_res.intent == "unclear":
        return GeneralResponse(
            request_id=req_id,
            intent="general",
            model_used="rule_based",
            status="unclear",
            answer=intent_res.clarification_question or "Could you please clarify your request?",
            latency_ms=0.0,
            error=ErrorDetail(code=ErrorCode.INTENT_UNCLEAR.value, message=intent_res.reason),
        )

    # 4. Database path
    if not request.database_id or not db_schema:
        return DatabaseQueryResponse(
            request_id=req_id,
            intent="database",
            configuration=request.configuration,
            model_used="none",
            routing_reason="database_id missing",
            escalated=False,
            status="error",
            sql=None,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=0.0,
            error=ErrorDetail(code=ErrorCode.DATABASE_NOT_FOUND.value, message="Please select a database to query."),
        )

    # Run chosen configuration
    cfg = request.configuration
    if cfg == "A0":
        res = generate_and_execute_a0(
            question, db_schema, settings=settings, groq_client=groq_client, ledger=ledger, request_id=req_id,
        )
    elif cfg == "A1":
        res = execute_pipeline_a1(
            question, db_schema, settings=settings, groq_client=groq_client, ledger=ledger, request_id=req_id,
        )
    elif cfg == "A2":
        res = execute_pipeline_a2(
            question, db_schema, settings=settings, groq_client=groq_client, ledger=ledger, request_id=req_id,
        )
    else:
        raise ValueError(f"Unsupported configuration {cfg}")

    from app.api.schemas import TrajectoryStep

    return DatabaseQueryResponse(
        request_id=req_id,
        intent="database",
        configuration=cfg,
        model_used=res.model_used,
        routing_reason=res.routing_reason or f"Pipeline {cfg}",
        escalated=res.escalated,
        status=res.status,
        sql=res.sql,
        columns=res.columns,
        rows=res.rows,
        row_count=res.row_count,
        truncated=res.truncated,
        latency_ms=res.latency_ms,
        tokens_used=res.tokens_used,
        trajectory=[TrajectoryStep(**s) for s in res.trajectory] if res.trajectory else [],
        plan=res.plan,
        repair_attempts=res.repair_attempts,
        error=ErrorDetail(code=res.error_code.value, message=res.error_message) if res.error_code else None,
    )
