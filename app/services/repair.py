"""
app/services/repair.py

Handles bounded repair of failed SQL queries for the A1 pipeline.
- Maximum 2 attempts in total
- Only triggered for correctable syntax, schema, or execution errors
- Never weakens safety checks
- Enforces application budget
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.query_planner import missing_literals_in_sql
from app.services.schema_inspector import SchemaInfo
from app.services.sql_executor import ExecutionResult, execute_read_only
from app.services.sql_validator import ValidationResult, validate_sql
from app.storage.usage_ledger import UsageLedger, UsageRecord

logger = logging.getLogger(__name__)

_REPAIR_SYSTEM_PROMPT = """You are an expert SQL debugger.
You are given a failed SQLite SQL query, the database schema, and the exact error encountered.
Fix the query so that it successfully executes on SQLite.

Rules:
1. Output ONLY the corrected SQLite SQL query. No explanations, no markdown fences.
2. Maintain read-only safety (SELECT or WITH ... SELECT only).
3. Only use real tables and columns present in the schema.
4. Fix the specific error identified.
5. Preserve every condition, join, grouping and set operation required by the user question. Never remove a filter just to make the query run.
"""


@dataclass
class RepairResult:
    repaired: bool
    sql: str | None
    execution_result: ExecutionResult | None
    attempts_used: int
    final_error: str | None = None
    error_code: ErrorCode | None = None
    tokens_used: int = 0
    steps: list[dict] = field(default_factory=list)


def attempt_bounded_repair(
    original_sql: str,
    error_message: str,
    schema: SchemaInfo,
    *,
    settings: Settings,
    groq_client: GroqClient,
    ledger: UsageLedger,
    model: str | None = None,
    max_attempts: int = 2,
    request_id: str = "",
    question: str = "",
    initial_error_code: ErrorCode | None = None,
) -> RepairResult:
    """
    Attempt bounded repair of a failed SQL query (up to max_attempts <= 2).
    """
    model_id = model or settings.small_model
    attempts_capped = min(max_attempts, settings.max_repair_attempts)
    current_sql = original_sql
    last_error = error_message
    last_error_code = initial_error_code or ErrorCode.INVALID_SQL
    total_tokens = 0
    repair_steps: list[dict] = []

    for attempt in range(1, attempts_capped + 1):
        repair_started = time.monotonic()
        logger.info("Attempting SQL repair %d/%d for req %s", attempt, attempts_capped, request_id)

        prompt = (
            (f"User Question:\n{question}\n\n" if question else "")
            + f"Schema:\n{schema.to_prompt_text(max_tables=20)}\n\n"
            f"Original Failed SQL:\n{current_sql}\n\n"
            f"Error Message:\n{last_error}\n\n"
            "Corrected SQL Query:"
        )

        try:
            completion: CompletionResult = groq_client.complete(
                model=model_id,
                messages=[
                    {"role": "system", "content": _REPAIR_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=1024,
                temperature=0.0,
            )
            total_tokens += completion.total_tokens or 0
        except AppError as exc:
            repair_steps.append({
                "step": f"repair_{attempt}",
                "title": f"SQL Self-Repair (Attempt {attempt})",
                "status": "error",
                "detail": f"Repair call failed: {exc.message}",
                "duration_ms": round((time.monotonic() - repair_started) * 1000, 2),
                "input": {"failed_sql": current_sql, "error": last_error},
                "output": None,
            })
            return RepairResult(
                repaired=False,
                sql=current_sql,
                execution_result=None,
                attempts_used=attempt,
                final_error=f"Repair API failed: {exc.message}",
                error_code=exc.code,
                tokens_used=total_tokens,
                steps=repair_steps,
            )

        candidate_sql = completion.content.strip()

        # Validate safety
        val_res: ValidationResult = validate_sql(
            candidate_sql,
            known_tables=set(schema.table_names()),
            known_columns=schema.column_map(),
            max_rows=settings.max_result_rows,
        )

        if val_res.is_valid:
            missing_values = missing_literals_in_sql(question, val_res.sql)
            if missing_values:
                last_error = (
                    "Repaired SQL omitted value(s) stated in the question: "
                    + ", ".join(missing_values)
                )
                last_error_code = ErrorCode.INVALID_SQL
                repair_steps.append({
                    "step": f"repair_{attempt}",
                    "title": f"SQL Self-Repair (Attempt {attempt})",
                    "status": "error",
                    "detail": last_error,
                    "duration_ms": round((time.monotonic() - repair_started) * 1000, 2),
                    "input": {"failed_sql": current_sql, "error": last_error},
                    "output": {"candidate_sql": candidate_sql},
                })
                current_sql = candidate_sql
                continue

        if not val_res.is_valid:
            last_error = val_res.error_message or "Validation failed"
            last_error_code = val_res.error_code or ErrorCode.INVALID_SQL
            repair_steps.append({
                "step": f"repair_{attempt}",
                "title": f"SQL Self-Repair (Attempt {attempt})",
                "status": "error",
                "detail": f"Repaired SQL invalid: {last_error}",
                "duration_ms": round((time.monotonic() - repair_started) * 1000, 2),
                "input": {"failed_sql": current_sql, "error": last_error},
                "output": {"candidate_sql": candidate_sql},
            })
            current_sql = candidate_sql
            continue

        # Try execution
        try:
            from pathlib import Path
            exec_res = execute_read_only(
                val_res.sql,
                Path(schema.db_path),
                timeout_seconds=settings.sql_timeout_seconds,
                max_rows=settings.max_result_rows,
            )
            repair_steps.append({
                "step": f"repair_{attempt}",
                "title": f"SQL Self-Repair (Attempt {attempt})",
                "status": "success",
                "detail": f"Repair successful: executed and returned {exec_res.row_count} rows",
                "duration_ms": round((time.monotonic() - repair_started) * 1000, 2),
                "input": {"failed_sql": current_sql, "error": last_error},
                "output": {"candidate_sql": val_res.sql, "rows": exec_res.row_count},
            })
            return RepairResult(
                repaired=True,
                sql=val_res.sql,
                execution_result=exec_res,
                attempts_used=attempt,
                tokens_used=total_tokens,
                steps=repair_steps,
            )
        except AppError as exc:
            last_error = exc.message
            last_error_code = exc.code
            repair_steps.append({
                "step": f"repair_{attempt}",
                "title": f"SQL Self-Repair (Attempt {attempt})",
                "status": "error",
                "detail": f"Repaired SQL execution error: {last_error}",
                "duration_ms": round((time.monotonic() - repair_started) * 1000, 2),
                "input": {"failed_sql": current_sql, "error": last_error},
                "output": {"candidate_sql": val_res.sql},
            })
            current_sql = val_res.sql

    return RepairResult(
        repaired=False,
        sql=current_sql,
        execution_result=None,
        attempts_used=attempts_capped,
        final_error=last_error,
        error_code=last_error_code,
        tokens_used=total_tokens,
        steps=repair_steps,
    )