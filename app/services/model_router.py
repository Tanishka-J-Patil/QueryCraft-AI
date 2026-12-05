"""
app/services/model_router.py

Deterministic complexity router for A2 configuration.
Features:
- Estimated table count / join count from lexical match & BFS
- Presence of multiple conditions (AND, OR), aggregations (AVG, COUNT, MAX), grouping
- Nested query or set operation cues (UNION, EXCEPT, INTERSECT, subquery phrases)
- Complex multi-step phrasing

Routing rules:
- Clearly simple -> small model
- Clearly complex -> strong model
- If small model encounters recoverable failure -> escalate ONCE to strong model
- NEVER escalate on auth, quota, unsafe SQL, or schema unsupported errors.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Literal

from app.core.config import Settings
from app.core.errors import ErrorCode
from app.services.schema_inspector import SchemaInfo
from app.services.schema_selector import SchemaGraph, _GENERIC_WORDS, _norm

logger = logging.getLogger(__name__)

ComplexityLevel = Literal["simple", "complex"]


@dataclass
class RoutingDecision:
    initial_model: str
    complexity: ComplexityLevel
    reason: str
    features: dict[str, int | bool]


_NEGATION_RE = re.compile(r"\b(not|without|never|neither|nor|except|excluding|other than)\b")
_SET_RE = re.compile(r"\b(both\b.*\band\b|either\b.*\bor\b|intersect|union)\b")
_NESTED_RE = re.compile(r"\b(than (the )?average|than any|than all|than that of|subquery|nested|correlated)\b")
_SUPERLATIVE_RE = re.compile(r"\b(most|least|highest|lowest|largest|smallest|best|worst|oldest|youngest)\b")
_GROUPING_RE = re.compile(r"\b(each|per|every|different|distinct|number of|how many)\b")
_AGGREGATION_RE = re.compile(r"\b(average|avg|sum|count|maximum|max|minimum|min)\b")
_GROUP_BY_RE = re.compile(r"\b(for each|by each|grouped by|per)\b")


def _strict_tables(question, schema):
    tokens = {_norm(t) for t in re.findall(r"[A-Za-z0-9]+", question)}
    col_tokens = tokens - {_norm(w) for w in _GENERIC_WORDS}
    owners = {}
    for t in schema.tables:
        for c in t.columns:
            owners.setdefault(_norm(c.name), set()).add(t.name)
    hits = set()
    for t in schema.tables:
        parts = [_norm(p) for p in re.split(r"[^A-Za-z0-9]+", t.name) if p]
        if _norm(t.name) in tokens or (parts and all(p in tokens for p in parts)):
            hits.add(t.name)
        for c in t.columns:
            key = _norm(c.name)
            if len(c.name) >= 3 and key in col_tokens and len(owners[key]) == 1:
                hits.add(t.name)
    return sorted(hits)


def estimate_complexity(question: str, schema: SchemaInfo) -> tuple[ComplexityLevel, str, dict[str, int | bool]]:
    q = question.lower()
    strict = _strict_tables(question, schema)
    join_count = len(SchemaGraph(schema).connect_tables(strict)) if len(strict) > 1 else 0
    table_count = len(strict)
    has_negation = bool(_NEGATION_RE.search(q)); has_set_op = bool(_SET_RE.search(q))
    has_nested = bool(_NESTED_RE.search(q))
    has_ranked_group = bool(_SUPERLATIVE_RE.search(q)) and bool(_GROUPING_RE.search(q))
    has_aggregation = bool(_AGGREGATION_RE.search(q)); has_group_by = bool(_GROUP_BY_RE.search(q))
    condition_matches = len(re.findall(r"\b(and|or|where|having)\b", q))
    features = {"table_count": table_count, "join_count": join_count, "has_negation": has_negation,
      "has_set_operation": has_set_op, "has_nested": has_nested, "has_ranked_group": has_ranked_group,
      "has_aggregation": has_aggregation, "has_group_by": has_group_by, "condition_count": condition_matches}
    if table_count >= 3 or join_count >= 2:
        return "complex", f"Multi-table join required ({table_count} tables, {join_count} joins)", features
    if has_negation or has_set_op or has_nested:
        return "complex", "Negation, set operation or nested comparison", features
    if has_ranked_group:
        return "complex", "Ranking over grouped counts (most/least ... per group)", features
    if table_count >= 2 and bool(_GROUPING_RE.search(q)):
        return "complex", "Grouped or counted query across multiple tables", features
    if has_aggregation and has_group_by and table_count >= 2:
        return "complex", "Grouped aggregation across multiple tables", features
    if condition_matches >= 3:
        return "complex", f"Multiple filtering conditions ({condition_matches} conditions)", features
    return "simple", "Single or direct two-table query with standard filtering", features


def decide_route(question: str, schema: SchemaInfo, settings: Settings) -> RoutingDecision:
    """Choose initial model deterministically."""
    complexity, reason, features = estimate_complexity(question, schema)
    initial_model = settings.strong_model if complexity == "complex" else settings.small_model
    return RoutingDecision(
        initial_model=initial_model,
        complexity=complexity,
        reason=reason,
        features=features,
    )


def should_escalate(
    error_code: ErrorCode | None,
    current_model: str,
    settings: Settings,
    has_escalated_already: bool,
) -> bool:
    """
    Check if a small-model failure is recoverable and eligible for escalation to strong model.
    """
    # Can only escalate once
    if has_escalated_already:
        return False

    # Already on strong model
    if current_model == settings.strong_model:
        return False

    # DO NOT escalate on non-recoverable errors
    non_escalatable = {
        ErrorCode.SCHEMA_CANNOT_ANSWER,
        ErrorCode.UNSAFE_SQL,
        ErrorCode.MODEL_AUTH_ERROR,
        ErrorCode.MODEL_DAILY_QUOTA,
        ErrorCode.MODEL_RATE_LIMIT,
        ErrorCode.MODEL_UNAVAILABLE,
        ErrorCode.DATABASE_NOT_FOUND,
    }
    if error_code in non_escalatable:
        return False

    # Recoverable errors: syntax error, unknown column/table, runtime execution error
    recoverable = {
        ErrorCode.INVALID_SQL,
        ErrorCode.UNKNOWN_TABLE_OR_COLUMN,
        ErrorCode.DATABASE_READ_ERROR,
        ErrorCode.PLANNER_FAILED,
    }
    return error_code in recoverable
