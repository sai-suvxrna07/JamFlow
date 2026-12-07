from __future__ import annotations

import base64
import binascii
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

from musico_api.config import Settings
from musico_api.providers.context import beats_per_bar_for_sig
from musico_api.providers.provider_status import (
    MAX_MUSIC_RESPONSE_BYTES,
    build_provider_client,
    read_bounded_bytes,
    read_bounded_json,
    sanitize_error_text,
)

logger = logging.getLogger(__name__)

# Verified official pricing (Dec 2026):
# - Google Gemini API Lyria: lyria-3.5 = $0.08/song, lyria-3-clip-preview = $0.04/song
# - ElevenLabs Music API: music_v2_5 = $0.15/minute ($0.0025/sec)
LYRIA_FULL_SONG_COST_USD = 0.08
LYRIA_CLIP_COST_USD = 0.04
ELEVENLABS_COST_PER_MINUTE_USD = 0.15

ELEVENLABS_MIN_CHUNK_MS = 3_000
ELEVENLABS_MAX_CHUNK_MS = 120_000
ELEVENLABS_MIN_TOTAL_MS = 3_000
ELEVENLABS_MAX_TOTAL_MS = 600_000
ELEVENLABS_MAX_CHUNKS = 30
ELEVENLABS_MAX_PROMPT_CHARS = 4_100

LYRIA_MAX_TIMEOUT_S = 90.0
ELEVENLABS_MAX_TIMEOUT_S = 90.0


@dataclass(frozen=True)
class MusicSectionCue:
    name: str
    section_kind: str
    bars: int
    active_roles: tuple[str, ...] = ()
    variation: str = "full"


@dataclass(frozen=True)
class MusicAudioRequest:
    prompt: str
    genre: str
    key: str
    bpm: int
    bars: int
    song_bars: int
    time_signature: str = "4/4"
    instrumental: bool = True
    lyrics: str | None = None
    style_label: str | None = None
    sections: tuple[MusicSectionCue, ...] = ()
    output_format: Literal["mp3", "wav"] = "mp3"


@dataclass
class MusicAudioResult:
    audio_bytes: bytes
    mime_type: str
    sample_rate_hz: int
    channels: int
    duration_s: float
    provider: str
    model: str
    attempts: int
    latency_ms: int
    cost_estimate: float
    structure_notes: str | None = None
    external_song_id: str | None = None
    warnings: list[str] = field(default_factory=list)


class MusicAudioProvider(Protocol):
    name: str

    def generate(self, req: MusicAudioRequest) -> MusicAudioResult: ...


def estimate_duration_seconds(song_bars: int, bpm: int, time_signature: str = "4/4") -> float:
    """Compute musical track duration in seconds from bar count, time signature, and BPM."""
    beats_per_bar = beats_per_bar_for_sig(time_signature)
    safe_bpm = max(40, min(int(bpm), 260))
    safe_bars = max(1, int(song_bars))
    total_beats = safe_bars * beats_per_bar
    duration_s = (total_beats / safe_bpm) * 60.0
    return round(max(3.0, min(duration_s, 300.0)), 2)


def _format_timestamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    minutes, secs = divmod(total, 60)
    return f"{minutes}:{secs:02d}"


def build_lyria_music_prompt(req: MusicAudioRequest) -> str:
    """Build a structured prompt with stereo, tempo, key, and section cues for Lyria 3.5."""
    style_desc = req.style_label or req.genre
    use_case_label = (
        "seamless loop instrumental"
        if req.song_bars <= 8
        else f"full {req.song_bars}-bar song arrangement"
    )
    parts: list[str] = [
        f"Compose a high-fidelity stereo {use_case_label} in the style of {style_desc}.",
        f"Creative direction: {req.prompt.strip()}.",
        f"Musical specs: {req.bpm} BPM, key of {req.key}, {req.time_signature} time signature.",
    ]
    if req.instrumental:
        parts.append("Instrumental only, no vocals, no lyrics, no singing.")
    elif req.lyrics and req.lyrics.strip():
        parts.append("Include natural lead vocals singing these lyrics:")
        parts.append(req.lyrics.strip()[:4000])
    else:
        parts.append("Include natural lead vocals that fit the creative direction.")

    if len(req.sections) > 1:
        beats_per_bar = beats_per_bar_for_sig(req.time_signature)
        sec_per_bar = (beats_per_bar / max(40, req.bpm)) * 60.0
        cursor = 0.0
        section_lines: list[str] = []
        for sec in req.sections:
            dur = max(2.0, sec.bars * sec_per_bar)
            start_ts = _format_timestamp(cursor)
            end_ts = _format_timestamp(cursor + dur)
            cursor += dur
            roles_txt = ", ".join(sec.active_roles) if sec.active_roles else "full mix"
            section_lines.append(
                f"[{start_ts} - {end_ts}] [{sec.name}] ({sec.bars} bars, {sec.variation}, "
                f"instruments: {roles_txt})"
            )
        parts.append("Song structure:\n" + "\n".join(section_lines))
    else:
        loop_secs = int(
            round(estimate_duration_seconds(req.song_bars, req.bpm, req.time_signature))
        )
        parts.append(
            f"Loop length: {req.song_bars} bars (~{loop_secs}s), "
            "tight groove with clean stereo imaging."
        )

    return "\n".join(parts)


def build_elevenlabs_payload(req: MusicAudioRequest, model_id: str) -> dict[str, Any]:
    """Build an official POST /v1/music JSON payload for ElevenLabs music_v2_5.

    Uses composition_plan.chunks for multi-section song structures (mutually exclusive with
    prompt/music_length_ms/force_instrumental per ElevenLabs API spec) and prompt +
    force_instrumental + music_length_ms for short loops.
    """
    style_desc = req.style_label or req.genre
    is_v2_family = model_id.startswith("music_v2")

    if len(req.sections) > 1 and is_v2_family:
        beats_per_bar = beats_per_bar_for_sig(req.time_signature)
        ms_per_bar = int(round(((beats_per_bar / max(40, req.bpm)) * 60.0) * 1000))
        chunks: list[dict[str, Any]] = []
        total_ms = 0
        negative_styles = (
            ["vocals", "singing", "spoken word", "monaural"] if req.instrumental else []
        )

        for sec in req.sections[:ELEVENLABS_MAX_CHUNKS]:
            raw_ms = max(1, sec.bars) * ms_per_bar
            chunk_ms = max(ELEVENLABS_MIN_CHUNK_MS, min(raw_ms, ELEVENLABS_MAX_CHUNK_MS))
            if total_ms + chunk_ms > ELEVENLABS_MAX_TOTAL_MS:
                remaining = ELEVENLABS_MAX_TOTAL_MS - total_ms
                if remaining < ELEVENLABS_MIN_CHUNK_MS:
                    break
                chunk_ms = remaining
            total_ms += chunk_ms

            positive_styles = [
                style_desc,
                f"{req.bpm} BPM",
                req.key,
                "high-fidelity stereo production",
                sec.variation,
            ]
            if req.instrumental:
                positive_styles.append("instrumental")
            if sec.active_roles:
                positive_styles.extend(sec.active_roles)

            section_header = f"[{sec.name}]"
            chunk_text = f"{section_header}\n{req.prompt.strip()}"
            if req.instrumental:
                chunk_text = f"{chunk_text} (instrumental)"
            elif req.lyrics and req.lyrics.strip():
                chunk_text = f"{chunk_text}\nLyrics: {req.lyrics.strip()[:400]}"

            chunk: dict[str, Any] = {
                "text": chunk_text[:600],
                "duration_ms": chunk_ms,
                "positive_styles": positive_styles,
                "context_adherence": "high",
            }
            if negative_styles:
                chunk["negative_styles"] = negative_styles
            chunks.append(chunk)

        if chunks:
            return {
                "model_id": model_id,
                "composition_plan": {
                    "chunks": chunks,
                },
            }

    # Short loop or non-v2 model: simple prompt mode with force_instrumental & music_length_ms.
    duration_ms = int(
        round(estimate_duration_seconds(req.song_bars, req.bpm, req.time_signature) * 1000)
    )
    clamped_ms = max(ELEVENLABS_MIN_TOTAL_MS, min(duration_ms, ELEVENLABS_MAX_TOTAL_MS))
    lyrics_clause = ""
    if not req.instrumental and req.lyrics and req.lyrics.strip():
        lyrics_clause = f" Vocals sing: {req.lyrics.strip()[:800]}"
    prompt_text = (
        f"High-fidelity stereo {style_desc} loop at {req.bpm} BPM in {req.key} "
        f"({req.time_signature}). {req.prompt.strip()}.{lyrics_clause}"
    )[:ELEVENLABS_MAX_PROMPT_CHARS]

    return {
        "model_id": model_id,
        "prompt": prompt_text,
        "music_length_ms": clamped_ms,
        "force_instrumental": req.instrumental,
    }


def _extract_lyria_audio_and_text(data: dict[str, Any]) -> tuple[bytes, str, str | None]:
    """Extract base64 audio bytes, mime_type, and optional text notes from Lyria responses."""
    audio_b64: str | None = None
    mime_type: str = "audio/mpeg"
    text_parts: list[str] = []

    # Standard generateContent shape: candidates[0].content.parts[]
    candidates = data.get("candidates")
    if isinstance(candidates, list) and candidates:
        first = candidates[0] if isinstance(candidates[0], dict) else {}
        content = first.get("content") if isinstance(first, dict) else {}
        parts = content.get("parts") if isinstance(content, dict) else []
        if isinstance(parts, list):
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if isinstance(part.get("text"), str) and part["text"].strip():
                    text_parts.append(part["text"].strip())
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and isinstance(inline.get("data"), str):
                    audio_b64 = inline["data"]
                    raw_mime = inline.get("mimeType") or inline.get("mime_type")
                    if isinstance(raw_mime, str) and raw_mime.strip():
                        mime_type = raw_mime.strip().lower()

    # Interactions API fallback shape: steps[].content[]
    if audio_b64 is None and isinstance(data.get("steps"), list):
        for step in data["steps"]:
            if not isinstance(step, dict):
                continue
            for item in step.get("content") or []:
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                if item_type == "audio" and isinstance(item.get("data"), str):
                    audio_b64 = item["data"]
                    raw_mime = item.get("mime_type") or item.get("mimeType")
                    if isinstance(raw_mime, str) and raw_mime.strip():
                        mime_type = raw_mime.strip().lower()
                elif item_type == "text" and isinstance(item.get("text"), str):
                    if item["text"].strip():
                        text_parts.append(item["text"].strip())

    if not audio_b64:
        raise ValueError("Lyria response did not include an audio payload.")

    try:
        audio_bytes = base64.b64decode(audio_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Lyria response contained invalid base64 audio.") from exc

    if not audio_bytes:
        raise ValueError("Lyria response contained empty audio bytes.")

    if mime_type == "audio/mp3":
        mime_type = "audio/mpeg"

    structure_notes = "\n".join(text_parts) if text_parts else None
    return audio_bytes, mime_type, structure_notes


class LyriaMusicProvider:
    """Google Gemini API Lyria 3.5 / Lyria 3 Clip stereo music-generation provider."""

    def __init__(self, settings: Settings) -> None:
        if not settings.lyria_api_key:
            raise RuntimeError("LYRIA_API_KEY is not configured.")
        self.settings = settings
        self.name = f"lyria:{settings.lyria_model}"
        self._max_bytes = min(
            max(1024 * 1024, int(settings.max_music_response_bytes)),
            MAX_MUSIC_RESPONSE_BYTES,
        )

    def _select_model(self, req: MusicAudioRequest) -> str:
        # Use lyria-3-clip-preview ($0.04) for short loops (<=8 bars) when configured on
        # the default lyria-3.5 model; use lyria-3.5 ($0.08) for full songs / structure.
        if (
            req.song_bars <= 8
            and self.settings.lyria_model == "lyria-3.5"
            and self.settings.lyria_clip_model
        ):
            return self.settings.lyria_clip_model
        return self.settings.lyria_model

    def generate(self, req: MusicAudioRequest) -> MusicAudioResult:
        model_id = self._select_model(req)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
        prompt = build_lyria_music_prompt(req)

        generation_config: dict[str, Any] = {
            "responseModalities": ["AUDIO", "TEXT"],
        }
        if req.output_format == "wav" and model_id == "lyria-3.5":
            generation_config["responseFormat"] = {"audio": {"mimeType": "AUDIO_WAV"}}

        body: dict[str, Any] = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }

        start_ns = time.monotonic_ns()
        last_exc: Exception | None = None
        max_attempts = 2

        for attempt in range(1, max_attempts + 1):
            try:
                with build_provider_client(
                    self.settings.music_request_timeout_s,
                    max_bytes=self._max_bytes,
                    max_timeout_s=LYRIA_MAX_TIMEOUT_S,
                ) as client:
                    resp = client.post(
                        url,
                        headers={
                            "x-goog-api-key": str(self.settings.lyria_api_key),
                            "Content-Type": "application/json",
                        },
                        json=body,
                    )
                    resp.raise_for_status()
                    data = read_bounded_json(resp, max_bytes=self._max_bytes)

                audio_bytes, mime_type, structure_notes = _extract_lyria_audio_and_text(data)
                if len(audio_bytes) > self._max_bytes:
                    raise RuntimeError("Upstream AI provider response exceeded size limit.")

                latency_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
                is_clip = "clip" in model_id.lower()
                duration_s = (
                    30.0
                    if is_clip
                    else estimate_duration_seconds(req.song_bars, req.bpm, req.time_signature)
                )
                cost = LYRIA_CLIP_COST_USD if is_clip else LYRIA_FULL_SONG_COST_USD

                return MusicAudioResult(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    sample_rate_hz=44100,
                    channels=2,
                    duration_s=duration_s,
                    provider=f"lyria:{model_id}",
                    model=model_id,
                    attempts=attempt,
                    latency_ms=latency_ms,
                    cost_estimate=cost,
                    structure_notes=structure_notes,
                )
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                status_code = exc.response.status_code
                if status_code in (400, 401, 403, 404) or attempt == max_attempts:
                    raise RuntimeError(
                        sanitize_error_text(f"Lyria API request failed: HTTP {status_code}")
                    ) from exc
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                last_exc = exc
                if attempt == max_attempts:
                    if isinstance(exc, ValueError):
                        raise
                    raise RuntimeError(
                        sanitize_error_text(f"Lyria API request failed: {exc}")
                    ) from exc

        raise RuntimeError(sanitize_error_text(f"Lyria API request failed: {last_exc}"))


class ElevenLabsMusicProvider:
    """ElevenLabs Music API (music_v2_5) stereo music & composition-plan provider."""

    def __init__(self, settings: Settings) -> None:
        if not settings.elevenlabs_api_key:
            raise RuntimeError("ELEVENLABS_API_KEY is not configured.")
        self.settings = settings
        self.name = f"elevenlabs:{settings.elevenlabs_music_model}"
        self._max_bytes = min(
            max(1024 * 1024, int(settings.max_music_response_bytes)),
            MAX_MUSIC_RESPONSE_BYTES,
        )

    def generate(self, req: MusicAudioRequest) -> MusicAudioResult:
        model_id = self.settings.elevenlabs_music_model
        url = "https://api.elevenlabs.io/v1/music"
        payload = build_elevenlabs_payload(req, model_id=model_id)

        start_ns = time.monotonic_ns()
        last_exc: Exception | None = None
        max_attempts = 2

        for attempt in range(1, max_attempts + 1):
            try:
                with build_provider_client(
                    self.settings.music_request_timeout_s,
                    max_bytes=self._max_bytes,
                    max_timeout_s=ELEVENLABS_MAX_TIMEOUT_S,
                ) as client:
                    resp = client.post(
                        url,
                        params={"output_format": "auto"},
                        headers={
                            "xi-api-key": str(self.settings.elevenlabs_api_key),
                            "Content-Type": "application/json",
                        },
                        json=payload,
                    )
                    resp.raise_for_status()
                    audio_bytes = read_bounded_bytes(resp, max_bytes=self._max_bytes)

                content_type = str(resp.headers.get("content-type", "audio/mpeg")).split(";", 1)[0]
                content_type = content_type.strip().lower() or "audio/mpeg"
                if content_type.startswith("application/json") or content_type.startswith("text/"):
                    raise ValueError("ElevenLabs returned non-audio response payload.")
                if not audio_bytes:
                    raise ValueError("ElevenLabs response contained empty audio bytes.")

                latency_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)

                # Derive duration from composition_plan chunks when present, else prompt estimate.
                comp_plan = payload.get("composition_plan")
                if isinstance(comp_plan, dict) and isinstance(comp_plan.get("chunks"), list):
                    total_ms = sum(int(c.get("duration_ms", 0)) for c in comp_plan["chunks"])
                    duration_s = round(max(3.0, total_ms / 1000.0), 2)
                    section_summary = " → ".join(
                        str(c.get("text", "")).splitlines()[0] for c in comp_plan["chunks"]
                    )
                else:
                    duration_s = round(
                        max(3.0, int(payload.get("music_length_ms", 15_000)) / 1000.0), 2
                    )
                    section_summary = None

                cost = round((duration_s / 60.0) * ELEVENLABS_COST_PER_MINUTE_USD, 4)
                sample_rate_hz = 48000 if model_id.startswith("music_v2") else 44100
                song_id = resp.headers.get("song-id")

                return MusicAudioResult(
                    audio_bytes=audio_bytes,
                    mime_type=content_type,
                    sample_rate_hz=sample_rate_hz,
                    channels=2,
                    duration_s=duration_s,
                    provider=f"elevenlabs:{model_id}",
                    model=model_id,
                    attempts=attempt,
                    latency_ms=latency_ms,
                    cost_estimate=cost,
                    structure_notes=section_summary,
                    external_song_id=str(song_id) if song_id else None,
                )
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                status_code = exc.response.status_code
                if status_code in (400, 401, 403, 404) or attempt == max_attempts:
                    raise RuntimeError(
                        sanitize_error_text(f"ElevenLabs Music API failed: HTTP {status_code}")
                    ) from exc
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                last_exc = exc
                if attempt == max_attempts:
                    if isinstance(exc, ValueError):
                        raise
                    raise RuntimeError(
                        sanitize_error_text(f"ElevenLabs Music API failed: {exc}")
                    ) from exc

        raise RuntimeError(sanitize_error_text(f"ElevenLabs Music API failed: {last_exc}"))


def select_music_audio_providers(settings: Settings) -> list[MusicAudioProvider]:
    """Return ordered music-generation audio providers for loops, instrumentals & song structure.

    Only returns providers whose API key is configured. Returns an empty list when no
    music-generation key is set (or MUSIC_PROVIDER is disabled), letting callers fall back
    cleanly to existing LLM and rule-based beat paths.
    """
    mode = settings.music_provider.strip().lower()
    if mode in ("disabled", "none", "off", "mock"):
        return []
    if mode == "lyria":
        return [LyriaMusicProvider(settings)] if settings.lyria_api_key else []
    if mode == "elevenlabs":
        return [ElevenLabsMusicProvider(settings)] if settings.elevenlabs_api_key else []

    # Default ("auto"): Gemini API (Lyria 3.5) primary, ElevenLabs (music_v2_5) failover
    chain: list[MusicAudioProvider] = []
    if settings.lyria_api_key:
        chain.append(LyriaMusicProvider(settings))
    if settings.elevenlabs_api_key:
        chain.append(ElevenLabsMusicProvider(settings))
    return chain
