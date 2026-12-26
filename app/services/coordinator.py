"""
app/services/coordinator.py

Request coordinator for QueryCraft AI.
Orchestrates incoming questions:
1. Intent classification (database / unsupported / unclear)
2. Database path:
   - Validates database_id in registry
   - Inspects schema (cached)
   - Runs chosen configuration (A0, A1, A2)
3. Unsupported path:
   - Rejects conceptual and unrelated questions without invoking an LLM
4. Unclear path:
   - Returns short clarification question without guessing.
"""
from __future__ import annotations

import logging
import uuid

from app.api.schemas import (
    DatabaseQueryResponse,
    ErrorDetail,
    QueryRequest,
)
from app.core.config import Settings
from app.core.errors import ErrorCode
from app.providers.groq_client import GroqClient
from app.services.db_registry import DatabaseRegistry
from app.services.intent import classify_intent
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.pipeline_a2 import execute_pipeline_a2
from app.services.schema_inspector import SchemaInfo, get_inspector
from app.services.sql_generator import generate_and_execute_a0
from app.storage.usage_ledger import UsageLedger

logger = logging.getLogger(__name__)

UNSUPPORTED_QUESTION_MESSAGE = (
    "QueryCraft is designed exclusively for database queries. "
    "Please enter a question that retrieves information from your selected database."
)


def coordinate_query(
    request: QueryRequest,
    *,
    settings: Settings,
    registry: DatabaseRegistry,
    groq_client: GroqClient,
    ledger: UsageLedger,
) -> DatabaseQueryResponse:
    """Orchestrate query handling according to detected intent."""
    req_id = str(uuid.uuid4())
    question = request.question.strip()

    if not request.database_id:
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
            error=ErrorDetail(
                code=ErrorCode.DATABASE_NOT_FOUND.value,
                message="Please select a database to query.",
            ),
        )

    # 1. Validate intent before inspecting the selected database.
    intent_res = classify_intent(
        question,
        has_selected_database=True,
    )

    if intent_res.intent == "unsupported":
        return DatabaseQueryResponse(
            request_id=req_id,
            intent="database",
            configuration=request.configuration,
            model_used="rule_based",
            routing_reason="unsupported_question",
            escalated=False,
            status="unsupported",
            sql=None,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=0.0,
            error=ErrorDetail(
                code=ErrorCode.UNSUPPORTED_QUESTION.value,
                message=UNSUPPORTED_QUESTION_MESSAGE,
            ),
        )

    if intent_res.intent == "unclear":
        return DatabaseQueryResponse(
            request_id=req_id,
            intent="database",
            configuration=request.configuration,
            model_used="rule_based",
            routing_reason="intent_unclear",
            escalated=False,
            status="error",
            sql=None,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=0.0,
            error=ErrorDetail(
                code=ErrorCode.INTENT_UNCLEAR.value,
                message=intent_res.clarification_question or intent_res.reason,
            ),
        )

    # 2. Inspect schema and re-classify with known table/column context.
    db_path = registry.resolve_path(request.database_id)
    db_schema: SchemaInfo = get_inspector().inspect(request.database_id, db_path)
    known_tables = db_schema.table_names()
    intent_res = classify_intent(
        question,
        has_selected_database=True,
        known_table_names=known_tables,
        known_column_names=[
            column.name
            for table in db_schema.tables
            for column in table.columns
        ],
    )

    if intent_res.intent == "unsupported":
        return DatabaseQueryResponse(
            request_id=req_id,
            intent="database",
            configuration=request.configuration,
            model_used="rule_based",
            routing_reason="unsupported_question",
            escalated=False,
            status="unsupported",
            sql=None,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=0.0,
            error=ErrorDetail(
                code=ErrorCode.UNSUPPORTED_QUESTION.value,
                message=UNSUPPORTED_QUESTION_MESSAGE,
            ),
        )

    if intent_res.intent == "unclear":
        return DatabaseQueryResponse(
            request_id=req_id,
            intent="database",
            configuration=request.configuration,
            model_used="rule_based",
            routing_reason="intent_unclear",
            escalated=False,
            status="error",
            sql=None,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=0.0,
            error=ErrorDetail(
                code=ErrorCode.INTENT_UNCLEAR.value,
                message=intent_res.clarification_question or intent_res.reason,
            ),
        )

    # 3. Database path
    if not db_schema:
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
            error=ErrorDetail(
                code=ErrorCode.DATABASE_NOT_FOUND.value,
                message="Please select a database to query.",
            ),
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
