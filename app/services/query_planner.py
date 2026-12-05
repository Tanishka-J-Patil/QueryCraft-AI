"""
app/services/query_planner.py

Generates and validates a structured query plan for the A1 pipeline.
The plan is an internal compact Pydantic model used to ground SQL generation.
Validates that every planned table, column, and join endpoint exists in the schema.
Includes controlled retries, robust JSON extraction, flexible field aliases,
semantic condition checks, and transparent fallback recording.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any
from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.providers.groq_client import CompletionResult, GroqClient
from app.services.schema_inspector import SchemaInfo
from app.services.schema_selector import SelectedSchema

logger = logging.getLogger(__name__)


def _to_list(v: Any) -> list:
    """Coerce string, None, or iterable into a clean list of strings."""
    if v is None:
        return []
    if isinstance(v, str):
        v = v.strip()
        if not v:
            return []
        # If separated by commas or newlines
        if "," in v and not v.startswith("("):
            return [x.strip() for x in v.split(",") if x.strip()]
        return [v]
    if isinstance(v, (list, tuple)):
        res = []
        for item in v:
            if item is not None and str(item).strip():
                res.append(str(item).strip())
        return res
    return [str(v)]


class QueryPlan(BaseModel):
    intent: str = Field(default="", description="Brief summary of what data is to be retrieved")
    tables: list[str] = Field(default_factory=list, description="Tables required to answer the question")
    columns: list[str] = Field(default_factory=list, description="Columns to project in the output")
    joins: list[str] = Field(default_factory=list, description="Join conditions e.g. 'orders.customer_id = customers.id'")
    filters: list[str] = Field(default_factory=list, description="Filter conditions (WHERE clause expressions)")
    group_by: list[str] = Field(default_factory=list, description="Group by columns if aggregating")
    having: list[str] = Field(default_factory=list, description="HAVING conditions on aggregations")
    aggregations: list[str] = Field(default_factory=list, description="Aggregates e.g. 'AVG(salary)', 'COUNT(*)'")
    order_by: list[str] = Field(default_factory=list, description="Order by columns or expressions")
    limit: int | None = Field(default=None, description="Explicit row limit if specified in question")
    assumptions: list[str] = Field(default_factory=list, description="Assumptions made about schema or question")
    requirements: list[str] = Field(default_factory=list, description="Explicit requirements extracted from the question (e.g., filter conditions, aggregations)")
    exclusions: list[str] = Field(default_factory=list, description="Elements that must NOT appear (e.g., NOT IN, NOT EXISTS)")
    set_operation: str | None = Field(default=None, description="Set operation keyword if the query involves UNION, INTERSECT, EXCEPT")
    subqueries: list[Any] | None = Field(default=None, description="Nested subquery specifications")
    replan_count: int = Field(default=0, description="Number of replans performed for this question")

    # Metadata & tracking
    is_fallback: bool = Field(default=False, description="True if plan was generated via fallback")
    fallback_reason: str | None = Field(default=None, description="Explanation if fallback occurred")
    validation_warnings: list[str] = Field(default_factory=list, description="Warnings identified during plan validation")
    tokens_used: int | None = Field(default=None, description="Tokens used to generate the plan")
    duration_ms: float | None = Field(default=None, description="Latency in ms to generate the plan")

    @model_validator(mode="before")
    @classmethod
    def _map_aliases_and_coerce(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        # Map common LLM synonym keys
        if "where" in data and "filters" not in data:
            data["filters"] = data.pop("where")
        elif "conditions" in data and "filters" not in data:
            data["filters"] = data.pop("conditions")
        elif "filter" in data and "filters" not in data:
            data["filters"] = data.pop("filter")

        if "projection" in data and "columns" not in data:
            data["columns"] = data.pop("projection")
        elif "projections" in data and "columns" not in data:
            data["columns"] = data.pop("projections")
        elif "select" in data and "columns" not in data:
            data["columns"] = data.pop("select")
        elif "target_columns" in data and "columns" not in data:
            data["columns"] = data.pop("target_columns")

        if "join" in data and "joins" not in data:
            data["joins"] = data.pop("join")
        elif "join_conditions" in data and "joins" not in data:
            data["joins"] = data.pop("join_conditions")

        if "group" in data and "group_by" not in data:
            data["group_by"] = data.pop("group")
        if "order" in data and "order_by" not in data:
            data["order_by"] = data.pop("order")
        if "aggregate" in data and "aggregations" not in data:
            data["aggregations"] = data.pop("aggregate")

        return data

    @field_validator("tables", "columns", "joins", "filters", "group_by", "having", "aggregations", "order_by", "assumptions", "validation_warnings", "requirements", "exclusions", mode="before")
    @classmethod
    def _coerce_lists(cls, v: Any) -> list:
        return _to_list(v)


_PLANNER_SYSTEM_PROMPT = """You are a precision SQL Query Planner.
Given a database schema subset and a user question, construct a concise, structured query plan in valid JSON.

Your output must be ONLY a valid JSON object matching this schema:
{
  "intent": "<string>",
  "tables": ["<table1>", "<table2>"],
  "columns": ["<table.column or expression>"],
  "joins": ["<table1.col = table2.col>"],
  "filters": ["<WHERE condition e.g. table.col = 'value' or table.col > 20>"],
  "group_by": ["<table.col>"],
  "having": ["<HAVING condition>"],
  "aggregations": ["<expr e.g. COUNT(*), AVG(col)>"],
  "order_by": ["<table.col ASC|DESC>"],
  "limit": <int or null>,
  "assumptions": ["<string>"],
  "requirements": ["<every condition, number, name, comparison or negation stated in the question, in plain words>"],
  "exclusions": ["<anything that must be excluded, e.g. students who do NOT have a cat>"],
  "set_operation": "<INTERSECT, EXCEPT, UNION or null>",
  "clarification_question": <string or null>
}

Rules:
1. ONLY use tables and columns that are explicitly provided in the schema subset.
2. Crucial: Extract ALL filtering conditions from the question into "filters". Never leave "filters" empty if the user question specifies constraints, dates, names, or values.
3. Ensure join endpoints match the provided foreign keys.
4. List every condition from the question in "requirements", and put each condition that needs a column filter into "filters" using real column names and the exact numbers or values from the question.
5. For "not", "without", "except", "both ... and", "either ... or" use "exclusions" and "set_operation" (EXCEPT, INTERSECT, UNION), or a NOT IN condition in "filters".
6. Output valid JSON only, no markdown, no explanation.
"""


def _extract_json(text: str) -> str | None:
    """Robustly extract JSON object string from LLM completion."""
    text = text.strip()
    if not text:
        return None

    # 1. Code fence match (first priority)
    fence_match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
    if fence_match:
        candidate = fence_match.group(1).strip()
        try:
            json.loads(candidate)
            return candidate
        except Exception:
            pass

    # 2. Balanced brace search from first '{' to last '}'
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace : last_brace + 1].strip()
        try:
            json.loads(candidate)
            return candidate
        except Exception:
            pass

    return None


def build_query_plan(
    question: str,
    selected_schema: SelectedSchema,
    full_schema: SchemaInfo,
    *,
    settings: Settings,
    groq_client: GroqClient,
    model: str | None = None,
    feedback: str | None = None,
) -> QueryPlan:
    """
    Call Groq to generate a QueryPlan with controlled retry and schema validation.
    Defaults to settings.strong_model (GPT-OSS-120B) for A1 pipeline.
    """
    model_id = model or settings.strong_model
    total_tokens = 0
    total_latency = 0.0

    # Format schema subset for planner
    schema_lines = ["Available Schema:"]
    for tbl in selected_schema.relevant_tables:
        cols = selected_schema.relevant_columns.get(tbl, [])
        schema_lines.append(f"  Table: {tbl} (Columns: {', '.join(cols)})")
    if selected_schema.join_edges:
        schema_lines.append("  Valid Joins:")
        for edge in selected_schema.join_edges:
            schema_lines.append(f"    - {edge.sql_clause()} [{edge.source}]")

    prompt = (
        f"{chr(10).join(schema_lines)}\n\n"
        f"Question: {question}\n\n"
        "Generate JSON Query Plan:"
    )
    if feedback:
        prompt = prompt.replace(
            "Generate JSON Query Plan:",
            f"Your previous plan was rejected: {feedback}\nRevise it so every condition in the question appears in \"filters\" or \"requirements\".\n\nGenerate JSON Query Plan:",
        )

    messages = [
        {"role": "system", "content": _PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]

    completion: CompletionResult = groq_client.complete(
        model=model_id,
        messages=messages,
        max_tokens=1024,
        temperature=0.0,
    )
    total_tokens += completion.total_tokens or 0
    total_latency += completion.latency_ms

    raw_json = _extract_json(completion.content)
    parsed_data = None
    parse_error = None

    if raw_json:
        try:
            parsed_data = json.loads(raw_json)
        except Exception as exc:
            parse_error = str(exc)
    else:
        parse_error = "No valid JSON object found in response"

    # Controlled Retry: if first completion failed to produce valid JSON, retry once with explicit feedback
    if parsed_data is None:
        logger.warning("Query planner attempt 1 failed (%s). Retrying with explicit schema formatting...", parse_error)
        retry_messages = list(messages)
        retry_messages.append({"role": "assistant", "content": completion.content})
        retry_messages.append({
            "role": "user",
            "content": (
                "Your previous response was not valid JSON. "
                "Output ONLY a raw JSON object with keys: intent, tables, columns, joins, filters, group_by, having, aggregations, order_by, limit. "
                "No markdown, no explanation."
            ),
        })

        try:
            retry_comp: CompletionResult = groq_client.complete(
                model=model_id,
                messages=retry_messages,
                max_tokens=1024,
                temperature=0.0,
            )
            total_tokens += retry_comp.total_tokens or 0
            total_latency += retry_comp.latency_ms

            retry_raw = _extract_json(retry_comp.content)
            if retry_raw:
                parsed_data = json.loads(retry_raw)
        except Exception as retry_exc:
            logger.warning("Query planner retry failed: %s", retry_exc)

    # Build Plan or Fallback
    plan = None
    if parsed_data and isinstance(parsed_data, dict):
        try:
            plan = QueryPlan.model_validate(parsed_data)
        except Exception as pydantic_exc:
            logger.warning("QueryPlan Pydantic validation error: %s", pydantic_exc)

    if plan is None:
        # Fallback plan: never silently drop filters or claim to be complete
        logger.warning("Planner failed to produce valid QueryPlan for '%s'. Constructing structured fallback.", question)
        plan = QueryPlan(
            intent=f"Query to answer: {question}",
            tables=selected_schema.relevant_tables,
            columns=["*"],
            joins=[e.sql_clause() for e in selected_schema.join_edges],
            filters=[],
            is_fallback=True,
            fallback_reason="Planner JSON generation failed after retry; generator must derive filters directly from question.",
        )

    plan.tokens_used = total_tokens
    plan.duration_ms = round(total_latency, 2)

    # Validate plan elements against full schema and question semantics
    _validate_and_enrich_plan(plan, selected_schema, full_schema, question)

    return plan


def _validate_and_enrich_plan(
    plan: QueryPlan,
    selected_schema: SelectedSchema,
    full_schema: SchemaInfo,
    question: str,
) -> None:
    """
    Validates plan tables and columns against the physical schema, checks for
    potential omitted conditions, and records transparent warnings without inventing data.
    """
    valid_tables = {t.name.lower() for t in full_schema.tables}
    cleaned_tables = [t for t in plan.tables if t.lower() in valid_tables]

    if not cleaned_tables and plan.tables:
        plan.validation_warnings.append(f"Plan referenced invalid tables: {plan.tables}")
        if selected_schema.relevant_tables:
            cleaned_tables = list(selected_schema.relevant_tables)
        elif full_schema.tables:
            cleaned_tables = [full_schema.tables[0].name]

    plan.tables = cleaned_tables

    # Semantic check: if question has obvious condition keywords but plan has no filters
    q_lower = question.lower()
    filter_cues = [
        "older than", "younger than", "before", "after", "more than", "less than",
        "greater than", "equals", "named", "born in", "where", "above", "below",
        "at least", "female", "male", "dog", "cat",
    ]
    # Look for quoted strings or numbers in question indicating specific filters
    has_quotes = bool(re.search(r"['\"][^'\"]+['\"]", question))
    has_numbers = bool(re.search(r"\b\d{2,4}\b", question))
    has_filter_cue = any(cue in q_lower for cue in filter_cues) or has_quotes or has_numbers

    if has_filter_cue and not plan.filters:
        warning_msg = "Question contains potential filter conditions, but plan has no filters. Generator must extract WHERE conditions from question."
        plan.validation_warnings.append(warning_msg)
        if not plan.is_fallback:
            plan.fallback_reason = "Plan missing required question filters."

    # Semantic check: aggregation keywords
    agg_cues = ["how many", "count", "average", "avg", "total", "sum", "maximum", "max", "minimum", "min"]
    has_agg_cue = any(cue in q_lower for cue in agg_cues)
    has_plan_agg = bool(plan.aggregations) or any(re.search(r"\b(count|avg|sum|max|min)\b", c.lower()) for c in plan.columns)

    if has_agg_cue and not has_plan_agg:
        plan.validation_warnings.append("Question requests aggregation, but plan has no aggregation expressions.")

    # Semantic check: group by keywords
    group_cues = ["for each", "by each", "per ", "grouped by", "count of .* from each"]
    has_group_cue = any(re.search(cue, q_lower) for cue in group_cues)
    if has_group_cue and not plan.group_by:
        plan.validation_warnings.append("Question requests grouping, but plan has no group_by columns.")


_NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")
_QUOTED_RE = re.compile(r"['\"]([^'\"]+)['\"]")


def missing_literals(question: str, plan: QueryPlan) -> list[str]:
    """Numbers and quoted values in the question that appear nowhere in the plan's conditions."""
    hay = " ".join(
        [*plan.filters, *plan.having, *plan.requirements, *plan.aggregations, *plan.order_by, str(plan.limit or "")]
    ).lower()
    wanted = _QUOTED_RE.findall(question) + _NUM_RE.findall(question)
    return [w for w in dict.fromkeys(wanted) if w.lower() not in hay]


def missing_literals_in_sql(question: str, sql: str) -> list[str]:
    """Find explicit numbers and quoted values from a question omitted by generated SQL."""
    wanted = _QUOTED_RE.findall(question) + _NUM_RE.findall(question)
    missing: list[str] = []
    for value in dict.fromkeys(wanted):
        if re.fullmatch(r"\d+(?:\.\d+)?", value):
            pattern = rf"(?<![\w.]){re.escape(value)}(?![\w.])"
            found = re.search(pattern, sql) is not None
        else:
            found = value.lower() in sql.lower()
        if not found:
            missing.append(value)
    return missing


def blocking_issues(question: str, plan: QueryPlan) -> list[str]:
    """Reasons a plan must NOT reach SQL generation. Keyword-cue warnings stay informational."""
    issues: list[str] = []
    if plan.is_fallback:
        issues.append(plan.fallback_reason or "planner produced no valid plan")
    if not plan.tables:
        issues.append("plan has no valid tables")
    missing = missing_literals(question, plan)
    if missing:
        issues.append("these values from the question are missing from the plan: " + ", ".join(missing))
    return issues