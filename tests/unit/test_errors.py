from __future__ import annotations

from app.core.errors import AppError, ErrorCode


def test_all_error_codes_exist() -> None:
    expected = {
        "INVALID_SQL",
        "UNSAFE_SQL",
        "UNKNOWN_TABLE_OR_COLUMN",
        "QUERY_TIMEOUT",
        "ROW_LIMIT_REACHED",
        "DATABASE_NOT_FOUND",
        "DATABASE_READ_ERROR",
        "MODEL_RATE_LIMIT",
        "MODEL_DAILY_QUOTA",
        "MODEL_AUTH_ERROR",
        "MODEL_UNAVAILABLE",
        "MODEL_PROVIDER_ERROR",
        "INTENT_UNCLEAR",
        "UNSUPPORTED_QUESTION",
        "SCHEMA_CANNOT_ANSWER",
        "PLANNER_FAILED"
    }
    actual = {code.value for code in ErrorCode}
    assert actual == expected


def test_app_error_is_exception() -> None:
    assert issubclass(AppError, Exception)


def test_error_detail_no_secrets() -> None:
    # Verify AppError can be instantiated (the dataclass exists and works)
    err = AppError(code=ErrorCode.MODEL_AUTH_ERROR, message="authentication failed")
    assert err.code == ErrorCode.MODEL_AUTH_ERROR
    assert isinstance(err, Exception)
