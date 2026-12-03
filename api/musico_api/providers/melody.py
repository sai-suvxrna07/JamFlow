from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx

from musico_api.config import Settings
from musico_api.providers.base import MelodyProvider, MelodyRequest, MelodyResult
from musico_api.providers.chords import parse_music21_key
from musico_api.providers.midi_utils import notes_to_midi_bytes, validate_note_list_json


def _beats_per_bar(time_signature: str) -> float:
    num_str, den_str = time_signature.split("/")
    return float(int(num_str) * (4.0 / int(den_str)))


def _build_melody_prompt(req: MelodyRequest, retry_feedback: str | None = None) -> str:
    max_beats = req.bars * _beats_per_bar(req.time_signature)
    base = (
        f"Compose a catchy {req.bars}-bar melody ({max_beats:g} beats total) in {req.key} "
        f"at {req.bpm} BPM ({req.time_signature}) matching this prompt: {req.prompt!r}.\n"
        "Return ONLY valid JSON with shape:\n"
        '{"notes": [{"pitch": 60, "start": 0.0, "duration": 0.5, "velocity": 0.85}, ...]}\n'
        f"Rules: pitch is integer 48..84, start >= 0 and < {max_beats:g}, "
        "duration > 0 and <= 4, velocity in (0.2..1.0], at least 6 notes."
    )
    if retry_feedback:
        base += f"\nPrevious output failed validation: {retry_feedback}. Fix it strictly."
    return base


_NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404})
_MAX_PROVIDER_ATTEMPTS = 2


class OpenAIMelodyProvider:
    name = "openai"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_melody_prompt(req, retry_feedback)
        last_err: Exception | None = None
        for attempt in range(_MAX_PROVIDER_ATTEMPTS):
            try:
                with httpx.Client(timeout=self.settings.external_request_timeout_s) as client:
                    resp = client.post(
                        "https://api.openai.com/v1/chat/completions",
                        headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
                        json={
                            "model": self.settings.openai_model,
                            "response_format": {"type": "json_object"},
                            "messages": [
                                {
                                    "role": "system",
                                    "content": "You compose MIDI melodies as strict JSON only.",
                                },
                                {"role": "user", "content": prompt},
                            ],
                            "temperature": 0.7,
                        },
                    )
                    resp.raise_for_status()
                    data: dict[str, Any] = resp.json()
                    return str(data["choices"][0]["message"]["content"])
            except httpx.HTTPStatusError as exc:
                last_err = exc
                if exc.response.status_code in _NON_RETRYABLE_STATUS_CODES:
                    break
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.5 * (2**attempt))
            except Exception as exc:
                last_err = exc
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.5 * (2**attempt))
        raise RuntimeError(f"OpenAI melody request failed: {last_err}") from last_err


class GeminiMelodyProvider:
    name = "gemini"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_melody_prompt(req, retry_feedback)
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        last_err: Exception | None = None
        for attempt in range(_MAX_PROVIDER_ATTEMPTS):
            try:
                with httpx.Client(timeout=self.settings.external_request_timeout_s) as client:
                    resp = client.post(
                        url,
                        params={"key": self.settings.gemini_api_key},
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"responseMimeType": "application/json"},
                        },
                    )
                    resp.raise_for_status()
                    data: dict[str, Any] = resp.json()
                    return str(data["candidates"][0]["content"]["parts"][0]["text"])
            except httpx.HTTPStatusError as exc:
                last_err = exc
                if exc.response.status_code in _NON_RETRYABLE_STATUS_CODES:
                    break
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.5 * (2**attempt))
            except Exception as exc:
                last_err = exc
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.5 * (2**attempt))
        raise RuntimeError(f"Gemini melody request failed: {last_err}") from last_err


class RuleBasedMockMelodyProvider:
    """Deterministic music-theory melody generator used in tests and when no LLM key is set."""

    name = "mock"

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str:
        del retry_feedback
        parsed_key = parse_music21_key(req.key)
        scale_pitches = parsed_key.getScale().getPitches("C4", "C6")
        midi_scale = [int(p.midi) for p in scale_pitches] or [60, 62, 64, 65, 67, 69, 71, 72]

        seed = hashlib.sha256(f"{req.prompt}|{req.key}|{req.bpm}|{req.bars}".encode()).digest()
        prompt_lower = req.prompt.lower()

        if any(
            word in prompt_lower for word in ("fast", "arp", "techno", "energetic", "synthwave")
        ):
            rhythm = [0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 1.0]
        elif any(word in prompt_lower for word in ("ambient", "slow", "ballad", "chill", "lofi")):
            rhythm = [1.5, 0.5, 1.0, 1.0, 2.0]
        elif any(word in prompt_lower for word in ("jazz", "swing", "funk", "groove")):
            rhythm = [0.75, 0.25, 0.5, 0.5, 1.0, 1.0]
        else:
            rhythm = [0.5, 0.5, 1.0, 0.5, 0.5, 1.0]

        max_beats = req.bars * _beats_per_bar(req.time_signature)
        notes: list[dict[str, float | int]] = []
        cursor = 0.0
        idx = 0
        scale_pos = seed[0] % min(5, len(midi_scale))

        while cursor < max_beats - 0.001:
            step = rhythm[idx % len(rhythm)]
            dur = min(step * 0.9, max_beats - cursor)
            if dur <= 0.05:
                break

            # Contour driven by prompt hash so distinct prompts produce distinct melodies.
            delta_byte = seed[(idx + 1) % len(seed)]
            step_move = (delta_byte % 5) - 2  # -2 .. +2 scale degrees
            scale_pos = max(0, min(len(midi_scale) - 1, scale_pos + step_move))
            # Resolve final note cleanly to tonic.
            if cursor + step >= max_beats - 0.001:
                scale_pos = 0

            velocity = round(0.7 + ((seed[(idx + 3) % len(seed)] % 25) / 100.0), 2)
            notes.append(
                {
                    "pitch": midi_scale[scale_pos],
                    "start": round(cursor, 4),
                    "duration": round(dur, 4),
                    "velocity": min(1.0, velocity),
                }
            )
            cursor += step
            idx += 1

        return json.dumps({"notes": notes})


def select_melody_provider(settings: Settings) -> MelodyProvider:
    mode = settings.llm_provider.strip().lower()
    if mode == "openai":
        if not settings.openai_api_key:
            raise RuntimeError("LLM_PROVIDER=openai requires OPENAI_API_KEY.")
        return OpenAIMelodyProvider(settings)
    if mode == "gemini":
        if not settings.gemini_api_key:
            raise RuntimeError("LLM_PROVIDER=gemini requires GEMINI_API_KEY.")
        return GeminiMelodyProvider(settings)
    if mode == "mock":
        return RuleBasedMockMelodyProvider()

    # auto mode: prefer configured live provider, otherwise deterministic mock fallback.
    if settings.openai_api_key:
        return OpenAIMelodyProvider(settings)
    if settings.gemini_api_key:
        return GeminiMelodyProvider(settings)
    return RuleBasedMockMelodyProvider()


class MelodyGeneratorService:
    """Runs provider generation with Pydantic validation, retry-on-invalid, and MIDI export."""

    def __init__(self, provider: MelodyProvider, *, max_retries: int = 2) -> None:
        self.provider = provider
        self.max_retries = max_retries

    def generate(self, req: MelodyRequest) -> MelodyResult:
        max_beats = req.bars * _beats_per_bar(req.time_signature)
        feedback: str | None = None
        last_error: Exception | None = None
        warnings: list[str] = []

        if self.provider.name == "mock":
            warnings.append(
                "Using deterministic mock melody provider because no OPENAI_API_KEY "
                "or GEMINI_API_KEY is configured."
            )

        for attempt in range(1, self.max_retries + 2):
            raw_json = self.provider.generate_raw_json(req, retry_feedback=feedback)
            try:
                notes = validate_note_list_json(raw_json, max_beats=max_beats)
                midi_bytes = notes_to_midi_bytes(
                    notes,
                    bpm=req.bpm,
                    time_signature=req.time_signature,
                    track_name=f"AI: {req.prompt[:32]}",
                )
                return MelodyResult(
                    notes=notes,
                    midi_bytes=midi_bytes,
                    provider=self.provider.name,
                    attempts=attempt,
                    warnings=warnings,
                )
            except ValueError as exc:
                last_error = exc
                feedback = str(exc)

        raise ValueError(
            f"Melody validation failed after {self.max_retries + 1} attempts: {last_error}"
        )
