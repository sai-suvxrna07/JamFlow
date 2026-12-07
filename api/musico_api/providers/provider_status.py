from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from musico_api.config import Settings
from musico_api.observability import redact
from musico_api.providers.api_secrets import (
    ApiKeyShape,
    build_openai_headers,
    inspect_api_key_shape,
    sanitize_api_secret,
)

logger = logging.getLogger(__name__)

OPENAI_API_BASE = "https://api.openai.com/v1"
OPENAI_DEFAULT_FALLBACK_MODELS: tuple[str, ...] = ("gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini")

FailureKind = Literal[
    "bad_key",
    "no_model_access",
    "quota",
    "malformed_request",
    "malformed_key",
    "protocol_error",
    "connection_error",
    "timeout",
    "not_configured",
    "invalid_response",
    "request_failed",
]

ProviderKey = Literal["openai", "gemini", "lyria", "elevenlabs", "suno"]

MAX_PROVIDER_RESPONSE_BYTES = 512 * 1024  # 512 KiB cap on outbound LLM JSON responses
MAX_MUSIC_RESPONSE_BYTES = 12 * 1024 * 1024  # 12 MiB cap on outbound stereo audio payloads
MAX_ERROR_BODY_BYTES = 16 * 1024  # 16 KiB cap when inspecting error response bodies
MAX_LLM_OUTPUT_TOKENS = 8192  # Hard upper cap on outbound LLM output token budgets
MAX_ERROR_CODE_CHARS = 64
MAX_ERROR_MESSAGE_CHARS = 180

_SENSITIVE_KEY_PARAM_RE = re.compile(r"([?&]key=)[^&\s'\"]+", re.IGNORECASE)
_AUTH_HEADER_RE = re.compile(
    r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?)(?:(?:bearer|basic|token)\s+)?[^\s\"',;]+"
)
_PROVIDER_KEY_HEADER_RE = re.compile(
    r"(?i)((?:x-goog-api-key|xi-api-key)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]+"
)
_BEARER_RE = re.compile(r"(Bearer\s+)[^\s\"',;]+", re.IGNORECASE)
_SK_KEY_RE = re.compile(r"\b(sk[-_][A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{12,})\b")
_URL_RE = re.compile(r"https?://[^\s'\"]+", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_GEMINI_V3_PLUS_RE = re.compile(r"^gemini-[3-9]")
_GEMINI_V3_MINIMAL_THINKING_RE = re.compile(r"^gemini-3(?:\.[0156])?-flash(?:-lite)?(?:$|[-.])")
_GEMINI_V25_RE = re.compile(r"^gemini-2\.5(?:$|[-.])")
_SAFE_REASON_TOKEN_RE = re.compile(r"^[A-Z0-9_]{1,48}$")


class ProviderOutputError(ValueError):
    """Structured provider output failure carrying safe finish-reason or parse-error metadata."""

    def __init__(
        self,
        message: str,
        *,
        error_kind: str,
        finish_reason: str | None = None,
        parse_error_type: str | None = None,
        detail: str | None = None,
        max_output_tokens: int | None = None,
        reasoning_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> None:
        super().__init__(message)
        self.error_kind = error_kind
        self.finish_reason = finish_reason
        self.parse_error_type = parse_error_type
        self.detail = detail
        self.max_output_tokens = max_output_tokens
        self.reasoning_tokens = reasoning_tokens
        self.completion_tokens = completion_tokens


_STATUS_HINTS: dict[int, str] = {
    400: "Bad request; verify the configured model ID and request parameters.",
    401: "API key is invalid or revoked; verify the configured key.",
    403: "API key invalid, lacks access, or API/billing is disabled for this project.",
    404: "Configured model ID is wrong, retired, or not enabled for this API key.",
    429: "Quota or rate limit exceeded; check billing and usage limits.",
    500: "Upstream provider server error; retry shortly.",
    502: "Upstream provider gateway error; retry shortly.",
    503: "Upstream provider temporarily unavailable; retry shortly.",
    504: "Upstream provider gateway timeout; retry shortly.",
}

_TIMEOUT_HINT = "Request timed out; check provider status or network connectivity and retry."
_CONNECTION_HINT = (
    "Could not connect to the provider endpoint; check network, DNS, or TLS connectivity."
)
_PROTOCOL_HINT = (
    "Invalid HTTP request or header format; check the API key for stray whitespace or characters."
)
_REQUEST_ERROR_HINT = "Network or protocol error communicating with the provider; retry shortly."


def sanitize_error_text(text: str, *, secrets: Iterable[str | None] = ()) -> str:
    """Scrub API keys, Bearer tokens, provider key headers, and JWTs using shared redact()."""
    cleaned = text
    for secret in secrets:
        if not secret:
            continue
        for variant in (secret, secret.strip()):
            if len(variant) >= 6 and variant in cleaned:
                cleaned = cleaned.replace(variant, "[REDACTED]")
    cleaned = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _PROVIDER_KEY_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = redact(cleaned)
    cleaned = _SENSITIVE_KEY_PARAM_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _SK_KEY_RE.sub("[REDACTED]", cleaned)
    return cleaned


def _clean_field(
    value: object,
    *,
    max_len: int,
    secrets: Iterable[str | None] = (),
    strip_urls: bool = False,
) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    cleaned = sanitize_error_text(raw, secrets=secrets)
    if strip_urls:
        cleaned = _URL_RE.sub("[URL]", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def _openai_reasoning_effort(model_lower: str) -> str | None:
    """Pick a Chat Completions reasoning_effort compatible with the model family.

    - gpt-6-luna supports `none` (required for predictable cheap JSON / pings).
    - gpt-6.2-sol / astra / terra reject `none` **and** `minimal`; use `low`.
      Docs: https://developers.openai.com/api/docs/models/gpt-6.2-sol
      (OpenAI migration guide: when migrating from none/minimal, use low.)
    - Legacy gpt-4o / gpt-4.1 do not take reasoning_effort.
    """
    if not model_lower.startswith(("gpt-6", "gpt-5")):
        return None
    # Flagship / balanced reasoning models reject reasoning_effort=none|minimal.
    if any(tag in model_lower for tag in ("-sol", "-astra", "-terra")):
        return "low"
    return "none"


def is_openai_unsupported_parameter_error(exc: Exception) -> bool:
    """True when OpenAI rejected a request parameter (e.g. reasoning_effort=minimal)."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return False
    if int(exc.response.status_code) != 400:
        return False
    detail = describe_provider_error("openai", exc)
    msg = (detail.error_message or "").lower()
    code = (detail.error_code or "").lower()
    err_type = (detail.error_type or "").lower()
    blob = f"{msg} {code} {err_type}"
    markers = (
        "reasoning_effort",
        "unsupported",
        "invalid_value",
        "invalid parameter",
        "unknown parameter",
        "not supported",
        "does not support",
    )
    return any(m in blob for m in markers)


def adjust_openai_payload_after_param_error(
    payload: dict[str, Any],
    exc: Exception,
) -> dict[str, Any] | None:
    """Return a safer payload variant, or None if no adjustment applies."""
    detail = describe_provider_error("openai", exc)
    msg = (detail.error_message or "").lower()
    adjusted = dict(payload)
    effort = adjusted.get("reasoning_effort")
    if isinstance(effort, str):
        effort_l = effort.strip().lower()
        # Sol/Astra reject none/minimal — bump to low.
        if effort_l in {"none", "minimal"} or "reasoning_effort" in msg:
            if effort_l in {"none", "minimal"}:
                adjusted["reasoning_effort"] = "low"
                return adjusted
            # Unknown/unsupported effort value — drop the field and retry once.
            adjusted.pop("reasoning_effort", None)
            return adjusted
    if "temperature" in msg and "temperature" in adjusted:
        adjusted.pop("temperature", None)
        return adjusted
    if "max_completion_tokens" in msg or "max_tokens" in msg:
        # Shrink to a conservative budget if the model rejected the cap.
        current = int(adjusted.get("max_completion_tokens") or 1024)
        adjusted["max_completion_tokens"] = max(256, min(current, 2048))
        return adjusted
    return None


def format_empty_content_detail(
    *,
    finish_reason: str | None,
    reasoning_tokens: int | None,
    completion_tokens: int | None,
    max_output_tokens: int | None,
    refusal: bool = False,
) -> str:
    """Build a compact, user-safe empty-content diagnostic fragment."""
    parts: list[str] = []
    if refusal:
        parts.append("refusal")
    if finish_reason:
        parts.append(f"finish_reason={_normalize_safe_reason_token(finish_reason)}")
    if reasoning_tokens is not None and max_output_tokens is not None and max_output_tokens > 0:
        parts.append(f"reasoning_tokens={int(reasoning_tokens)}/{int(max_output_tokens)}")
    elif reasoning_tokens is not None:
        parts.append(f"reasoning_tokens={int(reasoning_tokens)}")
    if completion_tokens is not None and max_output_tokens is not None:
        parts.append(f"completion_tokens={int(completion_tokens)}/{int(max_output_tokens)}")
    elif completion_tokens is not None:
        parts.append(f"completion_tokens={int(completion_tokens)}")
    return ", ".join(parts)


def build_openai_chat_payload(
    model: str,
    *,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float | None = None,
    response_format: dict[str, Any] | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    """Build a Chat Completions body compatible with both GPT-6+ and legacy GPT-4o models.

    Always uses ``max_completion_tokens`` (``max_tokens`` is deprecated and incompatible
    with o-series / GPT-5+ reasoning models per OpenAI Chat Completions docs).
    """
    model_lower = model.strip().lower()
    bounded_tokens = max(1, min(int(max_tokens), MAX_LLM_OUTPUT_TOKENS))
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": bounded_tokens,
    }
    if response_format is not None:
        payload["response_format"] = response_format
    effort = (
        reasoning_effort if reasoning_effort is not None else _openai_reasoning_effort(model_lower)
    )
    # Legacy gpt-4.x reject reasoning_effort even if a caller forces "minimal"/"low".
    supports_reasoning_effort = model_lower.startswith(("gpt-6", "gpt-5", "o1", "o3", "o4"))
    if effort is not None and supports_reasoning_effort:
        payload["reasoning_effort"] = effort
    elif (
        not supports_reasoning_effort
        and not model_lower.startswith(("o1", "o3", "o4"))
        and temperature is not None
    ):
        payload["temperature"] = temperature
    return payload


def _normalize_safe_reason_token(raw: object, default: str = "UNKNOWN") -> str:
    if not isinstance(raw, str):
        return default
    token = raw.strip().upper()
    if _SAFE_REASON_TOKEN_RE.match(token):
        return token
    return default


def _build_gemini_thinking_config(
    model_lower: str,
    *,
    prefer_minimal: bool = False,
) -> dict[str, Any] | None:
    """Return a minimal thinkingConfig for thinking-capable Gemini models.

    Gemini counts thinking tokens against maxOutputTokens, so default dynamic thinking
    can truncate structured JSON output. Gemini 3.x/4.x use thinkingLevel, Gemini 2.5
    uses thinkingBudget (rejecting thinkingLevel), and older 1.5/2.0 models reject
    thinkingConfig altogether. Beat/fill passes prefer_minimal=True to keep budget for JSON.
    """
    if _GEMINI_V3_MINIMAL_THINKING_RE.match(model_lower):
        return {"thinkingLevel": "MINIMAL"}
    if _GEMINI_V3_PLUS_RE.match(model_lower):
        return {"thinkingLevel": "MINIMAL" if prefer_minimal else "LOW"}
    if _GEMINI_V25_RE.match(model_lower):
        if prefer_minimal:
            return {"thinkingBudget": 0}
        if "-pro" in model_lower:
            return {"thinkingBudget": 128}
        return {"thinkingBudget": 0}
    return None


def build_gemini_generation_config(
    model: str,
    *,
    max_output_tokens: int,
    temperature: float | None = None,
    response_mime_type: str | None = None,
    prefer_minimal_thinking: bool = False,
) -> dict[str, Any]:
    """Build a Gemini generationConfig compatible with Gemini 3.x/4.x and legacy 2.x models."""
    model_lower = model.strip().lower().removeprefix("models/")
    bounded_tokens = max(1, min(int(max_output_tokens), MAX_LLM_OUTPUT_TOKENS))
    config: dict[str, Any] = {"maxOutputTokens": bounded_tokens}
    if response_mime_type is not None:
        config["responseMimeType"] = response_mime_type
    thinking_cfg = _build_gemini_thinking_config(
        model_lower, prefer_minimal=prefer_minimal_thinking
    )
    if thinking_cfg is not None:
        config["thinkingConfig"] = thinking_cfg
    # Gemini 3.x+ deprecates temperature/top_p/top_k and can reject them with 400 INVALID_ARGUMENT.
    if temperature is not None and not _GEMINI_V3_PLUS_RE.match(model_lower):
        config["temperature"] = temperature
    return config


def extract_gemini_response_text(
    data: dict[str, Any],
    *,
    require_complete: bool = True,
) -> str:
    """Extract non-thought text from a Gemini generateContent payload with safe diagnostics."""
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        prompt_feedback = data.get("promptFeedback")
        block_reason = (
            prompt_feedback.get("blockReason") if isinstance(prompt_feedback, dict) else None
        )
        if isinstance(block_reason, str) and block_reason.strip():
            safe_reason = _normalize_safe_reason_token(block_reason, default="BLOCKED")
            raise ProviderOutputError(
                f"Gemini blocked request (blockReason={safe_reason}).",
                error_kind="blocked",
                finish_reason=safe_reason,
            )
        raise ProviderOutputError(
            "Gemini returned empty candidates.",
            error_kind="empty_candidates",
            finish_reason="EMPTY_CANDIDATES",
        )

    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise ProviderOutputError(
            "Gemini returned malformed candidate.",
            error_kind="empty_candidates",
            finish_reason="EMPTY_CANDIDATES",
        )

    raw_finish = candidate.get("finishReason")
    finish_reason = (
        _normalize_safe_reason_token(raw_finish)
        if isinstance(raw_finish, str) and raw_finish.strip()
        else None
    )

    content = candidate.get("content")
    parts = content.get("parts") if isinstance(content, dict) else None
    text_chunks: list[str] = []
    saw_thought_part = False
    if isinstance(parts, list):
        for part in parts:
            if not isinstance(part, dict):
                continue
            if part.get("thought") is True:
                saw_thought_part = True
                continue
            part_text = part.get("text")
            if isinstance(part_text, str) and part_text:
                text_chunks.append(part_text)

    combined = "".join(text_chunks)

    usage_meta = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
    thoughts_tokens = (
        int(usage_meta.get("thoughtsTokenCount") or 0) if isinstance(usage_meta, dict) else 0
    )
    candidates_tokens = (
        int(usage_meta.get("candidatesTokenCount") or 0) if isinstance(usage_meta, dict) else 0
    )

    if require_complete and finish_reason == "MAX_TOKENS":
        raise ProviderOutputError(
            "Gemini output truncated at maxOutputTokens (finishReason=MAX_TOKENS).",
            error_kind="truncated",
            finish_reason="MAX_TOKENS",
            reasoning_tokens=thoughts_tokens or None,
            completion_tokens=candidates_tokens or None,
        )

    if not combined.strip():
        if finish_reason == "MAX_TOKENS":
            raise ProviderOutputError(
                "Gemini output empty/truncated at maxOutputTokens (finishReason=MAX_TOKENS).",
                error_kind="truncated",
                finish_reason="MAX_TOKENS",
                reasoning_tokens=thoughts_tokens or None,
                completion_tokens=candidates_tokens or None,
            )
        if finish_reason is not None and finish_reason not in {"STOP", "FINISH_REASON_UNSPECIFIED"}:
            raise ProviderOutputError(
                f"Gemini stopped without text (finishReason={finish_reason}).",
                error_kind="finish_reason",
                finish_reason=finish_reason,
            )
        fallback_reason = "THOUGHT_ONLY" if saw_thought_part else "NO_TEXT"
        raise ProviderOutputError(
            f"Gemini candidate contained no text part ({fallback_reason}).",
            error_kind="no_text_part",
            finish_reason=fallback_reason,
        )

    if (
        require_complete
        and finish_reason is not None
        and finish_reason
        not in {
            "STOP",
            "FINISH_REASON_UNSPECIFIED",
        }
    ):
        raise ProviderOutputError(
            f"Gemini response ended early (finishReason={finish_reason}).",
            error_kind="finish_reason",
            finish_reason=finish_reason,
        )

    return combined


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


def build_provider_timeout(
    timeout_s: float,
    *,
    max_timeout_s: float = 60.0,
    connect_s: float = 5.0,
    write_s: float = 15.0,
    pool_s: float = 5.0,
) -> httpx.Timeout:
    """Build per-stage httpx timeouts (connect / write / pool / read).

    ``timeout_s`` is the **read** budget (waiting for first byte and subsequent
    body chunks). Connect stays short so DNS/TLS failures fail fast; write covers
    uploading the JSON request body.
    """
    read = max(1.0, min(float(timeout_s), float(max_timeout_s)))
    connect = max(0.5, min(float(connect_s), read))
    write = max(1.0, min(float(write_s), max(read, float(write_s))))
    write = min(write, float(max_timeout_s))
    pool = max(0.5, min(float(pool_s), read))
    return httpx.Timeout(connect=connect, read=read, write=write, pool=pool)


def build_provider_client(
    timeout_s: float,
    *,
    max_bytes: int = MAX_PROVIDER_RESPONSE_BYTES,
    max_timeout_s: float = 60.0,
    connect_s: float = 5.0,
    write_s: float = 15.0,
    pool_s: float = 5.0,
) -> httpx.Client:
    """Create a hardened httpx.Client with per-stage timeouts, no redirects, and body size cap."""
    return httpx.Client(
        timeout=build_provider_timeout(
            timeout_s,
            max_timeout_s=max_timeout_s,
            connect_s=connect_s,
            write_s=write_s,
            pool_s=pool_s,
        ),
        follow_redirects=False,
        transport=_BoundedHTTPTransport(max_bytes=max_bytes),
    )


def timeout_stage_name(exc: BaseException) -> str:
    """Map an httpx timeout exception to a short stage label for diagnostics."""
    if isinstance(exc, httpx.ConnectTimeout):
        return "connect"
    if isinstance(exc, httpx.WriteTimeout):
        return "write"
    if isinstance(exc, httpx.PoolTimeout):
        return "pool"
    if isinstance(exc, httpx.ReadTimeout):
        return "read"
    if isinstance(exc, httpx.TimeoutException):
        name = type(exc).__name__.lower()
        if "connect" in name:
            return "connect"
        if "write" in name:
            return "write"
        if "pool" in name:
            return "pool"
        if "read" in name:
            return "read"
        return "request"
    return "request"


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


@dataclass(frozen=True)
class ProviderErrorDetail:
    summary: str
    http_status: int | None = None
    error_type: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    hint: str | None = None
    timeout_stage: str | None = None
    timeout_budget_s: float | None = None


def _iter_exception_chain(exc: BaseException) -> list[BaseException]:
    """Walk exc -> __cause__/__context__ without losing outer httpx exception classes."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        cur = cur.__cause__ if cur.__cause__ is not None else cur.__context__
    return chain


def _extract_http_error_fields(
    response: httpx.Response,
    *,
    secrets: Iterable[str | None] = (),
) -> tuple[str | None, str | None, str | None]:
    """Safely extract (error_type, error_code, error_message) from a bounded HTTP error body."""
    try:
        raw_bytes = response.content
    except Exception:
        return None, None, None

    if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
        return None, None, None

    bounded_bytes = bytes(raw_bytes[:MAX_ERROR_BODY_BYTES])
    raw_text = bounded_bytes.decode("utf-8", errors="replace").strip()
    if not raw_text:
        return None, None, None

    parsed: Any = None
    if len(raw_bytes) <= MAX_ERROR_BODY_BYTES:
        try:
            parsed = json.loads(raw_text)
        except Exception:
            parsed = None

    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
        parsed = parsed[0]

    err_type: object = None
    err_code: object = None
    err_msg: object = None

    if isinstance(parsed, dict):
        err_obj = parsed.get("error")
        detail_obj = parsed.get("detail")
        if isinstance(err_obj, dict):
            err_type = err_obj.get("type") or err_obj.get("status")
            raw_code = err_obj.get("code")
            if isinstance(raw_code, str) and raw_code.strip():
                err_code = raw_code
            elif isinstance(raw_code, int) and raw_code != response.status_code:
                err_code = str(raw_code)
            err_msg = err_obj.get("message")
        elif isinstance(err_obj, str):
            err_msg = err_obj
        elif isinstance(detail_obj, dict):
            err_type = detail_obj.get("type") or detail_obj.get("status")
            raw_code = detail_obj.get("code") or detail_obj.get("status")
            if raw_code and raw_code != err_type:
                err_code = raw_code
            err_msg = detail_obj.get("message")
        elif isinstance(detail_obj, str):
            err_msg = detail_obj
        else:
            err_type = parsed.get("type") or parsed.get("status")
            err_code = parsed.get("code")
            err_msg = parsed.get("message")
    else:
        lower = raw_text.lstrip().lower()
        if not lower.startswith(("<!doctype", "<html", "<?xml")):
            err_msg = raw_text

    clean_type = _clean_field(err_type, max_len=MAX_ERROR_CODE_CHARS, secrets=secrets)
    clean_code = _clean_field(err_code, max_len=MAX_ERROR_CODE_CHARS, secrets=secrets)
    if clean_code and clean_type and clean_code.lower() == clean_type.lower():
        clean_code = None
    clean_msg = _clean_field(
        err_msg,
        max_len=MAX_ERROR_MESSAGE_CHARS,
        secrets=secrets,
        strip_urls=True,
    )
    return clean_type, clean_code, clean_msg


def _format_tag(error_type: str | None, error_code: str | None) -> str:
    parts = [p for p in (error_type, error_code) if p]
    return f" [{' / '.join(parts)}]" if parts else ""


def describe_provider_error(
    provider_name: str,
    exc: Exception,
    *,
    secrets: Iterable[str | None] = (),
    timeout_budget_s: float | None = None,
    timeout_stage: str | None = None,
) -> ProviderErrorDetail:
    """Return structured, user-safe failure diagnostics that never leak keys or URLs."""
    label = short_provider_name(provider_name)
    chain = _iter_exception_chain(exc)

    http_err = next((e for e in chain if isinstance(e, httpx.HTTPStatusError)), None)
    if http_err is not None:
        status_code = int(http_err.response.status_code)
        err_type, err_code, err_msg = _extract_http_error_fields(http_err.response, secrets=secrets)
        hint = _STATUS_HINTS.get(status_code)
        tag = _format_tag(err_type, err_code)
        parts = [f"{label}: HTTP {status_code}{tag}"]
        if err_msg:
            parts.append(err_msg)
        summary = " ".join(parts)
        if hint:
            summary = f"{summary} — {hint}"
        return ProviderErrorDetail(
            summary=summary,
            http_status=status_code,
            error_type=err_type,
            error_code=err_code,
            error_message=err_msg,
            hint=hint,
        )

    timeout_err = next((e for e in chain if isinstance(e, httpx.TimeoutException)), None)
    if timeout_err is not None:
        code = type(timeout_err).__name__
        stage = timeout_stage or timeout_stage_name(timeout_err)
        budget = timeout_budget_s
        if budget is None:
            # Best-effort parse from common httpx messages; prefer explicit budget.
            budget = None
        msg = _clean_field(
            str(timeout_err), max_len=MAX_ERROR_MESSAGE_CHARS, secrets=secrets, strip_urls=True
        )
        if budget is not None:
            summary = f"{label}: timed out after {budget:g}s at stage {stage} ({code})"
        else:
            summary = f"{label}: timed out at stage {stage} ({code})"
        if msg and "timed out" not in msg.lower():
            summary = f"{summary}: {msg}"
        stage_hint = {
            "connect": "Timed out before TCP/TLS connected; check network or DNS.",
            "write": "Timed out uploading the request body; retry shortly.",
            "pool": "Timed out waiting for a free HTTP connection; retry shortly.",
            "read": (
                "Timed out waiting for the model response (common with large "
                "max_completion_tokens / reasoning models). Retry, lower token budget, "
                "or use a faster OPENAI_BEAT_MODEL."
            ),
        }.get(stage, _TIMEOUT_HINT)
        summary = f"{summary} — {stage_hint}"
        return ProviderErrorDetail(
            summary=summary,
            http_status=None,
            error_type="timeout",
            error_code=code,
            error_message=msg,
            hint=stage_hint,
            timeout_stage=stage,
            timeout_budget_s=budget,
        )

    req_err = next((e for e in chain if isinstance(e, httpx.RequestError)), None)
    if req_err is not None:
        code = type(req_err).__name__
        msg = _clean_field(
            str(req_err), max_len=MAX_ERROR_MESSAGE_CHARS, secrets=secrets, strip_urls=True
        )
        if isinstance(req_err, httpx.LocalProtocolError):
            err_type = "protocol_error"
            category = "protocol error"
            hint = _PROTOCOL_HINT
        elif isinstance(req_err, (httpx.ConnectError, httpx.NetworkError, httpx.ProxyError)):
            err_type = "connection_error"
            category = "connection error"
            hint = _CONNECTION_HINT
        else:
            err_type = "request_error"
            category = "connection error"
            hint = _REQUEST_ERROR_HINT
        summary = f"{label}: {category} ({code})"
        if msg:
            summary = f"{summary}: {msg}"
        summary = f"{summary} — {hint}"
        return ProviderErrorDetail(
            summary=summary,
            http_status=None,
            error_type=err_type,
            error_code=code,
            error_message=msg,
            hint=hint,
        )

    unicode_err = next((e for e in chain if isinstance(e, UnicodeError)), None)
    if unicode_err is not None:
        hint = (
            "Non-ASCII characters in request headers; verify the API key has no stray characters."
        )
        code = type(unicode_err).__name__
        return ProviderErrorDetail(
            summary=f"{label}: invalid header encoding ({code}) — {hint}",
            http_status=None,
            error_type="invalid_header",
            error_code=code,
            error_message=None,
            hint=hint,
        )

    output_err = next((e for e in chain if isinstance(e, ProviderOutputError)), None)
    if output_err is not None:
        if output_err.error_kind == "truncated":
            reason = _normalize_safe_reason_token(output_err.finish_reason, default="MAX_TOKENS")
            hint = "Response hit maxOutputTokens before completing JSON."
            detail = output_err.detail
            if not detail:
                detail = format_empty_content_detail(
                    finish_reason=reason,
                    reasoning_tokens=output_err.reasoning_tokens,
                    completion_tokens=output_err.completion_tokens,
                    max_output_tokens=output_err.max_output_tokens,
                )
            suffix = f" ({detail})" if detail else ""
            return ProviderErrorDetail(
                summary=f"{label}: output truncated (finishReason={reason}){suffix} — {hint}",
                http_status=None,
                error_type="output_truncated",
                error_code=reason,
                error_message=detail or None,
                hint=hint,
            )
        if output_err.error_kind in {"empty_output", "refusal"}:
            default_reason = "EMPTY" if output_err.error_kind == "empty_output" else "REFUSAL"
            reason = _normalize_safe_reason_token(output_err.finish_reason, default=default_reason)
            detail = output_err.detail or format_empty_content_detail(
                finish_reason=output_err.finish_reason,
                reasoning_tokens=output_err.reasoning_tokens,
                completion_tokens=output_err.completion_tokens,
                max_output_tokens=output_err.max_output_tokens,
                refusal=output_err.error_kind == "refusal",
            )
            if not detail:
                detail = f"finish_reason={reason}"
            hint = (
                "Model refused to produce beat JSON."
                if output_err.error_kind == "refusal"
                else "Empty content (often reasoning tokens exhausted max_completion_tokens)."
            )
            return ProviderErrorDetail(
                summary=f"{label}: empty content: {detail} — {hint}",
                http_status=None,
                error_type=output_err.error_kind,
                error_code=reason,
                error_message=detail,
                hint=hint,
            )
        if output_err.error_kind == "empty_candidates":
            reason = _normalize_safe_reason_token(
                output_err.finish_reason, default="EMPTY_CANDIDATES"
            )
            hint = "Provider returned no candidate responses."
            return ProviderErrorDetail(
                summary=f"{label}: empty candidates ({reason}) — {hint}",
                http_status=None,
                error_type="empty_candidates",
                error_code=reason,
                error_message=None,
                hint=hint,
            )
        if output_err.error_kind == "blocked":
            reason = _normalize_safe_reason_token(output_err.finish_reason, default="BLOCKED")
            hint = "Provider blocked the response."
            return ProviderErrorDetail(
                summary=f"{label}: response blocked (blockReason={reason}) — {hint}",
                http_status=None,
                error_type="response_blocked",
                error_code=reason,
                error_message=None,
                hint=hint,
            )
        if output_err.error_kind in ("finish_reason", "no_text_part"):
            reason = _normalize_safe_reason_token(output_err.finish_reason, default="NO_TEXT")
            hint = "Provider returned no usable text output."
            return ProviderErrorDetail(
                summary=f"{label}: incomplete output (finishReason={reason}) — {hint}",
                http_status=None,
                error_type=output_err.error_kind,
                error_code=reason,
                error_message=None,
                hint=hint,
            )
        raw_parse_type = output_err.parse_error_type or type(output_err).__name__
        code = (
            raw_parse_type
            if re.match(r"^[A-Za-z][A-Za-z0-9_]{0,47}$", raw_parse_type)
            else "ValueError"
        )
        if output_err.error_kind == "parse_error":
            hint = "Provider returned malformed JSON."
        else:
            hint = "Provider JSON did not match the expected schema."
        return ProviderErrorDetail(
            summary=f"{label}: invalid JSON output ({code}) — {hint}",
            http_status=None,
            error_type="invalid_response",
            error_code=code,
            error_message=None,
            hint=hint,
        )

    json_err = next((e for e in chain if isinstance(e, json.JSONDecodeError)), None)
    if json_err is not None:
        hint = "Provider returned malformed JSON."
        return ProviderErrorDetail(
            summary=f"{label}: invalid JSON output (JSONDecodeError) — {hint}",
            http_status=None,
            error_type="invalid_response",
            error_code="JSONDecodeError",
            error_message=None,
            hint=hint,
        )

    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError)):
        code = type(exc).__name__
        hint = "Provider returned an unexpected or invalid JSON response."
        return ProviderErrorDetail(
            summary=f"{label}: invalid JSON output ({code}) — {hint}",
            http_status=None,
            error_type="invalid_response",
            error_code=code,
            error_message=None,
            hint=hint,
        )

    text = sanitize_error_text(str(exc), secrets=secrets)
    if "size limit" in text.lower():
        hint = "Provider response exceeded the configured size limit."
        return ProviderErrorDetail(
            summary=f"{label}: response too large — {hint}",
            http_status=None,
            error_type="response_too_large",
            error_code="ResponseTooLarge",
            error_message=None,
            hint=hint,
        )

    # Check if an HTTP status code is embedded in a RuntimeError string (e.g. from test doubles)
    code_match = re.search(r"\b(400|401|403|404|429|500|502|503|504)\b", text)
    if code_match:
        status_code = int(code_match.group(1))
        hint = _STATUS_HINTS.get(status_code)
        summary = (
            f"{label}: HTTP {status_code} — {hint}" if hint else f"{label}: HTTP {status_code}"
        )
        return ProviderErrorDetail(
            summary=summary,
            http_status=status_code,
            error_type=None,
            error_code=None,
            error_message=None,
            hint=hint,
        )

    if "timeout" in text.lower() or "timed out" in text.lower():
        return ProviderErrorDetail(
            summary=f"{label}: timeout — {_TIMEOUT_HINT}",
            http_status=None,
            error_type="timeout",
            error_code=type(exc).__name__,
            error_message=None,
            hint=_TIMEOUT_HINT,
        )

    err_code = type(exc).__name__
    hint = "Unexpected provider error; check server logs for details."
    return ProviderErrorDetail(
        summary=f"{label}: request failed ({err_code}) — {hint}",
        http_status=None,
        error_type="request_failed",
        error_code=err_code,
        error_message=None,
        hint=hint,
    )


def summarize_provider_error(
    provider_name: str,
    exc: Exception,
    *,
    secrets: Iterable[str | None] = (),
    timeout_budget_s: float | None = None,
    timeout_stage: str | None = None,
) -> str:
    """Return a concise, user-safe failure reason that never leaks keys or URLs."""
    return describe_provider_error(
        provider_name,
        exc,
        secrets=secrets,
        timeout_budget_s=timeout_budget_s,
        timeout_stage=timeout_stage,
    ).summary


@dataclass
class ProviderObservedStatus:
    last_ok: bool | None = None
    last_latency_ms: int | None = None
    last_error: str | None = None
    last_checked_at: str | None = None


@dataclass
class BeatObservedStatus:
    """Last real beat-generation / beat-model probe outcome (separate from cheap Luna ping)."""

    last_ok: bool | None = None
    last_latency_ms: int | None = None
    last_error: str | None = None
    last_checked_at: str | None = None
    last_model: str | None = None
    last_model_requested: str | None = None


@dataclass
class ProviderPingResult:
    provider: ProviderKey | Literal["openai_beat"]
    configured: bool
    ok: bool
    model: str
    latency_ms: int
    error: str | None = None
    http_status: int | None = None
    error_type: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    hint: str | None = None
    failure_kind: str | None = None
    key_prefix: str | None = None
    key_length: int | None = None
    key_chars_removed: int | None = None
    key_well_formed: bool | None = None
    model_requested: str | None = None
    model_used: str | None = None
    model_fallback_used: bool = False
    models_list_ok: bool | None = None
    timeout_stage: str | None = None
    timeout_budget_s: float | None = None


_PROVIDER_KEYS: tuple[ProviderKey, ...] = ("openai", "gemini", "lyria", "elevenlabs", "suno")

# Tiny structured-output schema for Test AI Keys beat-model probe (same family as production).
_BEAT_PROBE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["pattern_name", "swing", "parts", "arrangement"],
    "properties": {
        "pattern_name": {"type": "string"},
        "swing": {"type": "number"},
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["role", "name", "preset_id", "steps", "notes"],
                "properties": {
                    "role": {"type": "string"},
                    "name": {"type": "string"},
                    "preset_id": {"type": "string"},
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["index", "velocity", "pitch_offset"],
                            "properties": {
                                "index": {"type": "integer"},
                                "velocity": {"type": "number"},
                                "pitch_offset": {"type": "integer"},
                            },
                        },
                    },
                    "notes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["pitch", "start", "duration", "velocity"],
                            "properties": {
                                "pitch": {"type": "integer"},
                                "start": {"type": "number"},
                                "duration": {"type": "number"},
                                "velocity": {"type": "number"},
                            },
                        },
                    },
                },
            },
        },
        "arrangement": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "bars", "active_roles", "variation"],
                "properties": {
                    "name": {"type": "string"},
                    "bars": {"type": "integer"},
                    "active_roles": {"type": "array", "items": {"type": "string"}},
                    "variation": {"type": "string"},
                },
            },
        },
    },
}


def classify_openai_failure(
    detail: ProviderErrorDetail,
    *,
    models_list_ok: bool | None = None,
) -> FailureKind:
    """Map structured OpenAI errors into a coarse, actionable failure kind."""
    code = (detail.error_code or "").lower()
    err_type = (detail.error_type or "").lower()
    msg = (detail.error_message or "").lower()
    status = detail.http_status

    if detail.error_type in {"protocol_error", "invalid_header"}:
        return "malformed_key"
    if detail.error_type == "timeout":
        return "timeout"
    if detail.error_type in {"connection_error", "request_error"}:
        return "connection_error"

    if status == 401 or code in {"invalid_api_key", "invalid_api_key_error"}:
        return "bad_key"
    if "incorrect api key" in msg or "invalid api key" in msg:
        return "bad_key"

    if (
        status == 429
        or code in {"insufficient_quota", "rate_limit_exceeded"}
        or err_type in {"insufficient_quota", "rate_limit_exceeded"}
        or "exceeded your current quota" in msg
        or "billing" in msg
    ):
        return "quota"

    if status == 404 or code in {"model_not_found", "model_not_available"}:
        return "no_model_access"
    if "does not exist" in msg or "do not have access" in msg or "not have access to it" in msg:
        return "no_model_access"

    if status == 403:
        if models_list_ok is True:
            return "no_model_access"
        if "billing" in msg or "quota" in msg:
            return "quota"
        return "bad_key"

    if status == 400:
        return "malformed_request"

    if detail.error_type == "invalid_response":
        return "invalid_response"

    return "request_failed"


def _openai_fallback_candidates(primary: str, configured_fallback: str | None) -> list[str]:
    ordered: list[str] = []
    for candidate in (configured_fallback, *OPENAI_DEFAULT_FALLBACK_MODELS):
        if not candidate:
            continue
        name = candidate.strip()
        if not name or name == primary or name in ordered:
            continue
        ordered.append(name)
    return ordered


def is_openai_model_access_error(exc: Exception) -> bool:
    """True when OpenAI rejected the model ID (not the key itself).

    Requires an explicit model-access signal so generic HTTP 404 bodies do not
    fan out through the fallback model list.
    """
    if not isinstance(exc, httpx.HTTPStatusError):
        return False
    detail = describe_provider_error("openai", exc)
    code = (detail.error_code or "").lower()
    msg = (detail.error_message or "").lower()
    err_type = (detail.error_type or "").lower()
    if code in {"model_not_found", "model_not_available"}:
        return True
    if "model_not_found" in err_type:
        return True
    if (
        detail.http_status in {403, 404}
        and "model" in msg
        and ("exist" in msg or "access" in msg or "not found" in msg or "permission" in msg)
    ):
        return True
    return False


def openai_chat_completion_with_fallback(
    client: httpx.Client,
    *,
    api_key: str,
    primary_model: str,
    make_payload: Callable[[str], dict[str, Any]],
    fallback_model: str | None = None,
    org_id: str | None = None,
    project_id: str | None = None,
    timeout_retries: int = 1,
    extra_fast_models: Iterable[str] = (),
    primary_read_timeout_s: float | None = None,
    fallback_read_timeout_s: float = 18.0,
    allow_param_recovery: bool = True,
    allow_non_auth_model_failover: bool = True,
) -> tuple[httpx.Response, str, bool]:
    """POST chat/completions with model-access, param-recovery, and timeout fallbacks.

    Order: configured model (timeout retry + one unsupported-param adjust) →
    ``extra_fast_models`` / ``OPENAI_FALLBACK_MODEL``. Model-not-found and
    recoverable 400s walk the candidate list; timeouts only allow **one**
    faster follow-up so Render request budgets stay intact.

    Returns ``(response, model_used, used_fallback)``.
    """
    headers = build_openai_headers(api_key, org_id=org_id, project_id=project_id)
    url = f"{OPENAI_API_BASE}/chat/completions"
    candidates = [primary_model]
    for extra in extra_fast_models:
        name = (extra or "").strip()
        if name and name not in candidates:
            candidates.append(name)
    for name in _openai_fallback_candidates(primary_model, fallback_model):
        if name not in candidates:
            candidates.append(name)

    last_model_err: httpx.HTTPStatusError | None = None
    last_timeout: httpx.TimeoutException | None = None
    timed_out_primary = False
    # Per-model adjusted payload after an unsupported-parameter 400.
    payload_override: dict[str, Any] | None = None

    def _request_timeout(is_primary: bool) -> httpx.Timeout | None:
        if primary_read_timeout_s is None and not is_primary:
            # Use a shorter read budget for the fast follow-up model.
            return build_provider_timeout(fallback_read_timeout_s, max_timeout_s=45.0)
        if primary_read_timeout_s is None:
            return None  # inherit client defaults
        read_s = (
            primary_read_timeout_s
            if is_primary
            else min(float(fallback_read_timeout_s), float(primary_read_timeout_s))
        )
        return build_provider_timeout(read_s, max_timeout_s=60.0)

    for index, model in enumerate(candidates):
        if timed_out_primary and index > 1:
            # Only one faster model after a primary timeout.
            break
        payload_override = None
        attempts = 1 + (timeout_retries if index == 0 else 0)
        param_recovery_used = False
        attempt = 0
        while attempt < attempts:
            req_timeout = _request_timeout(index == 0)
            try:
                body = payload_override if payload_override is not None else make_payload(model)
                # Ensure the model id matches the candidate even when overriding body.
                body = {**body, "model": model}
                post_kwargs: dict[str, Any] = {
                    "headers": headers,
                    "json": body,
                }
                if req_timeout is not None:
                    post_kwargs["timeout"] = req_timeout
                resp = client.post(url, **post_kwargs)
                resp.raise_for_status()
            except httpx.TimeoutException as exc:
                last_timeout = exc
                if attempt + 1 < attempts:
                    attempt += 1
                    time.sleep(0.15)
                    continue
                if index == 0:
                    timed_out_primary = True
                break
            except httpx.HTTPStatusError as exc:
                if (
                    allow_param_recovery
                    and not param_recovery_used
                    and is_openai_unsupported_parameter_error(exc)
                ):
                    base = payload_override if payload_override is not None else make_payload(model)
                    adjusted = adjust_openai_payload_after_param_error(base, exc)
                    if adjusted is not None and adjusted != base:
                        payload_override = adjusted
                        param_recovery_used = True
                        logger.warning(
                            "OpenAI %s rejected params; retrying with adjusted payload",
                            model,
                        )
                        time.sleep(0.1)
                        continue
                if is_openai_model_access_error(exc):
                    last_model_err = exc
                    break
                # Non-auth 400/403: try next OpenAI model (e.g. Luna) before Gemini.
                if (
                    allow_non_auth_model_failover
                    and int(exc.response.status_code) in {400, 403}
                    and index + 1 < len(candidates)
                ):
                    last_model_err = exc
                    break
                raise
            return resp, model, index > 0
            # unreachable
        # continue to next candidate

    if last_timeout is not None and last_model_err is None:
        raise last_timeout
    if last_model_err is not None:
        raise last_model_err
    raise RuntimeError("OpenAI chat completion failed with no response.")


class ProviderHealthStore:
    """In-memory per-app store of the last observed AI provider status."""

    def __init__(self) -> None:
        self._observed: dict[ProviderKey, ProviderObservedStatus] = {
            k: ProviderObservedStatus() for k in _PROVIDER_KEYS
        }
        self._beat = BeatObservedStatus()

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

    def record_beat(
        self,
        *,
        ok: bool,
        latency_ms: int | None = None,
        error: str | None = None,
        model: str | None = None,
        model_requested: str | None = None,
    ) -> None:
        """Persist the last beat-model probe or Generate Beat OpenAI outcome."""
        self._beat = BeatObservedStatus(
            last_ok=ok,
            last_latency_ms=latency_ms,
            last_error=sanitize_error_text(error) if error else None,
            last_checked_at=datetime.now(UTC).isoformat(),
            last_model=model,
            last_model_requested=model_requested,
        )

    def get(self, key: ProviderKey) -> ProviderObservedStatus:
        return self._observed[key]

    def get_beat(self) -> BeatObservedStatus:
        return self._beat


def _failed_ping(
    provider: ProviderKey | Literal["openai_beat"],
    *,
    model: str,
    elapsed_ms: int,
    exc: Exception,
    secret: str | None,
    failure_kind: str | None = None,
    key_shape: ApiKeyShape | None = None,
    model_requested: str | None = None,
    models_list_ok: bool | None = None,
    model_fallback_used: bool = False,
    timeout_budget_s: float | None = None,
) -> ProviderPingResult:
    detail = describe_provider_error(
        provider,
        exc,
        secrets=(secret,),
        timeout_budget_s=timeout_budget_s,
    )
    kind = failure_kind
    if kind is None and provider in {"openai", "openai_beat"}:
        kind = classify_openai_failure(detail, models_list_ok=models_list_ok)
    return ProviderPingResult(
        provider=provider,
        configured=True,
        ok=False,
        model=model,
        latency_ms=elapsed_ms,
        error=detail.summary,
        http_status=detail.http_status,
        error_type=detail.error_type,
        error_code=detail.error_code,
        error_message=detail.error_message,
        hint=detail.hint,
        failure_kind=kind,
        key_prefix=key_shape.prefix if key_shape else None,
        key_length=key_shape.length if key_shape else None,
        key_chars_removed=key_shape.chars_removed if key_shape else None,
        key_well_formed=key_shape.well_formed if key_shape else None,
        model_requested=model_requested or model,
        model_used=None,
        model_fallback_used=model_fallback_used,
        models_list_ok=models_list_ok,
        timeout_stage=detail.timeout_stage,
        timeout_budget_s=detail.timeout_budget_s,
    )


def _raw_env_secret(name: str) -> str | None:
    value = os.environ.get(name)
    return value if isinstance(value, str) and value else None


def _openai_key_shape(cfg: Settings) -> ApiKeyShape:
    """Prefer the raw env value so chars_removed reflects Render paste artifacts."""
    raw = _raw_env_secret("OPENAI_API_KEY")
    return inspect_api_key_shape(raw if raw is not None else cfg.openai_api_key, expected="openai")


def ping_provider(key: ProviderKey, cfg: Settings) -> ProviderPingResult:
    """Send a minimal-token or zero-cost metadata check to an AI provider (on-demand only)."""
    timeout_s = min(cfg.external_request_timeout_s, 10.0)
    if key == "openai":
        model = cfg.openai_model
        fallback_model = cfg.openai_fallback_model
        key_shape = _openai_key_shape(cfg)
        cleaned_key, _ = sanitize_api_secret(
            _raw_env_secret("OPENAI_API_KEY") or cfg.openai_api_key
        )
        effective_key = cleaned_key or cfg.openai_api_key

        if not effective_key:
            return ProviderPingResult(
                provider="openai",
                configured=False,
                ok=False,
                model=model,
                latency_ms=0,
                error="OPENAI_API_KEY is not configured.",
                failure_kind="not_configured",
                key_prefix=key_shape.prefix,
                key_length=key_shape.length,
                key_chars_removed=key_shape.chars_removed,
                key_well_formed=False,
                model_requested=model,
            )

        if not key_shape.well_formed:
            hint = (
                "OPENAI_API_KEY does not look like a valid OpenAI secret "
                "(expected sk-… / sk-proj-…). Re-paste the key in Render without quotes or Bearer."
            )
            return ProviderPingResult(
                provider="openai",
                configured=True,
                ok=False,
                model=model,
                latency_ms=0,
                error=f"openai: malformed API key shape — {hint}",
                error_type="malformed_key",
                error_code="key_shape",
                error_message="; ".join(key_shape.issues) or None,
                hint=hint,
                failure_kind="malformed_key",
                key_prefix=key_shape.prefix,
                key_length=key_shape.length,
                key_chars_removed=key_shape.chars_removed,
                key_well_formed=False,
                model_requested=model,
            )

        headers = build_openai_headers(
            effective_key,
            org_id=cfg.openai_org_id,
            project_id=cfg.openai_project_id,
        )
        start_ns = time.monotonic_ns()
        models_list_ok: bool | None = None
        try:
            with build_provider_client(timeout_s) as client:
                # Cheap auth + access check before spending completion tokens.
                models_resp = client.get(f"{OPENAI_API_BASE}/models", headers=headers)
                try:
                    models_resp.raise_for_status()
                    models_data = read_bounded_json(models_resp)
                    model_ids = {
                        str(item.get("id"))
                        for item in (models_data.get("data") or [])
                        if isinstance(item, dict) and item.get("id")
                    }
                    models_list_ok = True
                except httpx.HTTPStatusError as models_exc:
                    detail = describe_provider_error("openai", models_exc, secrets=(effective_key,))
                    kind = classify_openai_failure(detail, models_list_ok=False)
                    elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
                    # Auth/quota failures on /models are definitive; stop here.
                    if kind in {"bad_key", "quota", "malformed_key"}:
                        return _failed_ping(
                            "openai",
                            model=model,
                            elapsed_ms=elapsed_ms,
                            exc=models_exc,
                            secret=effective_key,
                            failure_kind=kind,
                            key_shape=key_shape,
                            model_requested=model,
                            models_list_ok=False,
                        )
                    models_list_ok = False
                    model_ids = set()

                primary_available = (not model_ids) or (model in model_ids)
                fallback_candidates = _openai_fallback_candidates(model, fallback_model)
                # Prefer listed fallbacks when /models omits the configured ID.
                try_order = [model, *fallback_candidates]
                if model_ids and model not in model_ids and fallback_candidates:
                    listed = [m for m in fallback_candidates if m in model_ids]
                    rest = [m for m in fallback_candidates if m not in listed]
                    try_order = [model, *listed, *rest]

                last_exc: Exception | None = None
                for index, candidate in enumerate(try_order):
                    try:
                        resp = client.post(
                            f"{OPENAI_API_BASE}/chat/completions",
                            headers=headers,
                            json=build_openai_chat_payload(
                                candidate,
                                messages=[{"role": "user", "content": "Reply OK"}],
                                max_tokens=8,
                                temperature=0,
                            ),
                        )
                        resp.raise_for_status()
                        data = read_bounded_json(resp)
                        _ = data["choices"][0]["message"]["content"]
                        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
                        used_fallback = candidate != model
                        ok_hint = None
                        ok_error = None
                        if used_fallback:
                            ok_error = (
                                f"openai: configured model {model} unavailable; "
                                f"used fallback {candidate}."
                            )
                            if not primary_available and models_list_ok:
                                ok_hint = (
                                    f"{model} is not available for this API key; "
                                    f"falling back to {candidate}. Set OPENAI_MODEL to a model "
                                    "your key can access, or enable access in the OpenAI dashboard."
                                )
                        return ProviderPingResult(
                            provider="openai",
                            configured=True,
                            ok=True,
                            model=candidate,
                            latency_ms=elapsed_ms,
                            error=ok_error,
                            hint=ok_hint,
                            failure_kind=None,
                            key_prefix=key_shape.prefix,
                            key_length=key_shape.length,
                            key_chars_removed=key_shape.chars_removed,
                            key_well_formed=key_shape.well_formed,
                            model_requested=model,
                            model_used=candidate,
                            model_fallback_used=used_fallback,
                            models_list_ok=models_list_ok,
                        )
                    except Exception as exc:
                        last_exc = exc
                        if is_openai_model_access_error(exc):
                            continue
                        # Non-model errors (auth mid-flight, quota, 400 params) stop the chain.
                        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
                        return _failed_ping(
                            "openai",
                            model=candidate,
                            elapsed_ms=elapsed_ms,
                            exc=exc,
                            secret=effective_key,
                            key_shape=key_shape,
                            model_requested=model,
                            models_list_ok=models_list_ok,
                            model_fallback_used=index > 0,
                            timeout_budget_s=timeout_s,
                        )

                elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
                if last_exc is None:
                    last_exc = RuntimeError("OpenAI model probe failed with no response.")
                return _failed_ping(
                    "openai",
                    model=model,
                    elapsed_ms=elapsed_ms,
                    exc=last_exc,
                    secret=effective_key,
                    failure_kind="no_model_access",
                    key_shape=key_shape,
                    model_requested=model,
                    models_list_ok=models_list_ok,
                    timeout_budget_s=timeout_s,
                )
        except Exception as exc:
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return _failed_ping(
                "openai",
                model=model,
                elapsed_ms=elapsed_ms,
                exc=exc,
                secret=effective_key,
                key_shape=key_shape,
                model_requested=model,
                models_list_ok=models_list_ok,
                timeout_budget_s=timeout_s,
            )

    if key == "suno":
        from musico_api.providers.music_audio import (
            build_suno_auth_headers,
            suno_configured,
        )

        model = cfg.suno_model
        if not suno_configured(cfg):
            return ProviderPingResult(
                provider="suno",
                configured=False,
                ok=False,
                model=model,
                latency_ms=0,
                error="SUNO_API_BASE_URL is not configured.",
            )
        # Lightweight quota check (never calls paid/credit-burning generate).
        base = str(cfg.suno_api_base_url).rstrip("/")
        url = f"{base}/api/get_limit"
        start_ns = time.monotonic_ns()
        try:
            with build_provider_client(timeout_s) as client:
                resp = client.get(url, headers=build_suno_auth_headers(cfg))
                resp.raise_for_status()
                data = read_bounded_json(resp)
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            credits_left = data.get("credits_left")
            period = data.get("period")
            ok_error = None
            if isinstance(credits_left, (int, float)):
                period_label = str(period).strip() if isinstance(period, str) and period else "day"
                ok_error = f"suno: {int(credits_left)} credits left ({period_label})"
            elif data.get("error"):
                raise ValueError(str(data.get("error")))
            return ProviderPingResult(
                provider="suno",
                configured=True,
                ok=True,
                model=model,
                latency_ms=elapsed_ms,
                error=ok_error,
            )
        except Exception as exc:
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            return _failed_ping(
                "suno",
                model=model,
                elapsed_ms=elapsed_ms,
                exc=exc,
                secret=cfg.suno_api_key,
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
            return _failed_ping(
                "lyria",
                model=model,
                elapsed_ms=elapsed_ms,
                exc=exc,
                secret=cfg.lyria_api_key,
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
            return _failed_ping(
                "elevenlabs",
                model=model,
                elapsed_ms=elapsed_ms,
                exc=exc,
                secret=cfg.elevenlabs_api_key,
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
                    "generationConfig": build_gemini_generation_config(
                        model,
                        max_output_tokens=8,
                        temperature=0,
                    ),
                },
            )
            resp.raise_for_status()
            data = read_bounded_json(resp)
            _ = extract_gemini_response_text(data, require_complete=False)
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
        return _failed_ping(
            "gemini",
            model=model,
            elapsed_ms=elapsed_ms,
            exc=exc,
            secret=cfg.gemini_api_key,
        )


def ping_openai_beat_model(cfg: Settings) -> ProviderPingResult:
    """Probe OPENAI_BEAT_MODEL with a tiny beat-shaped structured-output request.

    Cheap Test AI Keys only hits OPENAI_MODEL (Luna). This separate probe uses the
    same json_schema family and reasoning_effort rules as production Generate Beat,
    so a Sol param/model failure is visible before a real song request.
    """
    beat_model = (cfg.openai_beat_model or cfg.openai_model).strip()
    key_shape = _openai_key_shape(cfg)
    cleaned_key, _ = sanitize_api_secret(_raw_env_secret("OPENAI_API_KEY") or cfg.openai_api_key)
    effective_key = cleaned_key or cfg.openai_api_key
    timeout_s = min(max(cfg.openai_beat_timeout_s, 15.0), 35.0)

    if not effective_key:
        return ProviderPingResult(
            provider="openai_beat",
            configured=False,
            ok=False,
            model=beat_model,
            latency_ms=0,
            error="OPENAI_API_KEY is not configured.",
            failure_kind="not_configured",
            key_prefix=key_shape.prefix,
            key_length=key_shape.length,
            key_chars_removed=key_shape.chars_removed,
            key_well_formed=False,
            model_requested=beat_model,
        )

    start_ns = time.monotonic_ns()
    try:
        with build_provider_client(timeout_s, max_timeout_s=45.0) as client:

            def _payload(model: str) -> dict[str, Any]:
                return build_openai_chat_payload(
                    model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Return tiny valid beat JSON only. One drums part with a "
                                "single step hit; arrangement must be []."
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                "Task:beat probe style=trap Key:C minor bars=1 steps=16 "
                                "Roles:drums Arrangement:return []"
                            ),
                        },
                    ],
                    max_tokens=384,
                    temperature=cfg.llm_temperature,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "beat_fill_probe",
                            "strict": True,
                            "schema": _BEAT_PROBE_JSON_SCHEMA,
                        },
                    },
                )

            resp, model_used, used_fallback = openai_chat_completion_with_fallback(
                client,
                api_key=effective_key,
                primary_model=beat_model,
                make_payload=_payload,
                fallback_model=cfg.openai_fallback_model,
                org_id=cfg.openai_org_id,
                project_id=cfg.openai_project_id,
                timeout_retries=0,
                extra_fast_models=(cfg.openai_model,),
                primary_read_timeout_s=timeout_s,
                fallback_read_timeout_s=min(12.0, timeout_s),
                allow_param_recovery=True,
                allow_non_auth_model_failover=True,
            )
            data = read_bounded_json(resp)
            content = data["choices"][0]["message"]["content"]
            if not content or not str(content).strip():
                raise ProviderOutputError(
                    "OpenAI beat probe returned empty content.",
                    error_kind="empty_output",
                    parse_error_type="EmptyContentError",
                    finish_reason=str(data["choices"][0].get("finish_reason") or "EMPTY"),
                )
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            ok_error = None
            ok_hint = None
            if used_fallback:
                ok_error = (
                    f"openai_beat: configured model {beat_model} unavailable; "
                    f"used fallback {model_used}."
                )
                ok_hint = (
                    f"Set OPENAI_BEAT_MODEL to a model this key can use "
                    f"(verified fallback: {model_used})."
                )
            return ProviderPingResult(
                provider="openai_beat",
                configured=True,
                ok=True,
                model=model_used,
                latency_ms=elapsed_ms,
                error=ok_error,
                hint=ok_hint,
                key_prefix=key_shape.prefix,
                key_length=key_shape.length,
                key_chars_removed=key_shape.chars_removed,
                key_well_formed=key_shape.well_formed,
                model_requested=beat_model,
                model_used=model_used,
                model_fallback_used=used_fallback,
            )
    except Exception as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        return _failed_ping(
            "openai_beat",
            model=beat_model,
            elapsed_ms=elapsed_ms,
            exc=exc,
            secret=effective_key,
            key_shape=key_shape,
            model_requested=beat_model,
            timeout_budget_s=timeout_s,
        )
