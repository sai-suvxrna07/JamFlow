from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), "[REDACTED_JWT]"),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|apikey|token|secret|password|authorization|key)"
            r"[\"']?\s*[:=]\s*[\"']?)[^\s&\"',;]+"
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\br8_[A-Za-z0-9]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bsb_(?:secret|publishable)_[A-Za-z0-9_-]{10,}"), "[REDACTED_KEY]"),
    (re.compile(r"(postgres(?:ql)?(?:\+psycopg)?://[^:/\s]+:)[^@\s]+@"), r"\1[REDACTED]@"),
    (re.compile(r"https?://[^\s\"']+"), "[URL]"),
)


def redact(value: str) -> str:
    for pattern, replacement in _REDACTIONS:
        value = pattern.sub(replacement, value)
    return value


def public_job_error(exc: BaseException, limit: int = 300) -> str:
    """User-visible job error: exception type plus a redacted, truncated message."""
    message = redact(str(exc)).strip() or "Job failed."
    return f"{type(exc).__name__}: {message}"[:limit]


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        record.msg = redact(message)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


_RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_") and value is not None:
                payload[key] = value
        if record.exc_text:
            payload["exc"] = record.exc_text
        return json.dumps(payload, default=str)


_handler: logging.Handler | None = None


def configure_logging(level: str = "INFO", fmt: str = "json") -> None:
    global _handler
    root = logging.getLogger()
    if _handler is not None:
        root.removeHandler(_handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RedactingFilter())
    if fmt.strip().lower() == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    _handler = handler


def init_sentry(dsn: str | None, *, environment: str, traces_sample_rate: float = 0.0) -> bool:
    """Initialise Sentry only when SENTRY_DSN is set; otherwise a no-op."""
    if not dsn or not dsn.strip():
        return False
    try:
        import sentry_sdk
    except ImportError:  # pragma: no cover
        logging.getLogger(__name__).warning("SENTRY_DSN set but sentry-sdk is not installed.")
        return False
    sentry_sdk.init(
        dsn=dsn.strip(),
        environment=environment,
        release="musico-worker@0.1.0",
        send_default_pii=False,
        traces_sample_rate=max(0.0, min(1.0, traces_sample_rate)),
    )
    return True
