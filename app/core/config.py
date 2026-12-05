from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    llm_provider: str = "groq"
    groq_api_key: SecretStr = SecretStr("")
    llm_reasoning_effort: str = "low"
    small_model: str = "openai/gpt-oss-20b"
    strong_model: str = "openai/gpt-oss-120b"
    a1_model: str = "openai/gpt-oss-120b"
    spider_dir: str = "data/spider"
    default_configuration: Literal["A0", "A1", "A2"] = "A2"
    max_question_chars: int = 1000
    max_result_rows: int = 200
    sql_timeout_seconds: int = 5
    max_repair_attempts: int = 2
    app_small_rpm: int = 20
    app_strong_rpm: int = 20
    app_small_daily_request_budget: int = 700
    app_strong_daily_request_budget: int = 700
    app_small_tpm_target: int = 6000
    app_strong_tpm_target: int = 6000
    app_max_concurrent_llm_requests: int = 1
    usage_ledger_path: str = "data/usage.jsonl"
    benchmark_sample_size: int = 75
    benchmark_seed: int = 42

    @field_validator("max_question_chars")
    @classmethod
    def validate_max_question_chars(cls, v: int) -> int:
        if v < 1:
            raise ValueError("max_question_chars must be >= 1")
        return v

    @field_validator("max_result_rows")
    @classmethod
    def validate_max_result_rows(cls, v: int) -> int:
        if v < 1:
            raise ValueError("max_result_rows must be >= 1")
        return v

    @field_validator("sql_timeout_seconds")
    @classmethod
    def validate_sql_timeout_seconds(cls, v: int) -> int:
        if v < 1:
            raise ValueError("sql_timeout_seconds must be >= 1")
        return v

    @field_validator("max_repair_attempts")
    @classmethod
    def validate_max_repair_attempts(cls, v: int) -> int:
        if v not in (0, 1, 2):
            raise ValueError("max_repair_attempts must be 0, 1, or 2")
        return v

    def __repr__(self) -> str:
        # Build a repr that never surfaces sensitive field names or their values.
        _SKIP_FIELDS = {"groq_api_key"}
        parts = []
        for field_name in self.__class__.model_fields:
            if field_name in _SKIP_FIELDS:
                continue
            parts.append(f"{field_name}={getattr(self, field_name)!r}")
        return f"Settings({', '.join(parts)})"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
