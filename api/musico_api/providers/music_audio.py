from __future__ import annotations

import base64
import binascii
import ipaddress
import logging
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import urlparse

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
# - Suno (unofficial suno-api): credit-based / unknown USD; treat as $0.00 estimate
LYRIA_FULL_SONG_COST_USD = 0.08
LYRIA_CLIP_COST_USD = 0.04
ELEVENLABS_COST_PER_MINUTE_USD = 0.15
SUNO_COST_ESTIMATE_USD = 0.0

ELEVENLABS_MIN_CHUNK_MS = 3_000
ELEVENLABS_MAX_CHUNK_MS = 120_000
ELEVENLABS_MIN_TOTAL_MS = 3_000
ELEVENLABS_MAX_TOTAL_MS = 600_000
ELEVENLABS_MAX_CHUNKS = 30
ELEVENLABS_MAX_PROMPT_CHARS = 4_100

LYRIA_MAX_TIMEOUT_S = 90.0
ELEVENLABS_MAX_TIMEOUT_S = 90.0
SUNO_MAX_TIMEOUT_S = 120.0
SUNO_MAX_POLL_ATTEMPTS = 40
SUNO_READY_STATUSES = frozenset({"streaming", "complete"})
SUNO_ERROR_STATUSES = frozenset({"error", "failed"})
SUNO_AUDIO_HOST_SUFFIXES = (".suno.ai",)
SUNO_MAX_TITLE_CHARS = 80
SUNO_MAX_TAGS_CHARS = 120
SUNO_MAX_LYRICS_CHARS = 2_500
SUNO_MAX_PROMPT_CHARS = 2_500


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
    lyrics: str | None = None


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


def suno_configured(settings: Settings) -> bool:
    """True when a self-hosted suno-api base URL is configured (cookie stays on that service)."""
    return bool(settings.suno_api_base_url and str(settings.suno_api_base_url).strip())


def build_suno_auth_headers(settings: Settings) -> dict[str, str]:
    """Optional shared-secret headers for a lock in front of suno-api.

    Never includes SUNO_COOKIE.
    """
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
    if settings.suno_api_key:
        headers["Authorization"] = f"Bearer {settings.suno_api_key}"
        headers["X-API-Key"] = str(settings.suno_api_key)
    return headers


def build_suno_tags(req: MusicAudioRequest) -> str:
    """Style tags for suno-api custom_generate (genre / style only; BPM+key go in the prompt)."""
    style_desc = (req.style_label or req.genre or "instrumental").strip()
    parts = [style_desc]
    if req.instrumental:
        parts.append("instrumental")
    tags = ", ".join(p for p in parts if p)
    return tags[:SUNO_MAX_TAGS_CHARS]


def build_suno_prompt(req: MusicAudioRequest) -> tuple[str, bool]:
    """Return (prompt_or_lyrics, use_custom_mode).

    Custom mode is used when style tags or lyrics are present so BPM/key/genre
    and optional custom lyrics map cleanly onto /api/custom_generate.
    """
    lyrics = (req.lyrics or "").strip()
    if lyrics:
        return lyrics[:SUNO_MAX_LYRICS_CHARS], True

    style_desc = req.style_label or req.genre
    parts = [
        req.prompt.strip(),
        f"{req.bpm} BPM",
        f"key of {req.key}",
        f"{req.time_signature} time",
        f"{style_desc} arrangement",
    ]
    if req.instrumental:
        parts.append("instrumental only, no vocals")
    if len(req.sections) > 1:
        parts.append("structure: " + " → ".join(sec.name for sec in req.sections[:12]))
    prompt = ". ".join(p for p in parts if p)
    return prompt[:SUNO_MAX_PROMPT_CHARS], True


def build_suno_title(req: MusicAudioRequest) -> str:
    style_desc = (req.style_label or req.genre or "Jam").strip()
    title = f"{style_desc} · {req.bpm} BPM · {req.key}"
    return title[:SUNO_MAX_TITLE_CHARS]


def build_suno_generate_payload(
    req: MusicAudioRequest,
    *,
    model: str,
    wait_audio: bool = False,
) -> dict[str, Any]:
    """Build POST /api/custom_generate JSON for gcui-art/suno-api."""
    prompt, _custom = build_suno_prompt(req)
    return {
        "prompt": prompt,
        "tags": build_suno_tags(req),
        "title": build_suno_title(req),
        "make_instrumental": bool(req.instrumental and not (req.lyrics or "").strip()),
        "model": model,
        "wait_audio": wait_audio,
    }


def _host_allowed_for_suno_audio(hostname: str, *, extra_hosts: set[str]) -> bool:
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return False
    if host in extra_hosts:
        return True
    return any(host == suffix[1:] or host.endswith(suffix) for suffix in SUNO_AUDIO_HOST_SUFFIXES)


def _hostname_resolves_to_public_ip(hostname: str) -> bool:
    """Reject hosts that resolve to loopback / private / link-local / metadata addresses."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ValueError("Suno audio URL host could not be resolved.") from exc
    if not infos:
        raise ValueError("Suno audio URL host could not be resolved.")
    saw_ip = False
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        saw_ip = True
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return saw_ip


def validate_suno_audio_url(url: str, *, allowed_hosts: set[str] | None = None) -> str:
    """Validate an upstream Suno audio URL before server-side fetch (SSRF guard)."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Suno response did not include an audio URL.")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError("Suno audio URL must use https.")
    if parsed.username or parsed.password:
        raise ValueError("Suno audio URL must not include credentials.")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Suno audio URL is missing a hostname.")
    host_lower = hostname.lower().rstrip(".")
    if host_lower in {"localhost", "metadata.google.internal"}:
        raise ValueError("Suno audio URL host is not allowed.")
    # Literal IP hostnames must themselves be public (checked before allowlist).
    try:
        ip = ipaddress.ip_address(host_lower)
    except ValueError:
        ip = None
    if ip is not None:
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError("Suno audio URL resolves to a blocked address.")
    extras = {h.lower().rstrip(".") for h in (allowed_hosts or set()) if h}
    if not _host_allowed_for_suno_audio(host_lower, extra_hosts=extras):
        raise ValueError("Suno audio URL host is not allowlisted.")
    if ip is None and not _hostname_resolves_to_public_ip(host_lower):
        raise ValueError("Suno audio URL resolves to a blocked address.")
    return raw


def _parse_suno_clip_list(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("data", "clips", "songs"):
            nested = data.get(key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
        # Single clip object
        if data.get("id") or data.get("audio_url"):
            return [data]
    raise ValueError("Suno API returned an unexpected clip payload.")


def _pick_ready_suno_clip(clips: list[dict[str, Any]]) -> dict[str, Any] | None:
    ready: list[dict[str, Any]] = []
    errors = 0
    for clip in clips:
        status = str(clip.get("status") or "").strip().lower()
        if status in SUNO_ERROR_STATUSES:
            errors += 1
            continue
        audio_url = clip.get("audio_url")
        if status in SUNO_READY_STATUSES and isinstance(audio_url, str) and audio_url.strip():
            ready.append(clip)
    if ready:
        # Prefer complete over streaming when both exist.
        complete = [
            c for c in ready if str(c.get("status") or "").strip().lower() == "complete"
        ]
        return complete[0] if complete else ready[0]
    if clips and errors == len(clips):
        messages = [
            str(c.get("error_message") or c.get("status") or "error")
            for c in clips
            if isinstance(c, dict)
        ]
        detail = sanitize_error_text("; ".join(messages[:3]) or "all clips failed")
        raise RuntimeError(f"Suno generation failed: {detail}")
    return None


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


class SunoMusicProvider:
    """Unofficial self-hosted suno-api (gcui-art) music provider.

    Submits to ``/api/custom_generate`` with ``wait_audio=false``, then polls
    ``/api/get`` with bounded backoff. Audio bytes are fetched server-side after
    SSRF validation (https + allowlisted hosts + public DNS). The Suno account
    cookie never lives in musico-api — only ``SUNO_API_BASE_URL`` (+ optional
    shared secret) is configured here.
    """

    def __init__(self, settings: Settings) -> None:
        if not suno_configured(settings):
            raise RuntimeError("SUNO_API_BASE_URL is not configured.")
        self.settings = settings
        self.name = f"suno:{settings.suno_model}"
        self._base = str(settings.suno_api_base_url).rstrip("/")
        self._max_bytes = min(
            max(1024 * 1024, int(settings.max_music_response_bytes)),
            MAX_MUSIC_RESPONSE_BYTES,
        )
        parsed = urlparse(self._base if "://" in self._base else f"https://{self._base}")
        self._allowed_audio_hosts: set[str] = set()
        if parsed.hostname:
            self._allowed_audio_hosts.add(parsed.hostname.lower().rstrip("."))

    def _request_timeout_s(self) -> float:
        return min(
            max(5.0, float(self.settings.music_request_timeout_s)),
            SUNO_MAX_TIMEOUT_S,
        )

    def _poll_budget_s(self) -> float:
        return min(
            max(5.0, float(self.settings.suno_poll_timeout_s)),
            SUNO_MAX_TIMEOUT_S,
        )

    def _poll_interval_s(self) -> float:
        return min(max(1.0, float(self.settings.suno_poll_interval_s)), 10.0)

    def _submit(self, client: httpx.Client, payload: dict[str, Any]) -> list[dict[str, Any]]:
        resp = client.post(
            f"{self._base}/api/custom_generate",
            headers=build_suno_auth_headers(self.settings),
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        # custom_generate may return a list directly (not always object-wrapped)
        if isinstance(data, list):
            clips = _parse_suno_clip_list(data)
        elif isinstance(data, dict):
            if data.get("error"):
                raise RuntimeError(
                    sanitize_error_text(f"Suno API error: {data.get('error')}")
                )
            clips = _parse_suno_clip_list(data)
        else:
            raise ValueError("Suno API returned an unexpected generate payload.")
        if not clips:
            raise ValueError("Suno API returned no clips.")
        return clips

    def _poll_clips(self, client: httpx.Client, clip_ids: list[str]) -> dict[str, Any]:
        ids = ",".join(clip_ids)
        deadline = time.monotonic() + self._poll_budget_s()
        interval = self._poll_interval_s()
        last_clips: list[dict[str, Any]] = []
        attempts = 0

        while attempts < SUNO_MAX_POLL_ATTEMPTS and time.monotonic() < deadline:
            attempts += 1
            resp = client.get(
                f"{self._base}/api/get",
                params={"ids": ids},
                headers=build_suno_auth_headers(self.settings),
            )
            resp.raise_for_status()
            data = resp.json()
            last_clips = _parse_suno_clip_list(data)
            ready = _pick_ready_suno_clip(last_clips)
            if ready is not None:
                return ready
            # Bounded exponential-ish backoff: interval → min(interval*1.4, 8s)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sleep_for = min(interval, remaining)
            time.sleep(sleep_for)
            interval = min(interval * 1.4, 8.0)

        raise RuntimeError(
            sanitize_error_text(
                f"Suno generation timed out after {self._poll_budget_s():g}s "
                f"({attempts} polls, {len(last_clips)} clips)."
            )
        )

    def _fetch_audio_bytes(self, client: httpx.Client, audio_url: str) -> tuple[bytes, str]:
        safe_url = validate_suno_audio_url(
            audio_url, allowed_hosts=self._allowed_audio_hosts
        )
        resp = client.get(safe_url, headers={"Accept": "audio/*,application/octet-stream,*/*"})
        resp.raise_for_status()
        audio_bytes = read_bounded_bytes(resp, max_bytes=self._max_bytes)
        if not audio_bytes:
            raise ValueError("Suno audio URL returned empty bytes.")
        content_type = str(resp.headers.get("content-type", "audio/mpeg")).split(";", 1)[0]
        content_type = content_type.strip().lower() or "audio/mpeg"
        if content_type.startswith("application/json") or content_type.startswith("text/"):
            raise ValueError("Suno audio URL returned a non-audio payload.")
        if content_type == "audio/mp3":
            content_type = "audio/mpeg"
        if not content_type.startswith("audio/") and content_type not in {
            "application/octet-stream",
            "binary/octet-stream",
        }:
            # Some CDNs omit a useful content-type; accept octet-stream, otherwise require audio/*.
            raise ValueError("Suno audio URL returned a non-audio content type.")
        if content_type in {"application/octet-stream", "binary/octet-stream"}:
            content_type = "audio/mpeg"
        return audio_bytes, content_type

    def generate(self, req: MusicAudioRequest) -> MusicAudioResult:
        model_id = self.settings.suno_model
        payload = build_suno_generate_payload(req, model=model_id, wait_audio=False)
        start_ns = time.monotonic_ns()
        last_exc: Exception | None = None
        max_attempts = 2

        for attempt in range(1, max_attempts + 1):
            try:
                with build_provider_client(
                    self._request_timeout_s(),
                    max_bytes=self._max_bytes,
                    max_timeout_s=SUNO_MAX_TIMEOUT_S,
                ) as client:
                    clips = self._submit(client, payload)
                    ready = _pick_ready_suno_clip(clips)
                    if ready is None:
                        clip_ids = [
                            str(c["id"])
                            for c in clips
                            if isinstance(c.get("id"), (str, int)) and str(c["id"]).strip()
                        ]
                        if not clip_ids:
                            raise ValueError("Suno API returned clips without ids.")
                        ready = self._poll_clips(client, clip_ids)

                    audio_url = ready.get("audio_url")
                    if not isinstance(audio_url, str) or not audio_url.strip():
                        raise ValueError("Suno clip was ready but missing audio_url.")
                    audio_bytes, mime_type = self._fetch_audio_bytes(client, audio_url)

                latency_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
                raw_duration = ready.get("duration")
                try:
                    duration_s = float(raw_duration) if raw_duration is not None else 0.0
                except (TypeError, ValueError):
                    duration_s = 0.0
                if duration_s <= 0:
                    duration_s = estimate_duration_seconds(
                        req.song_bars, req.bpm, req.time_signature
                    )

                structure_notes = None
                tags = ready.get("tags")
                title = ready.get("title")
                note_parts = [p for p in (title, tags) if isinstance(p, str) and p.strip()]
                if note_parts:
                    structure_notes = " · ".join(note_parts)

                song_id = ready.get("id")
                return MusicAudioResult(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    sample_rate_hz=44100,
                    channels=2,
                    duration_s=round(max(3.0, duration_s), 2),
                    provider=f"suno:{model_id}",
                    model=model_id,
                    attempts=attempt,
                    latency_ms=latency_ms,
                    cost_estimate=SUNO_COST_ESTIMATE_USD,
                    structure_notes=structure_notes,
                    external_song_id=str(song_id) if song_id is not None else None,
                    warnings=[
                        "Suno is wired through an unofficial self-hosted API that may "
                        "break or violate Suno terms; cookies expire and credits are limited."
                    ],
                )
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                status_code = exc.response.status_code
                if status_code in (400, 401, 403, 404) or attempt == max_attempts:
                    raise RuntimeError(
                        sanitize_error_text(f"Suno API request failed: HTTP {status_code}")
                    ) from exc
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                last_exc = exc
                if attempt == max_attempts:
                    if isinstance(exc, ValueError):
                        raise
                    raise RuntimeError(
                        sanitize_error_text(f"Suno API request failed: {exc}")
                    ) from exc

        raise RuntimeError(sanitize_error_text(f"Suno API request failed: {last_exc}"))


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

    Only returns providers whose keys/URLs are configured. Returns an empty list when none
    are set (or MUSIC_PROVIDER is disabled), letting callers fall back cleanly to existing
    LLM and rule-based beat paths.

    Auto order: Suno (if ``SUNO_API_BASE_URL``) → Lyria → ElevenLabs.
    """
    mode = settings.music_provider.strip().lower()
    if mode in ("disabled", "none", "off", "mock"):
        return []
    if mode == "suno":
        return [SunoMusicProvider(settings)] if suno_configured(settings) else []
    if mode == "lyria":
        return [LyriaMusicProvider(settings)] if settings.lyria_api_key else []
    if mode == "elevenlabs":
        return [ElevenLabsMusicProvider(settings)] if settings.elevenlabs_api_key else []

    # Default ("auto"): Suno → Lyria 3.5 → ElevenLabs music_v2_5
    chain: list[MusicAudioProvider] = []
    if suno_configured(settings):
        chain.append(SunoMusicProvider(settings))
    if settings.lyria_api_key:
        chain.append(LyriaMusicProvider(settings))
    if settings.elevenlabs_api_key:
        chain.append(ElevenLabsMusicProvider(settings))
    return chain
