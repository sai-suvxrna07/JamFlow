from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import queue
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from musico_api.config import Settings
from musico_api.observability import (
    client_ip_hash_var,
    redact,
    request_id_var,
    request_route_var,
    user_id_var,
)

logger = logging.getLogger("musico.audit")

# Security-relevant event types written to logs and (best effort) to public.security_events.
AUTH_FAILURE = "auth.failure"
AUTH_USER_SEEN = "auth.user_seen"
AUTHZ_FORBIDDEN = "authz.forbidden"
ADMIN_ACCESS = "admin.access"
RATE_LIMITED = "rate_limit.hit"
QUOTA_EXHAUSTED = "quota.exhausted"
REQUEST_TOO_LARGE = "request.too_large"

_SEVERITY = {
    AUTH_FAILURE: "warning",
    AUTH_USER_SEEN: "info",
    AUTHZ_FORBIDDEN: "warning",
    ADMIN_ACCESS: "info",
    RATE_LIMITED: "warning",
    QUOTA_EXHAUSTED: "info",
    REQUEST_TOO_LARGE: "warning",
}

_INSERT_SQL = text(
    """
    INSERT INTO public.security_events
        (event_type, severity, user_id, ip_hash, request_id, method, path, status_code, detail)
    VALUES
        (:event_type, :severity, :user_id, :ip_hash, :request_id, :method, :path, :status_code,
         CAST(:detail AS jsonb))
    """
)
_PRUNE_SQL = text("DELETE FROM public.security_events WHERE created_at < :cutoff")


def hash_ip(ip: str | None, salt: str) -> str | None:
    if not ip:
        return None
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()[:16]


class AuditRecorder:
    """Emit audit events as structured logs and persist them off the request path.

    Persistence is throttled per minute and uses a bounded queue so an attack flood can
    never amplify into unbounded database writes.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.ip_salt = settings.audit_ip_salt or settings.supabase_jwt_secret or "musico-audit"
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1000)
        self._lock = threading.Lock()
        self._window_start = time.monotonic()
        self._window_count = 0
        self._dropped = 0
        self._last_prune = 0.0
        self._thread: threading.Thread | None = None
        self._seen_users: dict[str, str] = {}

    @property
    def persistence_enabled(self) -> bool:
        return bool(self.settings.audit_db_enabled and self.settings.database_url)

    def record(
        self,
        event_type: str,
        *,
        status_code: int | None = None,
        user_id: str | uuid.UUID | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        route = request_route_var.get() or (None, None)
        uid = str(user_id) if user_id else user_id_var.get()
        event = {
            "event_type": event_type,
            "severity": _SEVERITY.get(event_type, "info"),
            "user_id": uid,
            "ip_hash": client_ip_hash_var.get(),
            "request_id": request_id_var.get(),
            "method": route[0],
            "path": (route[1] or "")[:256] or None,
            "status_code": status_code,
            "detail": {k: redact(str(v))[:300] for k, v in (detail or {}).items()},
        }
        log_level = logging.WARNING if event["severity"] == "warning" else logging.INFO
        logger.log(
            log_level,
            "security_event %s",
            event_type,
            extra={"audit": True, **{k: v for k, v in event.items() if k != "request_id"}},
        )
        if self.persistence_enabled and self._admit():
            try:
                self._queue.put_nowait(event)
            except queue.Full:
                self._dropped += 1
            else:
                self._ensure_thread()

    def record_user_seen(self, user_id: uuid.UUID, email: str | None) -> None:
        """Record at most one sign-in/activity event per user per UTC day per process."""
        today = datetime.now(UTC).date().isoformat()
        key = str(user_id)
        with self._lock:
            if self._seen_users.get(key) == today:
                return
            if len(self._seen_users) > 50_000:
                self._seen_users.clear()
            self._seen_users[key] = today
        domain = email.split("@", 1)[1] if email and "@" in email else None
        self.record(AUTH_USER_SEEN, user_id=user_id, detail={"email_domain": domain or ""})

    def _admit(self) -> bool:
        with self._lock:
            now = time.monotonic()
            if now - self._window_start >= 60:
                if self._dropped:
                    logger.warning(
                        "security_event persistence throttled",
                        extra={"dropped_events": self._dropped},
                    )
                self._window_start = now
                self._window_count = 0
                self._dropped = 0
            if self._window_count >= self.settings.audit_db_max_events_per_minute:
                self._dropped += 1
                return False
            self._window_count += 1
            return True

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._drain, name="musico-audit-writer", daemon=True
            )
            self._thread.start()

    def _drain(self) -> None:
        from musico_api.db import get_session_factory

        while True:
            event = self._queue.get()
            try:
                factory = get_session_factory(self.settings)
                with factory() as session, session.begin():
                    session.execute(_INSERT_SQL, {**event, "detail": json.dumps(event["detail"])})
                    now = time.monotonic()
                    if now - self._last_prune > 3600:
                        self._last_prune = now
                        cutoff = datetime.now(UTC) - timedelta(
                            days=max(1, self.settings.audit_retention_days)
                        )
                        session.execute(_PRUNE_SQL, {"cutoff": cutoff})
            except Exception as exc:
                logger.warning("Failed to persist security event: %s", type(exc).__name__)
            finally:
                self._queue.task_done()

    def flush(self, timeout_s: float = 2.0) -> None:
        """Block until queued events are written (used by tests and graceful shutdown)."""
        deadline = time.monotonic() + timeout_s
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.01)


_recorder_var: contextvars.ContextVar[AuditRecorder | None] = contextvars.ContextVar(
    "musico_audit_recorder", default=None
)


def bind_recorder(recorder: AuditRecorder) -> contextvars.Token[AuditRecorder | None]:
    return _recorder_var.set(recorder)


def get_recorder() -> AuditRecorder | None:
    return _recorder_var.get()


def audit(
    event_type: str,
    *,
    status_code: int | None = None,
    user_id: str | uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Record a security event via the active app's recorder (log-only if none)."""
    recorder = _recorder_var.get()
    if recorder is None:
        logger.info("security_event %s", event_type, extra={"audit": True})
        return
    recorder.record(event_type, status_code=status_code, user_id=user_id, detail=detail)
