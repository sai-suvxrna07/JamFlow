from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import uuid
from typing import Any

from fastapi import HTTPException, status
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from musico_api import audit as audit_events
from musico_api.audit import AuditRecorder, bind_recorder, hash_ip
from musico_api.config import Settings
from musico_api.observability import (
    client_ip_hash_var,
    request_id_var,
    request_route_var,
    user_id_var,
)

access_logger = logging.getLogger("musico.access")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
UPLOAD_PATHS = frozenset({"/api/assets/upload"})
_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")
EXPENSIVE_PREFIXES = ("/api/ai/", "/api/jobs", "/api/assets/upload")

_BASE_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (
        b"permissions-policy",
        b"camera=(), microphone=(self), midi=(self), geolocation=(), payment=(), usb=()",
    ),
    (b"x-permitted-cross-domain-policies", b"none"),
)
_API_CSP = (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")
_SPA_CSP = (
    b"content-security-policy",
    b"default-src 'self'; script-src 'self' blob:; worker-src 'self' blob:; "
    b"style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    b"media-src 'self' data: blob:; connect-src 'self' blob: data:; font-src 'self' data:; "
    b"object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
)
_HSTS = (b"strict-transport-security", b"max-age=63072000; includeSubDomains")
_NO_STORE = (b"cache-control", b"no-store")


class RateLimiter:
    """Thread-safe token bucket per key. State is per process (Render free = 1 instance)."""

    def __init__(self, per_minute: int, *, max_keys: int = 50_000) -> None:
        self.capacity = float(max(1, per_minute))
        self.refill_per_s = self.capacity / 60.0
        self.max_keys = max_keys
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, cost: float = 1.0) -> tuple[bool, int]:
        """Consume ``cost`` tokens. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.refill_per_s)
            if tokens >= cost:
                self._buckets[key] = (tokens - cost, now)
                return True, 0
            self._buckets[key] = (tokens, now)
            if len(self._buckets) > self.max_keys:
                self._evict(now)
            return False, max(1, math.ceil((cost - tokens) / self.refill_per_s))

    def _evict(self, now: float) -> None:
        full_after = self.capacity / self.refill_per_s
        stale = [k for k, (_, last) in self._buckets.items() if now - last > full_after]
        for k in stale:
            del self._buckets[k]
        if len(self._buckets) > self.max_keys:
            self._buckets.clear()


class SecurityState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.ip_limiter = RateLimiter(settings.rate_limit_ip_per_minute)
        self.user_limiter = RateLimiter(settings.rate_limit_user_per_minute)
        self.expensive_limiter = RateLimiter(settings.rate_limit_expensive_per_minute)
        self.audit = AuditRecorder(settings)


def client_ip_from_scope(scope: Scope, trusted_hops: int) -> str | None:
    """Resolve the client IP, trusting only the last ``trusted_hops`` X-Forwarded-For entries.

    Entries to the left of those are client-controlled and are ignored.
    """
    if trusted_hops > 0:
        for name, value in scope.get("headers") or []:
            if name == b"x-forwarded-for":
                hops = [h.strip() for h in value.decode("latin-1").split(",") if h.strip()]
                if hops:
                    return hops[max(0, len(hops) - trusted_hops)]
    client = scope.get("client")
    return client[0] if client else None


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers") or []:
        if key == name:
            return value.decode("latin-1")
    return None


def too_many_requests(retry_after: int, detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=detail,
        headers={"Retry-After": str(retry_after)},
    )


def enforce_user_rate_limits(state: SecurityState, user_id: str, method: str, path: str) -> None:
    if not state.settings.rate_limit_enabled:
        return
    allowed, retry = state.user_limiter.hit(user_id)
    if not allowed:
        audit_events.audit(
            audit_events.RATE_LIMITED, status_code=429, user_id=user_id, detail={"scope": "user"}
        )
        raise too_many_requests(retry, "Too many requests. Please slow down.")
    if method in {"POST", "PUT", "PATCH"} and path.startswith(EXPENSIVE_PREFIXES):
        allowed, retry = state.expensive_limiter.hit(user_id)
        if not allowed:
            audit_events.audit(
                audit_events.RATE_LIMITED,
                status_code=429,
                user_id=user_id,
                detail={"scope": "expensive"},
            )
            raise too_many_requests(
                retry, "Too many AI, job, or upload requests. Please wait a moment."
            )


class SecurityMiddleware:
    """Pure ASGI middleware: request IDs, security headers, body limits, per-IP rate limiting,
    and one structured access log line per request."""

    def __init__(self, app: ASGIApp, state: SecurityState) -> None:
        self.app = app
        self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        settings = self.state.settings
        started = time.perf_counter()
        method: str = scope.get("method", "GET")
        path: str = scope.get("path", "")

        incoming_id = _header(scope, b"x-request-id")
        request_id = (
            incoming_id if incoming_id and _REQUEST_ID_RE.match(incoming_id) else uuid.uuid4().hex
        )
        ip = client_ip_from_scope(scope, settings.trusted_proxy_hops)
        ip_hash = hash_ip(ip, self.state.audit.ip_salt)

        tokens = [
            request_id_var.set(request_id),
            client_ip_hash_var.set(ip_hash),
            request_route_var.set((method, path)),
            user_id_var.set(None),
        ]
        recorder_token = bind_recorder(self.state.audit)
        status_holder = {"code": 500, "started": False}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["code"] = int(message["status"])
                status_holder["started"] = True
                headers = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in headers}
                extra: list[tuple[bytes, bytes]] = list(_BASE_SECURITY_HEADERS)
                if path.startswith(_DOCS_PATHS):
                    pass
                elif path.startswith("/api/") or path in {"/healthz", "/readyz"}:
                    extra.append(_API_CSP)
                else:
                    extra.append(_SPA_CSP)
                if path.startswith("/api/"):
                    extra.append(_NO_STORE)
                if settings.is_production:
                    extra.append(_HSTS)
                extra.append((b"x-request-id", request_id.encode()))
                headers.extend((k, v) for k, v in extra if k not in existing)
                message["headers"] = headers
            await send(message)

        try:
            if method != "OPTIONS" and settings.rate_limit_enabled and ip_hash:
                allowed, retry = self.state.ip_limiter.hit(ip_hash)
                if not allowed:
                    audit_events.audit(
                        audit_events.RATE_LIMITED, status_code=429, detail={"scope": "ip"}
                    )
                    await _send_json(
                        send_wrapper,
                        429,
                        {"detail": "Too many requests. Please slow down."},
                        {"retry-after": str(retry)},
                    )
                    return

            limit = (
                settings.max_upload_body_bytes
                if path in UPLOAD_PATHS
                else settings.max_request_body_bytes
            )
            declared = _header(scope, b"content-length")
            if declared is not None and declared.isdigit() and int(declared) > limit:
                audit_events.audit(
                    audit_events.REQUEST_TOO_LARGE,
                    status_code=413,
                    detail={"declared_bytes": declared},
                )
                await _send_json(send_wrapper, 413, {"detail": "Request body too large."})
                return

            received = 0

            async def limited_receive() -> Message:
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > limit:
                        audit_events.audit(
                            audit_events.REQUEST_TOO_LARGE,
                            status_code=413,
                            detail={"streamed_bytes": received},
                        )
                        raise HTTPException(
                            status_code=413,
                            detail="Request body too large.",
                        )
                return message

            try:
                await self.app(scope, limited_receive, send_wrapper)
            except HTTPException as exc:
                if status_holder["started"]:
                    raise
                await _send_json(
                    send_wrapper, exc.status_code, {"detail": exc.detail}, exc.headers or {}
                )
        finally:
            code = status_holder["code"]
            authed_user = (scope.get("state") or {}).get("user_id")
            if code == 403:
                audit_events.audit(
                    audit_events.AUTHZ_FORBIDDEN, status_code=403, user_id=authed_user
                )
            access_logger.info(
                "%s %s %s",
                method,
                path,
                code,
                extra={
                    "http_method": method,
                    "path": path,
                    "status": code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    "ip_hash": ip_hash,
                    "user_id": authed_user,
                },
            )
            recorder_token.var.reset(recorder_token)
            for token in reversed(tokens):
                token.var.reset(token)


async def _send_json(
    send: Send,
    status_code: int,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> None:
    body = json.dumps(payload).encode()
    raw_headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
    ]
    for k, v in (headers or {}).items():
        raw_headers.append((k.lower().encode(), v.encode()))
    await send({"type": "http.response.start", "status": status_code, "headers": raw_headers})
    await send({"type": "http.response.body", "body": body})
