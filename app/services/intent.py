"""
app/services/intent.py

Deterministic intent classifier for QueryCraft AI.
Classifies user questions into:
- 'database': requests to list/count/filter/compare/aggregate/rank/summarize database records.
- 'unsupported': conceptual, conversational, or unrelated questions.
- 'unclear': ambiguous requests lacking sufficient context to proceed safely.

Also detects live external data requests (e.g. current weather, live stock prices).
No LLM calls — deterministic, fast, and fully unit-testable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

IntentType = Literal["database", "unsupported", "unclear"]


@dataclass
class IntentResult:
    intent: IntentType
    confidence: float           # Internal heuristic only (0.0 to 1.0)
    reason: str
    clarification_question: str | None = None
    is_live_data_request: bool = False
    is_mixed_request: bool = False


# ---------------------------------------------------------------------------
# Lexical heuristics and patterns
# ---------------------------------------------------------------------------

_LIVE_DATA_PATTERNS = [
    r"\b(weather|temperature|forecast)\b",
    r"\b(stock price|stock market|cryptocurrency|crypto price|bitcoin price)\b",
    r"\b(traffic today|traffic right now|current time|today's news|breaking news)\b",
    r"\b(live score|match score|current score)\b",
]

_UNCLEAR_PATTERNS = [
    r"^(show|give|get|find|what is)( me)? (the best|it|this|that|them|one|something)\b",
    r"^tell me more$",
    r"^help$",
    r"^who is better\??$",
    r"^best one\??$",
]

_CONCEPTUAL_PATTERNS = [
    r"^(what is|what are|explain|describe|define|how does|why is|difference between|compare)\b",
    r"\b(normalization|machine learning|deep learning|neural network|algorithm|acid|b-tree)\b",
    r"\b(supervised|unsupervised|reinforcement learning|gradient descent|backprop)\b",
    r"\b(what does .* mean|how do .* work|tell me about .* in general)\b",
]

_DB_ACTION_PATTERNS = [
    r"\b(how many|count|number of|list|show|find|get|which|what is the highest|what is the lowest)\b",
    r"\b(average|avg|sum|total|minimum|min|maximum|max|top|bottom)\b",
    r"\b(where|having|grouped by|order by|sorted by|ranked by|filter|who earns|who has)\b",
]


def classify_intent(
    question: str,
    *,
    has_selected_database: bool = True,
    known_table_names: list[str] | None = None,
    known_column_names: list[str] | None = None,
) -> IntentResult:
    """
    Classify the intent of user input deterministically.
    """
    q = question.strip()
    q_lower = q.lower()

    if not q:
        return IntentResult(
            intent="unclear",
            confidence=1.0,
            reason="Empty question.",
            clarification_question="Please enter a question.",
        )

    greeting_or_thanks = re.compile(
        r"^\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|thanks?|thank\s+you)\b",
        re.IGNORECASE,
    )
    if greeting_or_thanks.search(q_lower):
        return IntentResult(
            intent="unsupported",
            confidence=0.95,
            reason="Greeting or thanks is not a database-query request.",
        )

    # 1. Check live external data requests
    for pat in _LIVE_DATA_PATTERNS:
        if re.search(pat, q_lower):
            return IntentResult(
                intent="unsupported",
                confidence=0.95,
                reason="Live external data is not available through the database-query application.",
                is_live_data_request=True,
            )

    # 2. Check explicitly unclear / ambiguous input
    for pat in _UNCLEAR_PATTERNS:
        if re.search(pat, q_lower):
            return IntentResult(
                intent="unclear",
                confidence=0.90,
                reason="The question is too ambiguous to determine target records or intent.",
                clarification_question=(
                    "Could you please specify which entity or metric you would like to look up?"
                ),
            )

    # 3. Check for mentions of known database tables or columns
    schema_match = False
    if known_table_names:
        for name in known_table_names:
            if re.search(r"\b" + re.escape(name.lower()) + r"\b", q_lower):
                schema_match = True
                break
    if not schema_match and known_column_names:
        for name in known_column_names:
            if re.search(r"\b" + re.escape(name.lower()) + r"\b", q_lower):
                schema_match = True
                break

    db_start = re.compile(
        r"^\s*(what is the number of|how many|which|list|find|show|count|give|what are)\b",
        re.IGNORECASE,
    )

    # 4. Check conceptual / educational questions
    is_conceptual = False
    for pat in _CONCEPTUAL_PATTERNS:
        if re.search(pat, q_lower):
            is_conceptual = True
            break

    has_record_query = any(re.search(pat, q_lower) for pat in _DB_ACTION_PATTERNS)
    if (
        has_selected_database
        and db_start.search(q_lower)
        and not (is_conceptual and not schema_match and not has_record_query)
    ):
        return IntentResult(
            intent="database",
            confidence=0.95,
            reason="Database-action wording indicates a request to inspect selected database records.",
        )

    # If it asks "What is normalization?", it is unsupported.
    # But if it asks "What is the average salary in the department table?", it's database.
    if is_conceptual:
        # Check if it also asks for specific database records
        has_record_query = any(re.search(pat, q_lower) for pat in _DB_ACTION_PATTERNS)
        if (schema_match or has_record_query or db_start.search(q_lower)) and not re.search(r"^(what is|explain) (a |an )?[a-z_ ]+ (in general|conceptually)\b", q_lower):
            # If it's asking for a specific entity calculation e.g. "What is the highest salary"
            if re.search(r"\b(highest|lowest|average|maximum|minimum|count|total|sum)\b", q_lower):
                return IntentResult(
                    intent="database",
                    confidence=0.85,
                    reason="Aggregation or record lookup about database entities.",
                )
        return IntentResult(
            intent="unsupported",
            confidence=0.90,
            reason="Conceptual or unrelated question is not a database-query request.",
        )

    # 5. Check database query cues
    for pat in _DB_ACTION_PATTERNS:
        if re.search(pat, q_lower):
            return IntentResult(
                intent="database",
                confidence=0.90,
                reason="Question asks to inspect, filter, count, or aggregate records.",
            )

    if schema_match or db_start.search(q_lower):
        return IntentResult(
            intent="database",
            confidence=0.85,
            reason="Question references known table or column names from the selected schema.",
        )

    # 6. Default fallback
    if has_selected_database:
        return IntentResult(
            intent="database",
            confidence=0.60,
            reason="Question submitted against selected database without strong database cues.",
        )

    return IntentResult(
        intent="unsupported",
        confidence=0.70,
        reason="Input does not request information from the selected database.",
    )
