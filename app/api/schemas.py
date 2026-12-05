from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class TrajectoryStep(BaseModel):
    step: str
    title: str
    status: str
    detail: str | None = None
    duration_ms: float | None = None
    input: Any = None
    output: Any = None


class QueryRequest(BaseModel):
    question: str
    database_id: str | None = None
    configuration: Literal["A0", "A1", "A2"] = "A2"

    @field_validator("question", mode="before")
    @classmethod
    def strip_question(cls, v: str) -> str:
        if isinstance(v, str):
            v = v.strip()
        return v

    @field_validator("question")
    @classmethod
    def question_not_empty(cls, v: str) -> str:
        if not v:
            raise ValueError("question must not be empty or whitespace")
        return v


class ErrorDetail(BaseModel):
    code: str
    message: str


class DatabaseQueryResponse(BaseModel):
    request_id: str
    intent: Literal["database"] = "database"
    configuration: str
    model_used: str
    routing_reason: str | None
    escalated: bool
    status: str
    sql: str | None
    columns: list[str]
    rows: list[list]
    row_count: int
    truncated: bool
    latency_ms: float
    error: ErrorDetail | None
    tokens_used: int | None = 0
    trajectory: list[TrajectoryStep] = Field(default_factory=list)
    plan: dict | None = None
    repair_attempts: int = 0


class SecurityValidateRequest(BaseModel):
    sql: str
    database_id: str | None = None


class SecurityValidateResponse(BaseModel):
    allowed: bool
    statement_type: str | None = None
    error_code: str | None = None
    message: str | None = None


class GeneralResponse(BaseModel):
    request_id: str
    intent: Literal["general"] = "general"
    model_used: str
    status: str
    answer: str | None
    latency_ms: float
    error: ErrorDetail | None


class HealthResponse(BaseModel):
    status: str
    provider: str
    models_configured: bool
    database_registry_loaded: bool


class DatabaseInfo(BaseModel):
    id: str
    display_name: str
