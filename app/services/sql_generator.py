"""
app/services/sql_generator.py

Generates SQL from natural language questions using Groq LLM.
Supports:
- A0 Direct baseline: Question + bounded schema text -> LLM -> validate -> execute.
- Prompt-grounded rejection for schema-unsupported questions.
- Result formatting and ledger recording.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
import uuid

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.query_planner import missing_literals_in_sql
from app.services.schema_inspector import SchemaInfo
from app.services.sql_executor import ExecutionResult, execute_read_only
from app.services.sql_validator import ValidationResult, validate_sql
from app.storage.usage_ledger import UsageLedger, UsageRecord

logger = logging.getLogger(__name__)

_A0_SYSTEM_PROMPT = """You are an expert SQLite SQL generator.
Given a database schema and a natural language question, generate a single, valid, read-only SQLite SQL query that accurately answers the question.

Rules:
1. Output ONLY the SQLite SQL query. Do not include explanations, comments, or multiple statements.
2. If the question CANNOT be answered by the database schema (e.g., requested entities or columns do not exist), output ONLY:
   UNSUPPORTED: <reason why schema cannot answer>
3. Use real table and column names exactly as defined in the schema.
4. Only generate read-only SELECT (or WITH ... SELECT) queries. Never use INSERT, UPDATE, DELETE, DROP, ALTER, PRAGMA, or ATTACH.
5. Do not invent or assume columns that do not exist.
Select exactly the columns the question asks for, in the order asked. Do not add extra columns (such as counts) unless the question asks for them.
For a question like 'which X has the most/least ...', return only X (never the count) and use ORDER BY the count DESC (or ASC) LIMIT 1.
"""


@dataclass
class GenerationResult:
    request_id: str
    status: str                 # "success" | "unsupported" | "error"
    model_used: str
    sql: str | None
    columns: list[str]
    rows: list[list]
    row_count: int
    truncated: bool
    latency_ms: float
    error_code: ErrorCode | None = None
    error_message: str | None = None
    tokens_used: int = 0
    trajectory: list[dict] = field(default_factory=list)
    plan: dict | None = None
    repair_attempts: int = 0
    routing_reason: str | None = None
    escalated: bool = False


def generate_and_execute_a0(
    question: str,
    schema: SchemaInfo,
    *,
    settings: Settings,
    groq_client: GroqClient,
    ledger: UsageLedger,
    model: str | None = None,
    request_id: str | None = None,
) -> GenerationResult:
    """
    A0 Pipeline: Question + bounded schema text -> Model -> Validate -> Execute.
    """
    req_id = request_id or str(uuid.uuid4())
    t0 = time.monotonic()
    model_id = model or settings.small_model
    trajectory: list[dict] = []

    schema_text = schema.to_prompt_text(max_tables=30)
    user_prompt = f"Schema:\n{schema_text}\n\nQuestion: {question}\n\nSQL Query:"

    messages = [
        {"role": "system", "content": _A0_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    try:
        completion: CompletionResult = groq_client.complete(
            model=model_id,
            messages=messages,
            max_tokens=1024,
            temperature=0.0,
        )
    except AppError as exc:
        latency = (time.monotonic() - t0) * 1000
        trajectory.append({
            "step": "generation",
            "title": "Direct SQL Generation",
            "status": "error",
            "detail": exc.message,
            "duration_ms": round(latency, 2),
            "input": {"question": question, "schema_tables": schema.table_names()[:10]},
            "output": None,
        })
        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="database",
                configuration="A0",
                model=model_id,
                routing_reason="A0_direct",
                escalated=False,
                attempt=1,
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                latency_ms=round(latency, 2),
                status="error",
                error_type=exc.code.value,
            )
        )
        return GenerationResult(
            request_id=req_id,
            status="error",
            model_used=model_id,
            sql=None,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=round(latency, 2),
            error_code=exc.code,
            error_message=exc.message,
            trajectory=trajectory,
            routing_reason="A0_direct",
        )

    raw_output = completion.content.strip()

    trajectory.append({
        "step": "generation",
        "title": "Direct SQL Generation",
        "status": "success",
        "detail": f"Generated SQL with {model_id}",
        "duration_ms": completion.latency_ms,
        "input": {"question": question, "schema_tables": schema.table_names()[:10]},
        "output": {"raw_sql": raw_output},
    })

    # Check if the model flagged the question as unsupported by schema
    schema_check_started = time.monotonic()
    if raw_output.startswith("UNSUPPORTED:") or raw_output == "UNSUPPORTED":
        latency = (time.monotonic() - t0) * 1000
        reason = raw_output.replace("UNSUPPORTED:", "").strip() or "The selected database does not contain the required information."
        trajectory.append({
            "step": "schema_check",
            "title": "Schema Answerability Check",
            "status": "error",
            "detail": reason,
            "duration_ms": round((time.monotonic() - schema_check_started) * 1000, 2),
            "input": {"raw_output": raw_output},
            "output": {"reason": reason},
        })
        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="database",
                configuration="A0",
                model=model_id,
                routing_reason="A0_direct",
                escalated=False,
                attempt=1,
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                total_tokens=completion.total_tokens,
                latency_ms=completion.latency_ms,
                status="unsupported",
                error_type="SCHEMA_CANNOT_ANSWER",
            )
        )
        return GenerationResult(
            request_id=req_id,
            status="unsupported",
            model_used=model_id,
            sql=None,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=round(latency, 2),
            error_code=ErrorCode.SCHEMA_CANNOT_ANSWER,
            error_message=reason,
            tokens_used=completion.total_tokens or 0,
            trajectory=trajectory,
            routing_reason="A0_direct",
        )

    # Validate generated SQL
    known_tables = set(schema.table_names())
    validation_started = time.monotonic()
    val_res: ValidationResult = validate_sql(
        raw_output,
        known_tables=known_tables,
        known_columns=schema.column_map(),
        max_rows=settings.max_result_rows,
    )
    if val_res.is_valid:
        missing_values = missing_literals_in_sql(question, val_res.sql)
        if missing_values:
            val_res = ValidationResult(
                sql=val_res.sql,
                is_valid=False,
                error_code=ErrorCode.INVALID_SQL,
                error_message=(
                    "Generated SQL omitted value(s) stated in the question: "
                    + ", ".join(missing_values)
                ),
            )

    trajectory.append({
        "step": "validation",
        "title": "SQL AST Validation",
        "status": "success" if val_res.is_valid else "error",
        "detail": "Read-only SELECT query passed AST validation" if val_res.is_valid else val_res.error_message,
        "duration_ms": round((time.monotonic() - validation_started) * 1000, 2),
        "input": {"sql": raw_output},
        "output": {"is_valid": val_res.is_valid, "sanitized_sql": val_res.sql},
    })

    if not val_res.is_valid:
        latency = (time.monotonic() - t0) * 1000
        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="database",
                configuration="A0",
                model=model_id,
                routing_reason="A0_direct",
                escalated=False,
                attempt=1,
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                total_tokens=completion.total_tokens,
                latency_ms=completion.latency_ms,
                status="error",
                error_type=val_res.error_code.value if val_res.error_code else "INVALID_SQL",
            )
        )
        return GenerationResult(
            request_id=req_id,
            status="error",
            model_used=model_id,
            sql=raw_output,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=round(latency, 2),
            error_code=val_res.error_code or ErrorCode.INVALID_SQL,
            error_message=val_res.error_message or "Generated SQL failed safety validation.",
            tokens_used=completion.total_tokens or 0,
            trajectory=trajectory,
            routing_reason="A0_direct",
        )

    # Execute validated SQL read-only against SQLite
    execution_started = time.monotonic()
    try:
        from pathlib import Path
        exec_res: ExecutionResult = execute_read_only(
            val_res.sql,
            Path(schema.db_path),
            timeout_seconds=settings.sql_timeout_seconds,
            max_rows=settings.max_result_rows,
        )
        trajectory.append({
            "step": "execution",
            "title": "SQLite Read-Only Execution",
            "status": "success",
            "detail": f"Returned {exec_res.row_count} rows in {exec_res.latency_ms}ms",
            "duration_ms": exec_res.latency_ms,
            "input": {"sql": val_res.sql},
            "output": {"row_count": exec_res.row_count, "columns": exec_res.columns},
        })
    except AppError as exc:
        latency = (time.monotonic() - t0) * 1000
        trajectory.append({
            "step": "execution",
            "title": "SQLite Read-Only Execution",
            "status": "error",
            "detail": exc.message,
            "duration_ms": round((time.monotonic() - execution_started) * 1000, 2),
            "input": {"sql": val_res.sql},
            "output": {"error": exc.message},
        })
        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="database",
                configuration="A0",
                model=model_id,
                routing_reason="A0_direct",
                escalated=False,
                attempt=1,
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                total_tokens=completion.total_tokens,
                latency_ms=completion.latency_ms,
                status="error",
                error_type=exc.code.value,
            )
        )
        return GenerationResult(
            request_id=req_id,
            status="error",
            model_used=model_id,
            sql=val_res.sql,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            latency_ms=round(latency, 2),
            error_code=exc.code,
            error_message=exc.message,
            tokens_used=completion.total_tokens or 0,
            trajectory=trajectory,
            routing_reason="A0_direct",
        )

    latency = (time.monotonic() - t0) * 1000
    ledger.record(
        UsageRecord(
            request_id=req_id,
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
            path="database",
            configuration="A0",
            model=model_id,
            routing_reason="A0_direct",
            escalated=False,
            attempt=1,
            prompt_tokens=completion.prompt_tokens,
            completion_tokens=completion.completion_tokens,
            total_tokens=completion.total_tokens,
            latency_ms=completion.latency_ms,
            status="success",
            generated_sql=val_res.sql,
            execution_status="success",
        )
    )

    return GenerationResult(
        request_id=req_id,
        status="success",
        model_used=model_id,
        sql=val_res.sql,
        columns=exec_res.columns,
        rows=exec_res.rows,
        row_count=exec_res.row_count,
        truncated=exec_res.truncated,
        latency_ms=round(latency, 2),
        tokens_used=completion.total_tokens or 0,
        trajectory=trajectory,
        routing_reason="A0_direct",
    )
