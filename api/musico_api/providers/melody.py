from __future__ import annotations

import hashlib
import json
import logging
import time

import httpx

from musico_api.config import Settings
from musico_api.providers.base import MelodyProvider, MelodyRequest, MelodyResult, TokenUsage
from musico_api.providers.beat_fill import (
    FALLBACK_PROVIDER_NAME,
    _extract_gemini_usage,
    _extract_openai_usage,
)
from musico_api.providers.chords import parse_music21_key
from musico_api.providers.midi_utils import notes_to_midi_bytes, validate_note_list_json
from musico_api.providers.provider_status import (
    ProviderOutputError,
    build_gemini_generation_config,
    build_openai_chat_payload,
    build_provider_client,
    extract_gemini_response_text,
    openai_chat_completion_with_fallback,
    read_bounded_json,
    sanitize_error_text,
    summarize_provider_error,
)
from musico_api.providers.quality_gate import (
    MELODY_JSON_SCHEMA,
    evaluate_melody_quality,
    openai_strict_response_format,
)

logger = logging.getLogger(__name__)

_MELODY_SYSTEM_PROMPT = (
    "You compose memorable, singable MIDI melodies for a DAW. "
    "Match the JSON schema exactly. Stay in the requested key/scale, bar count, and "
    "time signature. Use phrasing with rests, mostly stepwise motion with occasional "
    "expressive leaps, cadences into the tonic, and dynamic velocities. "
    "Keep pitches in MIDI 48-84 unless the prompt demands otherwise."
)


def _beats_per_bar(time_signature: str) -> float:
    num_str, den_str = time_signature.split("/")
    return float(int(num_str) * (4.0 / int(den_str)))


def _build_melody_prompt(req: MelodyRequest, retry_feedback: str | None = None) -> str:
    max_beats = req.bars * _beats_per_bar(req.time_signature)
    base = (
        f"Melody: {req.bars} bars ({max_beats:g} beats) in {req.key}, "
        f"{req.bpm} BPM ({req.time_signature}). Vibe: {req.prompt[:180]}.\n"
        'Schema: {"notes":[{"pitch":int,"start":number,"duration":number,"velocity":number}]}\n'
        f"Hard rules: pitch 48..84 diatonic to {req.key}; 0<=start<{max_beats:g}; "
        "0<duration<=4; velocity 0.45..0.96; "
        f"{max(6, req.bars * 2)}..{max(24, req.bars * 10)} notes with rests and a tonic cadence."
    )
    if retry_feedback:
        base += f"\nCORRECTIVE_FEEDBACK: {retry_feedback[:220]}"
    return base


_NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404})
_MAX_PROVIDER_ATTEMPTS = 2


class OpenAIMelodyProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.name = f"openai:{settings.openai_model}"
        self.last_token_usage: TokenUsage | None = None

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_melody_prompt(req, retry_feedback)
        self.last_token_usage = None
        api_key = self.settings.openai_api_key
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        last_err: Exception | None = None
        for attempt in range(_MAX_PROVIDER_ATTEMPTS):
            try:
                with build_provider_client(
                    self.settings.openai_llm_timeout_s,
                    max_timeout_s=45.0,
                ) as client:

                    def _payload(model: str) -> dict:
                        return build_openai_chat_payload(
                            model,
                            messages=[
                                {"role": "system", "content": _MELODY_SYSTEM_PROMPT},
                                {"role": "user", "content": prompt},
                            ],
                            max_tokens=self.settings.llm_max_output_tokens_melody,
                            temperature=self.settings.llm_temperature,
                            response_format=openai_strict_response_format(
                                "melody_notes", MELODY_JSON_SCHEMA
                            ),
                        )

                    resp, model_used, used_fallback = openai_chat_completion_with_fallback(
                        client,
                        api_key=api_key,
                        primary_model=self.settings.openai_model,
                        make_payload=_payload,
                        fallback_model=self.settings.openai_fallback_model,
                        org_id=self.settings.openai_org_id,
                        project_id=self.settings.openai_project_id,
                        timeout_retries=1,
                        primary_read_timeout_s=self.settings.openai_llm_timeout_s,
                        fallback_read_timeout_s=min(15.0, self.settings.openai_llm_timeout_s),
                    )
                    if used_fallback:
                        self.name = f"openai:{model_used}"
                        logger.warning(
                            "OpenAI melody fell back from %s to %s",
                            self.settings.openai_model,
                            model_used,
                        )
                    data = read_bounded_json(resp)
                    self.last_token_usage = _extract_openai_usage(data)
                    if self.last_token_usage is not None:
                        logger.info(
                            "OpenAI melody (%s) tokens: prompt=%d completion=%d total=%d",
                            model_used,
                            self.last_token_usage.prompt_tokens,
                            self.last_token_usage.completion_tokens,
                            self.last_token_usage.total_tokens,
                        )
                    content = data["choices"][0]["message"]["content"]
                    if not content or not str(content).strip():
                        raise ProviderOutputError(
                            "OpenAI returned empty melody JSON.",
                            error_kind="empty_output",
                            parse_error_type="EmptyContentError",
                        )
                    return str(content)
            except ProviderOutputError:
                raise
            except httpx.TimeoutException as exc:
                last_err = exc
                break
            except httpx.HTTPStatusError as exc:
                last_err = exc
                if exc.response.status_code in _NON_RETRYABLE_STATUS_CODES:
                    break
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.25 * (2**attempt))
            except Exception as exc:
                last_err = exc
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.25 * (2**attempt))
        detail = summarize_provider_error(
            self.name,
            last_err or RuntimeError("unknown OpenAI melody failure"),
            secrets=(api_key,),
            timeout_budget_s=self.settings.openai_llm_timeout_s,
        )
        raise RuntimeError(f"OpenAI melody request failed: {detail}") from last_err


class GeminiMelodyProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.name = f"gemini:{settings.gemini_model}"
        self.last_token_usage: TokenUsage | None = None

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_melody_prompt(req, retry_feedback)
        self.last_token_usage = None
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        last_err: Exception | None = None
        for attempt in range(_MAX_PROVIDER_ATTEMPTS):
            try:
                with build_provider_client(self.settings.external_request_timeout_s) as client:
                    resp = client.post(
                        url,
                        params={"key": self.settings.gemini_api_key},
                        json={
                            "systemInstruction": {"parts": [{"text": _MELODY_SYSTEM_PROMPT}]},
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": build_gemini_generation_config(
                                self.settings.gemini_model,
                                max_output_tokens=self.settings.llm_max_output_tokens_melody,
                                temperature=self.settings.llm_temperature,
                                response_mime_type="application/json",
                            ),
                        },
                    )
                    resp.raise_for_status()
                    data = read_bounded_json(resp)
                    self.last_token_usage = _extract_gemini_usage(data)
                    if self.last_token_usage is not None:
                        logger.info(
                            "Gemini melody (%s) tokens: prompt=%d completion=%d total=%d",
                            self.settings.gemini_model,
                            self.last_token_usage.prompt_tokens,
                            self.last_token_usage.completion_tokens,
                            self.last_token_usage.total_tokens,
                        )
                    return extract_gemini_response_text(data, require_complete=True)
            except ProviderOutputError:
                raise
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
        raise RuntimeError(
            f"Gemini melody request failed: {sanitize_error_text(str(last_err))}"
        ) from last_err


class RuleBasedMockMelodyProvider:
    """Deterministic music-theory melody generator used in tests and when no LLM key is set."""

    name = FALLBACK_PROVIDER_NAME
    last_token_usage: TokenUsage | None = None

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
            dur = min(step * 0.85, max_beats - cursor)
            if dur <= 0.05:
                break

            # Leave natural breathing rests every ~4th phrase step on longer melodies
            if idx > 0 and idx % 5 == 4 and max_beats >= 8.0 and cursor + step < max_beats - 1.0:
                cursor += step * 0.5
                idx += 1
                continue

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


def select_melody_providers(settings: Settings) -> list[MelodyProvider]:
    """Return ordered failover chain for Melody generation."""
    mode = settings.llm_provider.strip().lower()
    if mode == "openai":
        if not settings.openai_api_key:
            raise RuntimeError("LLM_PROVIDER=openai requires OPENAI_API_KEY.")
        return [OpenAIMelodyProvider(settings)]
    if mode == "gemini":
        if not settings.gemini_api_key:
            raise RuntimeError("LLM_PROVIDER=gemini requires GEMINI_API_KEY.")
        return [GeminiMelodyProvider(settings)]
    if mode == "mock":
        return [RuleBasedMockMelodyProvider()]

    chain: list[MelodyProvider] = []
    if settings.openai_api_key:
        chain.append(OpenAIMelodyProvider(settings))
    if settings.gemini_api_key:
        chain.append(GeminiMelodyProvider(settings))
    chain.append(RuleBasedMockMelodyProvider())
    return chain


def select_melody_provider(settings: Settings) -> MelodyProvider:
    return select_melody_providers(settings)[0]


class MelodyGeneratorService:
    """Runs provider generation with Pydantic validation, retry-on-invalid, and MIDI export."""

    def __init__(self, provider: MelodyProvider, *, max_retries: int = 1) -> None:
        self.provider = provider
        self.max_retries = max(0, max_retries)

    def generate(self, req: MelodyRequest) -> MelodyResult:
        max_beats = req.bars * _beats_per_bar(req.time_signature)
        feedback: str | None = None
        last_error: Exception | None = None
        warnings: list[str] = []
        accum_usage: TokenUsage | None = None

        if self.provider.name == FALLBACK_PROVIDER_NAME:
            warnings.append(
                "Using built-in melody generator because no OPENAI_API_KEY "
                "or GEMINI_API_KEY is configured."
            )

        for attempt in range(1, self.max_retries + 2):
            raw_json = self.provider.generate_raw_json(req, retry_feedback=feedback)
            call_usage = getattr(self.provider, "last_token_usage", None)
            if isinstance(call_usage, TokenUsage):
                accum_usage = call_usage if accum_usage is None else accum_usage + call_usage
            try:
                notes = validate_note_list_json(raw_json, max_beats=max_beats)
                if self.provider.name not in (FALLBACK_PROVIDER_NAME, "mock"):
                    scale_pcs: list[int] = []
                    try:
                        parsed = parse_music21_key(req.key)
                        pitches = parsed.getScale().getPitches("C4", "B4")
                        scale_pcs = sorted({int(p.pitchClass) for p in pitches})
                    except Exception:
                        scale_pcs = []
                    note_dicts = [
                        {
                            "pitch": n.pitch,
                            "start": n.start,
                            "duration": n.duration,
                            "velocity": n.velocity,
                        }
                        for n in notes
                    ]
                    quality_failures = evaluate_melody_quality(
                        note_dicts,
                        bars=req.bars,
                        max_beats=max_beats,
                        scale_pcs=scale_pcs or None,
                    )
                    if quality_failures:
                        raise ProviderOutputError(
                            "Quality gate failed: " + "; ".join(quality_failures),
                            error_kind="quality_gate",
                            parse_error_type="QualityGateError",
                        )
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
                    token_usage=accum_usage,
                )
            except ValueError as exc:
                last_error = exc
                feedback = str(exc)[:220]

        raise ValueError(
            f"Melody validation failed after {self.max_retries + 1} attempts: {last_error}"
        ) from last_error
