from __future__ import annotations

import logging
import sys

_SENSITIVE_KEYWORDS = ("api_key", "authorization", "groq_api_key", "secret")


class _RedactingFilter(logging.Filter):
    """Replace log message / extra fields that contain sensitive keywords."""

    def _contains_sensitive(self, value: str) -> bool:
        lower = value.lower()
        return any(kw in lower for kw in _SENSITIVE_KEYWORDS)

    def filter(self, record: logging.LogRecord) -> bool:
        # Check and redact the message
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)

        if self._contains_sensitive(msg):
            record.msg = "[REDACTED]"
            record.args = ()

        # Check and redact extra attributes (anything beyond standard LogRecord attrs)
        standard_attrs = logging.LogRecord.__dict__.keys() | {
            "message",
            "asctime",
            "exc_info",
            "exc_text",
            "stack_info",
        }
        for attr in list(vars(record).keys()):
            if attr.startswith("_") or attr in standard_attrs:
                continue
            val = getattr(record, attr, None)
            if val is not None and self._contains_sensitive(str(val)):
                setattr(record, attr, "[REDACTED]")

        return True


def setup_logging(level: int = logging.INFO) -> None:
    """Configure stdlib logging with structured output and secret redaction."""
    root = logging.getLogger()
    root.setLevel(level)

    if root.handlers:
        # Already configured; just ensure our filter is present
        for handler in root.handlers:
            if not any(isinstance(f, _RedactingFilter) for f in handler.filters):
                handler.addFilter(_RedactingFilter())
        return

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)-8s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    handler.setFormatter(formatter)
    handler.addFilter(_RedactingFilter())
    root.addHandler(handler)
