"""Optional speech-to-text for recorded vocals (OpenAI Whisper when configured)."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

from musico_api.config import Settings
from musico_api.providers.provider_status import (
    OPENAI_API_BASE,
    build_provider_client,
    sanitize_error_text,
)

logger = logging.getLogger(__name__)

WHISPER_MODEL = "whisper-1"
# Rough Whisper list-pricing estimate used for quota telemetry only.
WHISPER_COST_PER_MINUTE_USD = 0.006
MAX_TRANSCRIBE_RESPONSE_CHARS = 12_000


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    language: str | None
    provider: str
    model: str
    latency_ms: int
    cost_estimate: float
    duration_s: float | None = None


class TranscriptionProvider(Protocol):
    name: str

    def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        mime_type: str,
        duration_s: float | None = None,
        language: str | None = None,
    ) -> TranscriptionResult: ...


class OpenAIWhisperTranscriptionProvider:
    name = "openai-whisper"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        mime_type: str,
        duration_s: float | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        api_key = self.settings.openai_api_key
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")

        headers = {"Authorization": f"Bearer {api_key}"}
        if self.settings.openai_org_id:
            headers["OpenAI-Organization"] = self.settings.openai_org_id
        if self.settings.openai_project_id:
            headers["OpenAI-Project"] = self.settings.openai_project_id

        data: dict[str, str] = {
            "model": WHISPER_MODEL,
            "response_format": "json",
        }
        if language:
            data["language"] = language.strip()[:16]

        files = {
            "file": (
                filename or "vocal.webm",
                audio_bytes,
                mime_type or "application/octet-stream",
            ),
        }

        started = time.perf_counter()
        with build_provider_client(
            timeout_s=max(20.0, float(self.settings.external_request_timeout_s)),
        ) as client:
            resp = client.post(
                f"{OPENAI_API_BASE}/audio/transcriptions",
                headers=headers,
                data=data,
                files=files,
            )
            resp.raise_for_status()
            payload = resp.json()
        latency_ms = int(round((time.perf_counter() - started) * 1000))

        text = ""
        if isinstance(payload, dict):
            raw = payload.get("text")
            if isinstance(raw, str):
                text = raw.strip()
        text = text[:MAX_TRANSCRIBE_RESPONSE_CHARS]

        minutes = max(0.05, (duration_s or 0.0) / 60.0) if duration_s else 0.25
        cost = round(minutes * WHISPER_COST_PER_MINUTE_USD, 6)
        return TranscriptionResult(
            text=text,
            language=language,
            provider=self.name,
            model=WHISPER_MODEL,
            latency_ms=latency_ms,
            cost_estimate=cost,
            duration_s=duration_s,
        )


class UnavailableTranscriptionProvider:
    """Returned when no transcription backend is configured."""

    name = "unavailable"

    def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        mime_type: str,
        duration_s: float | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        del audio_bytes, filename, mime_type, duration_s, language
        raise RuntimeError("Speech transcription is not configured.")


def select_transcription_provider(settings: Settings) -> TranscriptionProvider | None:
    """Return an OpenAI Whisper provider when a key is present; otherwise None."""
    if settings.openai_api_key:
        return OpenAIWhisperTranscriptionProvider(settings)
    return None


def describe_transcription_error(exc: BaseException) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        detail = sanitize_error_text(exc.response.text if exc.response is not None else "")
        return f"Transcription provider HTTP {exc.response.status_code}: {detail}"
    if isinstance(exc, httpx.TimeoutException):
        return "Transcription provider timed out."
    return sanitize_error_text(str(exc)) or type(exc).__name__
