"""
app/services/pipeline_a1.py

A1 Schema-aware fixed pipeline:
1. Inspect schema / cache
2. Select relevant tables/columns (lexical matching)
3. Relationship discovery & join paths (BFS graph)
4. Structured query plan (compact Pydantic model)
5. Plan validation
6. SQL generation from validated plan + schema subset
7. SQLGlot validation
8. Safe read-only SQLite execution
9. Bounded repair (max 2 attempts) on recoverable execution failure
10. Package result & record to usage ledger.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import uuid

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.query_planner import (
    QueryPlan,
    blocking_issues,
    build_query_plan,
    missing_literals_in_sql,
)
from app.services.repair import attempt_bounded_repair
from app.services.schema_inspector import SchemaInfo
from app.services.schema_selector import SelectedSchema, select_relevant_schema
from app.services.sql_executor import ExecutionResult, execute_read_only
from app.services.sql_generator import GenerationResult
from app.services.sql_validator import ValidationResult, validate_sql
from app.storage.usage_ledger import UsageLedger, UsageRecord

logger = logging.getLogger(__name__)

_A1_SQL_GEN_PROMPT = """You are an expert SQLite SQL generator.
Your objective is to generate an exact SQLite query answering the user question while adhering to the structural query plan.

User Question:
{question}

Schema (use only these tables and columns):
{schema_block}

Target Plan (a hint only; the question is authoritative):
- Intent: {intent}
- Required Tables: {tables}
- Projected Columns: {columns}
- Join Conditions: {joins}
- Filter Conditions: {filters}
- Group By: {group_by}
- Having: {having}
- Aggregations: {aggregations}
- Order By: {order_by}
- Limit: {limit}
- Requirements: {requirements}
- Exclusions: {exclusions}
- Set Operation: {set_operation}
{guidance_note}

Rules:
1. Generate a single, valid, read-only SQLite SELECT query answering the user question.
2. Crucial: Ensure ALL filtering criteria, date constraints, numeric comparisons, and conditions in the user question are represented in the SQL query (e.g. in WHERE or HAVING clauses). Do NOT omit conditions specified in the question.
3. Use only the tables and columns listed in the Schema, and the listed join relationships.
3b. If the plan conflicts with the question, follow the question. Preserve every condition, negation (NOT IN / EXCEPT), set operation (INTERSECT / UNION), grouping and ordering the question asks for.
4. Output ONLY the raw SQL code. No markdown fences, no explanations.
Select exactly the columns the question asks for, in the order asked. Do not add extra columns (such as counts) unless the question asks for them.
For a question like 'which X has the most/least ...', return only X (never the count) and use ORDER BY the count DESC (or ASC) LIMIT 1.
"""


def _schema_block(selected: SelectedSchema) -> str:
    lines = []
    for tbl in selected.relevant_tables:
        cols = selected.relevant_columns.get(tbl, [])
        lines.append(f"  {tbl}({', '.join(cols)})")
    if selected.join_edges:
        lines.append("  Joins:")
        lines.extend(f"    {e.sql_clause()}" for e in selected.join_edges)
    return "\n".join(lines)


def execute_pipeline_a1(
    question: str,
    schema: SchemaInfo,
    *,
    settings: Settings,
    groq_client: GroqClient,
    ledger: UsageLedger,
    model: str | None = None,
    request_id: str | None = None,
    record_usage: bool = True,
) -> GenerationResult:
    """Execute the full A1 schema-aware pipeline.
    Defaults to settings.a1_model (env A1_MODEL).
    """
    req_id = request_id or str(uuid.uuid4())
    t0 = time.monotonic()
    model_id = model or settings.a1_model
    total_tokens = 0
    trajectory: list[dict] = []

    # 1. Select relevant tables & discover join paths
    schema_selection_started = time.monotonic()
    selected_schema: SelectedSchema = select_relevant_schema(question, schema)
    trajectory.append({
        "step": "schema_selection",
        "title": "Schema Pruning & Join Graph Discovery",
        "status": "success",
        "detail": f"Selected {len(selected_schema.relevant_tables)} tables ({', '.join(selected_schema.relevant_tables)}) with {len(selected_schema.join_edges)} join paths",
        "duration_ms": round((time.monotonic() - schema_selection_started) * 1000, 2),
        "input": {"question": question, "database_tables": schema.table_names()[:10]},
        "output": {"selected_tables": selected_schema.relevant_tables, "join_paths": [e.sql_clause() for e in selected_schema.join_edges]},
    })

    # 2. Build and validate structured query plan
    planning_started = time.monotonic()
    try:
        plan: QueryPlan = build_query_plan(
            question,
            selected_schema,
            schema,
            settings=settings,
            groq_client=groq_client,
            model=model_id,
        )
        if plan.tokens_used:
            total_tokens += plan.tokens_used

        issues = blocking_issues(question, plan)
        if issues:
            trajectory.append({
                "step": "plan_rejected",
                "title": "Plan Rejected - Replanning Once",
                "status": "warning",
                "detail": "; ".join(issues),
                "duration_ms": (
                    plan.duration_ms
                    if plan.duration_ms is not None
                    else round((time.monotonic() - planning_started) * 1000, 2)
                ),
                "input": {"question": question},
                "output": plan.model_dump(),
            })
            plan = build_query_plan(
                question, selected_schema, schema,
                settings=settings, groq_client=groq_client, model=model_id,
                feedback="; ".join(issues),
            )
            plan.replan_count = 1
            if plan.tokens_used:
                total_tokens += plan.tokens_used
            issues = blocking_issues(question, plan)

        plan_status = "warning" if (plan.is_fallback or plan.validation_warnings) else "success"
        plan_detail = f"Generated plan targeting tables [{', '.join(plan.tables)}]"
        if plan.is_fallback:
            plan_detail = f"Fallback plan generated: {plan.fallback_reason}"
        elif plan.validation_warnings:
            plan_detail = f"Plan generated with validation notes: {'; '.join(plan.validation_warnings)}"

        trajectory.append({
            "step": "query_plan",
            "title": "Structured Query Plan Construction",
            "status": plan_status,
            "detail": plan_detail,
            "duration_ms": (
                plan.duration_ms
                if plan.duration_ms is not None
                else round((time.monotonic() - planning_started) * 1000, 2)
            ),
            "input": {"question": question, "relevant_tables": selected_schema.relevant_tables},
            "output": plan.model_dump(),
        })
        if issues:
            latency = (time.monotonic() - t0) * 1000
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
                error_code=ErrorCode.PLANNER_FAILED,
                error_message="Could not build a complete query plan: " + "; ".join(issues),
                tokens_used=total_tokens,
                trajectory=trajectory,
                plan=plan.model_dump(),
                routing_reason="A1_fixed_pipeline",
            )
    except AppError as exc:
        latency = (time.monotonic() - t0) * 1000
        trajectory.append({
            "step": "query_plan",
            "title": "Structured Query Plan Construction",
            "status": "error",
            "detail": exc.message,
            "duration_ms": round((time.monotonic() - planning_started) * 1000, 2),
            "input": {"question": question},
            "output": None,
        })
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
            tokens_used=total_tokens,
            trajectory=trajectory,
            plan=None,
            routing_reason="A1_fixed_pipeline",
        )

    # 3. Generate SQL from validated plan
    guidance_lines = []
    if plan.is_fallback:
        guidance_lines.append(f"Notice: Query plan was generated via fallback ({plan.fallback_reason}). You must derive all necessary WHERE conditions, joins, and aggregations directly from the user question.")
    elif plan.validation_warnings:
        guidance_lines.append(f"Planner Warnings: {'; '.join(plan.validation_warnings)}. Verify and supply any missing conditions directly from the user question.")
    guidance_note = "\n".join(guidance_lines)

    user_prompt = _A1_SQL_GEN_PROMPT.format(
        question=question,
        intent=plan.intent,
        tables=", ".join(plan.tables),
        columns=", ".join(plan.columns),
        joins=" AND ".join(plan.joins) if plan.joins else "None",
        filters=" AND ".join(plan.filters) if plan.filters else "None",
        group_by=", ".join(plan.group_by) if plan.group_by else "None",
        having=" AND ".join(plan.having) if plan.having else "None",
        aggregations=", ".join(plan.aggregations) if plan.aggregations else "None",
        order_by=", ".join(plan.order_by) if plan.order_by else "None",
        limit=plan.limit or "None",
        requirements="; ".join(plan.requirements) if plan.requirements else "None",
        exclusions="; ".join(plan.exclusions) if plan.exclusions else "None",
        set_operation=plan.set_operation or "None",
        guidance_note=guidance_note,
        schema_block=_schema_block(selected_schema),
    )

    generation_started = time.monotonic()
    try:
        completion: CompletionResult = groq_client.complete(
            model=model_id,
            messages=[
                {"role": "system", "content": "Generate read-only SQLite SQL based on the provided query plan."},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=1024,
            temperature=0.0,
        )
        total_tokens += completion.total_tokens or 0
        raw_sql = completion.content.strip()
        trajectory.append({
            "step": "sql_generation",
            "title": "SQL Generation from Structured Plan",
            "status": "success",
            "detail": f"Generated SQL with {model_id}",
            "duration_ms": completion.latency_ms,
            "input": {"plan_intent": plan.intent, "tables": plan.tables},
            "output": {"generated_sql": raw_sql},
        })
    except AppError as exc:
        latency = (time.monotonic() - t0) * 1000
        trajectory.append({
            "step": "sql_generation",
            "title": "SQL Generation from Structured Plan",
            "status": "error",
            "detail": exc.message,
            "duration_ms": round((time.monotonic() - generation_started) * 1000, 2),
            "input": {"plan_intent": plan.intent, "tables": plan.tables},
            "output": None,
        })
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
            tokens_used=total_tokens,
            trajectory=trajectory,
            plan=plan.model_dump(),
            routing_reason="A1_fixed_pipeline",
        )

    # 4. SQL Validation
    validation_started = time.monotonic()
    val_res: ValidationResult = validate_sql(
        raw_sql,
        known_tables=set(schema.table_names()),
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
        "step": "sql_validation",
        "title": "SQL AST & Dialect Validation",
        "status": "success" if val_res.is_valid else "error",
        "detail": "Read-only SELECT query passed AST validation" if val_res.is_valid else val_res.error_message,
        "duration_ms": round((time.monotonic() - validation_started) * 1000, 2),
        "input": {"sql": raw_sql},
        "output": {"is_valid": val_res.is_valid, "sanitized_sql": val_res.sql},
    })

    # 5. Execution or Bounded Repair
    final_sql = val_res.sql if val_res.is_valid else raw_sql
    exec_res: ExecutionResult | None = None
    repair_attempts = 0
    failure_code: ErrorCode | None = None
    failure_message: str | None = None

    if val_res.is_valid:
        execution_started = time.monotonic()
        try:
            exec_res = execute_read_only(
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
            failure_code = exc.code
            failure_message = exc.message
            logger.info("A1 execution failed: %s. Triggering bounded repair.", exc.message)
            trajectory.append({
                "step": "execution_failed",
                "title": "Initial SQLite Execution Failed",
                "status": "error",
                "detail": f"Execution error: {exc.message}. Triggering bounded repair.",
                "duration_ms": round((time.monotonic() - execution_started) * 1000, 2),
                "input": {"sql": val_res.sql},
                "output": {"error": exc.message},
            })
            repair_res = attempt_bounded_repair(
                val_res.sql,
                exc.message,
                schema,
                settings=settings,
                groq_client=groq_client,
                ledger=ledger,
                model=model_id,
                max_attempts=settings.max_repair_attempts,
                request_id=req_id,
                question=question,
                initial_error_code=exc.code,
            )
            repair_attempts = repair_res.attempts_used
            total_tokens += repair_res.tokens_used
            trajectory.extend(repair_res.steps)
            if repair_res.repaired and repair_res.execution_result:
                final_sql = repair_res.sql
                exec_res = repair_res.execution_result
            else:
                failure_code = repair_res.error_code or failure_code
                failure_message = repair_res.final_error or failure_message
    else:
        failure_code = val_res.error_code or ErrorCode.INVALID_SQL
        failure_message = val_res.error_message or "Generated SQL failed validation."
        # Invalid SQL -> attempt repair
        logger.info("A1 validation failed: %s. Triggering bounded repair.", val_res.error_message)
        validation_failed_started = time.monotonic()
        trajectory.append({
            "step": "validation_failed",
            "title": "Initial SQL Validation Failed",
            "status": "error",
            "detail": f"Validation error: {val_res.error_message}. Triggering bounded repair.",
            "duration_ms": round((time.monotonic() - validation_failed_started) * 1000, 2),
            "input": {"sql": raw_sql},
            "output": {"error": val_res.error_message},
        })
        repair_res = attempt_bounded_repair(
            raw_sql,
            val_res.error_message or "Invalid SQL syntax",
            schema,
            settings=settings,
            groq_client=groq_client,
            ledger=ledger,
            model=model_id,
            max_attempts=settings.max_repair_attempts,
            request_id=req_id,
            question=question,
            initial_error_code=failure_code,
        )
        repair_attempts = repair_res.attempts_used
        total_tokens += repair_res.tokens_used
        trajectory.extend(repair_res.steps)
        if repair_res.repaired and repair_res.execution_result:
            final_sql = repair_res.sql
            exec_res = repair_res.execution_result
        else:
            failure_code = repair_res.error_code or failure_code
            failure_message = repair_res.final_error or failure_message

    latency = (time.monotonic() - t0) * 1000

    if exec_res is not None:
        if record_usage:
            ledger.record(
                UsageRecord(
                    request_id=req_id,
                    timestamp_utc=datetime.now(timezone.utc).isoformat(),
                    path="database",
                    configuration="A1",
                    model=model_id,
                    routing_reason="A1_fixed_pipeline",
                    escalated=False,
                    attempt=1 + repair_attempts,
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=total_tokens,
                    latency_ms=round(latency, 2),
                    status="success",
                    generated_sql=final_sql,
                    execution_status="success",
                    repair_attempts=repair_attempts,
                )
            )
        return GenerationResult(
            request_id=req_id,
            status="success",
            model_used=model_id,
            sql=final_sql,
            columns=exec_res.columns,
            rows=exec_res.rows,
            row_count=exec_res.row_count,
            truncated=exec_res.truncated,
            latency_ms=round(latency, 2),
            tokens_used=total_tokens,
            trajectory=trajectory,
            plan=plan.model_dump(),
            repair_attempts=repair_attempts,
            routing_reason="A1_fixed_pipeline",
        )

    # Both execution and repair failed
    if record_usage:
        ledger.record(
            UsageRecord(
                request_id=req_id,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                path="database",
                configuration="A1",
                model=model_id,
                routing_reason="A1_fixed_pipeline",
                escalated=False,
                attempt=1 + repair_attempts,
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=total_tokens,
                latency_ms=round(latency, 2),
                status="error",
                generated_sql=final_sql,
                execution_status="error",
                repair_attempts=repair_attempts,
            )
        )
    return GenerationResult(
        request_id=req_id,
        status="error",
        model_used=model_id,
        sql=final_sql,
        columns=[],
        rows=[],
        row_count=0,
        truncated=False,
        latency_ms=round(latency, 2),
        error_code=failure_code or ErrorCode.INVALID_SQL,
        error_message=failure_message or "Query execution and repair failed.",
        tokens_used=total_tokens,
        trajectory=trajectory,
        plan=plan.model_dump(),
        repair_attempts=repair_attempts,
        routing_reason="A1_fixed_pipeline",
    )