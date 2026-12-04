from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "musico_request_id", default=None
)
client_ip_hash_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "musico_client_ip_hash", default=None
)
user_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "musico_user_id", default=None
)
request_route_var: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "musico_request_route", default=None
)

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
    (re.compile(r"\b(sk|rk|pk)[-_][A-Za-z0-9_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"\br8_[A-Za-z0-9]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bsb_(?:secret|publishable)_[A-Za-z0-9_-]{10,}"), "[REDACTED_KEY]"),
    (re.compile(r"(postgres(?:ql)?(?:\+psycopg)?://[^:/\s]+:)[^@\s]+@"), r"\1[REDACTED]@"),
)


def redact(value: str) -> str:
    for pattern, replacement in _REDACTIONS:
        value = pattern.sub(replacement, value)
    return value


class RedactingFilter(logging.Filter):
    """Scrub bearer tokens, JWTs, API keys, and DB passwords from every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed format args
            return True
        cleaned = redact(message)
        if cleaned != message or record.args:
            record.msg = cleaned
            record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class RequestContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "request_id", None) is None:
            record.request_id = request_id_var.get()
        if getattr(record, "user_id", None) is None:
            record.user_id = user_id_var.get()
        return True


_RESERVED_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key in _RESERVED_ATTRS or key.startswith("_") or value is None:
                continue
            payload[key] = value
        if record.exc_text:
            payload["exc"] = record.exc_text
        elif record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


_configured_handler: logging.Handler | None = None


def configure_logging(level: str = "INFO", fmt: str = "json") -> None:
    """Install a single redacting stdout handler on the root logger (idempotent)."""
    global _configured_handler
    root = logging.getLogger()
    if _configured_handler is not None:
        root.removeHandler(_configured_handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestContextFilter())
    handler.addFilter(RedactingFilter())
    if fmt.strip().lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s]: %(message)s")
        )
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    _configured_handler = handler
    for noisy in ("uvicorn.access",):
        logging.getLogger(noisy).addFilter(RedactingFilter())


def _scrub_sentry_event(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    req = event.get("request") or {}
    headers = req.get("headers")
    if isinstance(headers, dict):
        for name in list(headers):
            if name.lower() in {
                "authorization",
                "cookie",
                "apikey",
                "x-api-key",
                "x-goog-api-key",
                "xi-api-key",
            }:
                headers[name] = "[REDACTED]"
    if "data" in req:
        req["data"] = "[REDACTED]"
    if req.get("query_string"):
        req["query_string"] = redact(str(req["query_string"]))
    return event


def init_sentry(
    dsn: str | None,
    *,
    environment: str,
    release: str | None = None,
    traces_sample_rate: float = 0.0,
) -> bool:
    """Initialise Sentry only when a DSN is configured; otherwise a no-op."""
    if not dsn or not dsn.strip():
        return False
    try:
        import sentry_sdk
    except ImportError:  # pragma: no cover - sentry-sdk is a declared dependency
        logging.getLogger(__name__).warning("SENTRY_DSN set but sentry-sdk is not installed.")
        return False
    sentry_sdk.init(
        dsn=dsn.strip(),
        environment=environment,
        release=release,
        send_default_pii=False,
        traces_sample_rate=max(0.0, min(1.0, traces_sample_rate)),
        before_send=_scrub_sentry_event,
        max_request_body_size="never",
    )
    return True
