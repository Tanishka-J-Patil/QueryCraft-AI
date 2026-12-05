"""
app/services/sql_executor.py

Executes a single validated read-only SQL statement against a SQLite database.
- Opens in read-only URI mode (mode=ro)
- Sets PRAGMA query_only = ON
- Enforces a timeout via progress_handler
- Caps returned rows at max_rows
- Never modifies any database
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)


@dataclass
class ExecutionResult:
    columns: list[str]
    rows: list[list]
    row_count: int
    truncated: bool
    latency_ms: float


def execute_read_only(
    sql: str,
    db_path: Path,
    *,
    timeout_seconds: int = 5,
    max_rows: int = 200,
) -> ExecutionResult:
    """
    Execute a single validated SELECT against db_path in read-only mode.

    Raises AppError with appropriate code on:
    - DATABASE_NOT_FOUND  — file missing
    - DATABASE_READ_ERROR — cannot open
    - QUERY_TIMEOUT       — exceeded timeout_seconds
    - DATABASE_READ_ERROR — runtime execution error

    Never executes writes. Never returns partial results on timeout.
    """
    if not db_path.exists():
        raise AppError(
            code=ErrorCode.DATABASE_NOT_FOUND,
            message=f"Database file not found.",
        )

    uri = f"file:{db_path}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    except sqlite3.OperationalError as exc:
        raise AppError(
            code=ErrorCode.DATABASE_READ_ERROR,
            message=f"Cannot open database for reading: {exc}",
        ) from exc

    # Belt-and-suspenders: also set PRAGMA query_only
    try:
        conn.execute("PRAGMA query_only = ON")
    except sqlite3.Error:
        pass  # read-only URI already prevents writes

    # Timeout via progress handler
    deadline = time.monotonic() + timeout_seconds
    timed_out = threading.Event()

    def _progress():
        if time.monotonic() > deadline:
            timed_out.set()
            return 1  # non-zero → interrupt
        return 0

    conn.set_progress_handler(_progress, 100)

    t0 = time.monotonic()
    try:
        cursor = conn.execute(sql)
        columns = [desc[0] for desc in (cursor.description or [])]

        rows: list[list] = []
        truncated = False
        for raw_row in cursor:
            if timed_out.is_set():
                conn.close()
                raise AppError(
                    code=ErrorCode.QUERY_TIMEOUT,
                    message=f"Query exceeded the {timeout_seconds}s timeout.",
                )
            if len(rows) >= max_rows:
                truncated = True
                break
            rows.append(list(raw_row))

        # Check timeout again after fetch loop
        if timed_out.is_set():
            conn.close()
            raise AppError(
                code=ErrorCode.QUERY_TIMEOUT,
                message=f"Query exceeded the {timeout_seconds}s timeout.",
            )

    except sqlite3.OperationalError as exc:
        conn.close()
        err_msg = str(exc)
        if "interrupted" in err_msg.lower():
            raise AppError(
                code=ErrorCode.QUERY_TIMEOUT,
                message=f"Query exceeded the {timeout_seconds}s timeout.",
            ) from exc
        raise AppError(
            code=ErrorCode.DATABASE_READ_ERROR,
            message=f"Query execution error: {exc}",
        ) from exc
    except sqlite3.Error as exc:
        conn.close()
        raise AppError(
            code=ErrorCode.DATABASE_READ_ERROR,
            message=f"Database error during query: {exc}",
        ) from exc
    else:
        conn.close()

    latency_ms = (time.monotonic() - t0) * 1000
    return ExecutionResult(
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated=truncated,
        latency_ms=round(latency_ms, 2),
    )
