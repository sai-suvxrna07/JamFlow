from __future__ import annotations

import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from musico_api.config import Settings
from musico_api.observability import redact

ProviderKey = Literal["openai", "gemini", "lyria", "elevenlabs"]

MAX_PROVIDER_RESPONSE_BYTES = 512 * 1024  # 512 KiB cap on outbound LLM JSON responses
MAX_MUSIC_RESPONSE_BYTES = 12 * 1024 * 1024  # 12 MiB cap on outbound stereo audio payloads

_SENSITIVE_KEY_PARAM_RE = re.compile(r"([?&]key=)[^&\s'\"]+", re.IGNORECASE)
_AUTH_HEADER_RE = re.compile(
    r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?)(?:(?:bearer|basic|token)\s+)?[^\s\"',;]+"
)
_PROVIDER_KEY_HEADER_RE = re.compile(
    r"(?i)((?:x-goog-api-key|xi-api-key)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]+"
)
_BEARER_RE = re.compile(r"(Bearer\s+)[^\s\"',;]+", re.IGNORECASE)
_SK_KEY_RE = re.compile(r"\b(sk[-_][A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{12,})\b")

_STATUS_HINTS: dict[int, str] = {
    400: "bad request",
    401: "invalid API key",
    403: "forbidden / API disabled",
    404: "model not found",
    429: "rate limited / quota exceeded",
    500: "provider server error",
    502: "provider gateway error",
    503: "provider unavailable",
}


def sanitize_error_text(text: str) -> str:
    """Scrub API keys, Bearer tokens, provider key headers, and JWTs using shared redact()."""
    cleaned = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", text)
    cleaned = _PROVIDER_KEY_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = redact(cleaned)
    cleaned = _SENSITIVE_KEY_PARAM_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _SK_KEY_RE.sub("[REDACTED]", cleaned)
    return cleaned


class _BoundedByteStream(httpx.SyncByteStream):
    """Wrap an httpx response stream to abort immediately if it exceeds max_bytes."""

    def __init__(self, stream: httpx.SyncByteStream, max_bytes: int) -> None:
        self._stream = stream
        self._max_bytes = max_bytes

    def __iter__(self) -> Iterator[bytes]:
        total = 0
        for chunk in self._stream:
            total += len(chunk)
            if total > self._max_bytes:
                self.close()
                raise RuntimeError("Upstream AI provider response exceeded size limit.")
            yield chunk

    def close(self) -> None:
        self._stream.close()


class _BoundedHTTPTransport(httpx.HTTPTransport):
    """HTTPTransport enforcing a hard byte cap on every upstream response body."""

    def __init__(self, *, max_bytes: int = MAX_PROVIDER_RESPONSE_BYTES, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._max_bytes = max_bytes

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        raw_cl = response.headers.get("content-length")
        if raw_cl and raw_cl.isdigit() and int(raw_cl) > self._max_bytes:
            response.close()
            raise RuntimeError("Upstream AI provider response exceeded size limit.")
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers,
            stream=_BoundedByteStream(response.stream, self._max_bytes),
            extensions=response.extensions,
        )


def build_provider_timeout(timeout_s: float, *, max_timeout_s: float = 30.0) -> httpx.Timeout:
    bounded = max(1.0, min(float(timeout_s), float(max_timeout_s)))
    return httpx.Timeout(bounded, connect=min(bounded, 5.0))


def build_provider_client(
    timeout_s: float,
    *,
    max_bytes: int = MAX_PROVIDER_RESPONSE_BYTES,
    max_timeout_s: float = 30.0,
) -> httpx.Client:
    """Create a hardened httpx.Client with strict timeouts, no redirects, and body size cap."""
    return httpx.Client(
        timeout=build_provider_timeout(timeout_s, max_timeout_s=max_timeout_s),
        follow_redirects=False,
        transport=_BoundedHTTPTransport(max_bytes=max_bytes),
    )


def read_bounded_bytes(
    resp: httpx.Response,
    *,
    max_bytes: int = MAX_MUSIC_RESPONSE_BYTES,
) -> bytes:
    """Validate upstream binary response size before returning raw bytes (covers mocks too)."""
    headers = getattr(resp, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        raw_cl = headers.get("content-length")
        if isinstance(raw_cl, str) and raw_cl.isdigit() and int(raw_cl) > max_bytes:
            raise RuntimeError("Upstream AI provider response exceeded size limit.")

    content = getattr(resp, "content", None)
    if not isinstance(content, (bytes, bytearray)):
        raise RuntimeError("Upstream AI provider returned non-binary audio payload.")
    if len(content) > max_bytes:
        raise RuntimeError("Upstream AI provider response exceeded size limit.")
    return bytes(content)


def read_bounded_json(
    resp: httpx.Response,
    *,
    max_bytes: int = MAX_PROVIDER_RESPONSE_BYTES,
) -> dict[str, Any]:
    """Validate upstream response size before decoding JSON (also covers mocked responses)."""
    headers = getattr(resp, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        raw_cl = headers.get("content-length")
        if isinstance(raw_cl, str) and raw_cl.isdigit() and int(raw_cl) > max_bytes:
            raise RuntimeError("Upstream AI provider response exceeded size limit.")

    content = getattr(resp, "content", None)
    if isinstance(content, (bytes, bytearray)) and len(content) > max_bytes:
        raise RuntimeError("Upstream AI provider response exceeded size limit.")

    data = resp.json()
    if not isinstance(data, dict):
        raise RuntimeError("Upstream AI provider returned non-object JSON payload.")
    return data


def short_provider_name(provider_name: str) -> str:
    head = provider_name.split(":", 1)[0].strip().lower()
    return head or "provider"


def extract_model_name(provider_name: str) -> str | None:
    if ":" not in provider_name:
        return None
    _, model = provider_name.split(":", 1)
    model = model.strip()
    return model or None


def summarize_provider_error(provider_name: str, exc: Exception) -> str:
    """Return a concise, user-safe failure reason that never leaks keys or URLs."""
    label = short_provider_name(provider_name)
    root: BaseException = exc.__cause__ if exc.__cause__ is not None else exc

    if isinstance(root, httpx.HTTPStatusError):
        code = root.response.status_code
        hint = _STATUS_HINTS.get(code)
        return f"{label}: HTTP {code} ({hint})" if hint else f"{label}: HTTP {code}"

    if isinstance(root, httpx.TimeoutException):
        return f"{label}: timeout"

    if isinstance(root, httpx.RequestError):
        return f"{label}: network error"

    if isinstance(exc, ValueError):
        return f"{label}: invalid JSON output"

    # Check if an HTTP status code is embedded in a RuntimeError string (e.g. from test doubles)
    text = sanitize_error_text(str(exc))
    code_match = re.search(r"\b(400|401|403|404|429|500|502|503|504)\b", text)
    if code_match:
        code = int(code_match.group(1))
        hint = _STATUS_HINTS.get(code)
        return f"{label}: HTTP {code} ({hint})" if hint else f"{label}: HTTP {code}"

    if "timeout" in text.lower() or "timed out" in text.lower():
        return f"{label}: timeout"

    return f"{label}: request failed"


@dataclass
class ProviderObservedStatus:
    last_ok: bool | None = None
    last_latency_ms: int | None = None
    last_error: str | None = None
    last_checked_at: str | None = None


@dataclass
class ProviderPingResult:
    provider: ProviderKey
    configured: bool
    ok: bool
    model: str
    latency_ms: int
    error: str | None = None


_PROVIDER_KEYS: tuple[ProviderKey, ...] = ("openai", "gemini", "lyria", "elevenlabs")


class ProviderHealthStore:
    """In-memory per-app store of the last observed AI provider status."""

    def __init__(self) -> None:
        self._observed: dict[ProviderKey, ProviderObservedStatus] = {
            k: ProviderObservedStatus() for k in _PROVIDER_KEYS
        }

    def record(
        self,
        provider_name: str,
        *,
        ok: bool,
        latency_ms: int | None = None,
        error: str | None = None,
    ) -> None:
        key = short_provider_name(provider_name)
        if key not in self._observed:
            return
        typed_key: ProviderKey = key  # type: ignore[assignment]
        self._observed[typed_key] = ProviderObservedStatus(
            last_ok=ok,
            last_latency_ms=latency_ms,
            last_error=sanitize_error_text(error) if error else None,
            last_checked_at=datetime.now(UTC).isoformat(),
        )

    def get(self, key: ProviderKey) -> ProviderObservedStatus:
        return self._observed[key]


def ping_provider(key: ProviderKey, cfg: Settings) -> ProviderPingResult:
    """Send a minimal-token or zero-cost metadata check to an AI provider (on-demand only)."""
    timeout_s = min(cfg.external_request_timeout_s, 10.0)
    if key == "openai":
        model = cfg.openai_model
        if not cfg.openai_api_key:
            return ProviderPingResult(
                provider="openai",
                configured=False,
                ok=False,
                model=model,
                latency_ms=0,
                error="OPENAI_API_KEY is not configured.",
            )
        start_ns = time.monotonic_ns()
        try:
            with build_provider_client(timeout_s) as client:
                resp = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": "Reply OK"}],
                        "max_tokens": 8,
                        "temperature": 0,
                    },
                )
                resp.raise_for_status()
                data = read_bounded_json(resp)
                _ = data["choices"][0]["message"]["content"]
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return ProviderPingResult(
                provider="openai",
                configured=True,
                ok=True,
                model=model,
                latency_ms=elapsed_ms,
                error=None,
            )
        except Exception as exc:
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return ProviderPingResult(
                provider="openai",
                configured=True,
                ok=False,
                model=model,
                latency_ms=elapsed_ms,
                error=summarize_provider_error("openai", exc),
            )

    if key == "lyria":
        model = cfg.lyria_model
        if not cfg.lyria_api_key:
            return ProviderPingResult(
                provider="lyria",
                configured=False,
                ok=False,
                model=model,
                latency_ms=0,
                error="LYRIA_API_KEY is not configured.",
            )
        # Zero-cost model metadata lookup (never calls paid Lyria audio generation).
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}"
        start_ns = time.monotonic_ns()
        try:
            with build_provider_client(timeout_s) as client:
                resp = client.get(
                    url,
                    headers={"x-goog-api-key": cfg.lyria_api_key},
                )
                resp.raise_for_status()
                data = read_bounded_json(resp)
                if not data.get("name"):
                    raise ValueError("Missing model name in Lyria metadata response.")
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return ProviderPingResult(
                provider="lyria",
                configured=True,
                ok=True,
                model=model,
                latency_ms=elapsed_ms,
                error=None,
            )
        except Exception as exc:
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return ProviderPingResult(
                provider="lyria",
                configured=True,
                ok=False,
                model=model,
                latency_ms=elapsed_ms,
                error=summarize_provider_error("lyria", exc),
            )

    if key == "elevenlabs":
        model = cfg.elevenlabs_music_model
        if not cfg.elevenlabs_api_key:
            return ProviderPingResult(
                provider="elevenlabs",
                configured=False,
                ok=False,
                model=model,
                latency_ms=0,
                error="ELEVENLABS_API_KEY is not configured.",
            )
        # Zero-cost account auth check (never calls paid /v1/music compose).
        url = "https://api.elevenlabs.io/v1/user"
        start_ns = time.monotonic_ns()
        try:
            with build_provider_client(timeout_s) as client:
                resp = client.get(
                    url,
                    headers={"xi-api-key": cfg.elevenlabs_api_key},
                )
                resp.raise_for_status()
                _ = read_bounded_json(resp)
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return ProviderPingResult(
                provider="elevenlabs",
                configured=True,
                ok=True,
                model=model,
                latency_ms=elapsed_ms,
                error=None,
            )
        except Exception as exc:
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return ProviderPingResult(
                provider="elevenlabs",
                configured=True,
                ok=False,
                model=model,
                latency_ms=elapsed_ms,
                error=summarize_provider_error("elevenlabs", exc),
            )

    # key == "gemini"
    model = cfg.gemini_model
    if not cfg.gemini_api_key:
        return ProviderPingResult(
            provider="gemini",
            configured=False,
            ok=False,
            model=model,
            latency_ms=0,
            error="GEMINI_API_KEY is not configured.",
        )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    start_ns = time.monotonic_ns()
    try:
        with build_provider_client(timeout_s) as client:
            resp = client.post(
                url,
                params={"key": cfg.gemini_api_key},
                json={
                    "contents": [{"parts": [{"text": "Reply OK"}]}],
                    "generationConfig": {"maxOutputTokens": 8, "temperature": 0},
                },
            )
            resp.raise_for_status()
            data = read_bounded_json(resp)
            _ = data["candidates"][0]["content"]["parts"][0]["text"]
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        return ProviderPingResult(
            provider="gemini",
            configured=True,
            ok=True,
            model=model,
            latency_ms=elapsed_ms,
            error=None,
        )
    except Exception as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        return ProviderPingResult(
            provider="gemini",
            configured=True,
            ok=False,
            model=model,
            latency_ms=elapsed_ms,
            error=summarize_provider_error("gemini", exc),
        )
