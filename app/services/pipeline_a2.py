"""
app/services/pipeline_a2.py

A2 Cost-Aware Routing Pipeline:
1. Estimate complexity deterministically (simple -> small, complex -> strong)
2. Execute A1 pipeline using the chosen initial model
3. If small model encounters recoverable failure, escalate ONCE to strong model
4. Never escalate on quota, auth, safety, or schema unsupported errors
5. Record initial_model, final_model, escalation flag, and routing reason to ledger.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
import uuid

from app.core.config import Settings
from app.core.errors import ErrorCode
from app.providers.groq_client import GroqClient
from app.services.model_router import decide_route, should_escalate
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.schema_inspector import SchemaInfo
from app.services.sql_generator import GenerationResult
from app.storage.usage_ledger import UsageLedger, UsageRecord

logger = logging.getLogger(__name__)


def execute_pipeline_a2(
    question: str,
    schema: SchemaInfo,
    *,
    settings: Settings,
    groq_client: GroqClient,
    ledger: UsageLedger,
    request_id: str | None = None,
) -> GenerationResult:
    """Execute the A2 cost-aware routing pipeline."""
    req_id = request_id or str(uuid.uuid4())
    t0 = time.monotonic()

    # 1. Deterministic routing decision
    routing_started = time.monotonic()
    route = decide_route(question, schema, settings)
    routing_duration_ms = round((time.monotonic() - routing_started) * 1000, 2)
    initial_model = route.initial_model
    logger.info("A2 routing decision: %s (%s)", initial_model, route.reason)

    routing_step = {
        "step": "routing",
        "title": "Complexity Routing Decision",
        "status": "success",
        "detail": f"Classified complexity as '{route.complexity}'. Selected model: {initial_model}. ({route.reason})",
        "duration_ms": routing_duration_ms,
        "input": {"question": question, "complexity": route.complexity},
        "output": {"model": initial_model, "reason": route.reason},
    }

    # 2. Run pipeline with initial model
    res: GenerationResult = execute_pipeline_a1(
        question,
        schema,
        settings=settings,
        groq_client=groq_client,
        ledger=ledger,
        model=initial_model,
        request_id=req_id,
        record_usage=False,
    )

    escalated = False
    final_model = initial_model
    all_trajectory = [routing_step] + list(res.trajectory)

    # 3. Check for escalation condition
    escalation_check_started = time.monotonic()
    escalation_eligible = res.status != "success" and should_escalate(
        res.error_code,
        current_model=initial_model,
        settings=settings,
        has_escalated_already=False,
    )
    escalation_check_duration_ms = round((time.monotonic() - escalation_check_started) * 1000, 2)
    if escalation_eligible:
        logger.info("A2 escalating recoverable error %s to strong model %s", res.error_code, settings.strong_model)
        escalated = True
        final_model = settings.strong_model
        escalation_step = {
            "step": "escalation",
            "title": "Model Escalation",
            "status": "warning",
            "detail": f"Recoverable error encountered with {initial_model}: {res.error_message}. Escalating to strong model {settings.strong_model}.",
            "duration_ms": escalation_check_duration_ms,
            "input": {"initial_model": initial_model, "error": res.error_message},
            "output": {"escalated_model": settings.strong_model},
        }
        all_trajectory.append(escalation_step)

        second_res = execute_pipeline_a1(
            question,
            schema,
            settings=settings,
            groq_client=groq_client,
            ledger=ledger,
            model=settings.strong_model,
            request_id=req_id,
            record_usage=False,
        )
        second_res.tokens_used += res.tokens_used
        all_trajectory.extend(second_res.trajectory)
        res = second_res

    res.model_used = final_model
    res.trajectory = all_trajectory
    res.routing_reason = route.reason
    res.escalated = escalated

    latency = (time.monotonic() - t0) * 1000

    # 4. Record top-level A2 ledger entry
    ledger.record(
        UsageRecord(
            request_id=req_id,
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
            path="database",
            configuration="A2",
            model=final_model,
            routing_reason=route.reason,
            escalated=escalated,
            attempt=2 if escalated else 1,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=res.tokens_used,
            latency_ms=round(latency, 2),
            status=res.status,
            generated_sql=res.sql,
            execution_status="success" if res.status == "success" else "error",
            error_type=res.error_code.value if res.error_code else None,
        )
    )

    return res
