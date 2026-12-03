from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from musico_api.config import Settings
from musico_api.providers.context import AnalyzedProjectContext, beats_per_bar_for_sig

BeatRole = Literal["drums", "bass", "chords", "lead", "arp", "pad"]
FillMode = Literal["vertical", "horizontal"]

ESTIMATED_LLM_BEAT_FILL_COST_USD = 0.0012

ROLE_MIXER_INSERT: dict[str, int] = {
    "drums": 1,
    "bass": 5,
    "chords": 6,
    "lead": 7,
    "arp": 8,
    "pad": 9,
}

ROLE_COLOR: dict[str, str] = {
    "drums": "#f97316",
    "bass": "#a78bfa",
    "chords": "#2dd4bf",
    "lead": "#38bdf8",
    "arp": "#facc15",
    "pad": "#fb7185",
}


class GeneratedStepModel(BaseModel):
    model_config = ConfigDict(extra="ignore")
    active: bool = False
    velocity: float = Field(default=0.85, ge=0.05, le=1.0)
    pitch_offset: int = Field(default=0, ge=-24, le=24)


class GeneratedNoteModel(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pitch: int = Field(ge=24, le=108)
    start: float = Field(ge=0.0)
    duration: float = Field(gt=0.0, le=16.0)
    velocity: float = Field(default=0.85, ge=0.05, le=1.0)


class GeneratedChannelPartModel(BaseModel):
    model_config = ConfigDict(extra="ignore")
    role: BeatRole
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["synth", "fm_synth", "drum_kit", "sampler"]
    color: str = Field(default="#38bdf8", min_length=4, max_length=24)
    instrument_json: dict[str, Any] = Field(default_factory=dict)
    mixer_insert_index: int = Field(default=1, ge=0, le=16)
    steps: list[GeneratedStepModel] = Field(default_factory=list)
    notes: list[GeneratedNoteModel] = Field(default_factory=list)


class RawBeatFillPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pattern_name: str = Field(default="AI Pattern", min_length=1, max_length=120)
    swing: float = Field(default=0.0, ge=0.0, le=0.75)
    parts: list[GeneratedChannelPartModel] = Field(min_length=1, max_length=10)


@dataclass(frozen=True)
class BeatFillRequest:
    mode: Literal["beat", "fill"]
    prompt: str
    genre: str
    key: str
    bpm: int
    bars: int
    time_signature: str
    scale_lock: bool
    target_roles: list[str]
    fill_mode: FillMode = "vertical"
    context: AnalyzedProjectContext | None = None


@dataclass(frozen=True)
class BeatFillResult:
    pattern_name: str
    step_count: int
    length_beats: float
    swing: float
    parts: list[dict[str, Any]]
    provider: str
    attempts: int
    latency_ms: int
    cost_estimate: float
    warnings: list[str] = field(default_factory=list)


class BeatFillProvider(Protocol):
    name: str

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str: ...


def _snap_pitch_to_scale(pitch: int, scale_pcs: list[int]) -> int:
    if not scale_pcs:
        return max(24, min(108, pitch))
    pc = pitch % 12
    if pc in scale_pcs:
        return max(24, min(108, pitch))
    best_pitch = pitch
    best_dist = 99
    for delta in (-1, 1, -2, 2, -3, 3):
        cand = pitch + delta
        if 24 <= cand <= 108 and (cand % 12) in scale_pcs and abs(delta) < best_dist:
            best_pitch = cand
            best_dist = abs(delta)
    return max(24, min(108, best_pitch))


def validate_and_normalize_beat_fill(
    raw_json: str,
    *,
    bars: int,
    time_signature: str,
    scale_pcs: list[int],
    scale_lock: bool,
) -> tuple[dict[str, Any], list[str]]:
    """Strictly validate raw JSON into normalized channel parts clamped to bar bounds."""
    text = raw_json.strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()

    try:
        parsed_obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON syntax: {exc}") from exc

    try:
        model = RawBeatFillPayload.model_validate(parsed_obj)
    except ValidationError as exc:
        raise ValueError(f"Schema validation failed: {exc.errors()[0]['msg']}") from exc

    bpb = beats_per_bar_for_sig(time_signature)
    max_beats = round(bars * bpb, 4)
    step_count = max(16, min(64, int(round(max_beats * 4))))
    warnings: list[str] = []

    normalized_parts: list[dict[str, Any]] = []
    for part in model.parts:
        # Normalize step array to exact step_count
        steps = [s.model_dump() for s in part.steps[:step_count]]
        if len(steps) < step_count:
            steps.extend(
                {"active": False, "velocity": 0.85, "pitch_offset": 0}
                for _ in range(step_count - len(steps))
            )

        # Clamp notes to [0, max_beats] and apply optional scale lock for melodic/harmonic parts
        norm_notes: list[dict[str, Any]] = []
        for n in part.notes:
            if n.start >= max_beats:
                warnings.append(f"Trimmed out-of-range note at beat {n.start:.2f} in {part.name}.")
                continue
            dur = min(n.duration, max(0.0625, max_beats - n.start))
            pitch = n.pitch
            if scale_lock and part.role != "drums":
                snapped = _snap_pitch_to_scale(pitch, scale_pcs)
                if snapped != pitch:
                    pitch = snapped
            norm_notes.append(
                {
                    "pitch": int(pitch),
                    "start": round(float(n.start), 4),
                    "duration": round(float(dur), 4),
                    "velocity": round(float(n.velocity), 3),
                }
            )

        has_activity = any(s["active"] for s in steps) or len(norm_notes) > 0
        if not has_activity:
            raise ValueError(f"Generated part '{part.name}' has neither active steps nor notes.")

        normalized_parts.append(
            {
                "role": part.role,
                "name": part.name,
                "kind": part.kind,
                "color": part.color or ROLE_COLOR.get(part.role, "#38bdf8"),
                "instrument_json": part.instrument_json,
                "mixer_insert_index": part.mixer_insert_index,
                "steps": steps,
                "notes": norm_notes,
            }
        )

    return (
        {
            "pattern_name": model.pattern_name,
            "step_count": step_count,
            "length_beats": max_beats,
            "swing": round(float(model.swing), 3),
            "parts": normalized_parts,
        },
        warnings,
    )


def _build_beat_fill_prompt(req: BeatFillRequest, retry_feedback: str | None = None) -> str:
    bpb = beats_per_bar_for_sig(req.time_signature)
    max_beats = req.bars * bpb
    step_count = max(16, min(64, int(round(max_beats * 4))))
    ctx_line = req.context.summary_text if req.context else f"Key: {req.key}, BPM: {req.bpm}"
    roles_line = ", ".join(req.target_roles)
    prompt = (
        f"You are Musico AI Studio generating editable DAW tracks ({req.mode}, "
        f"fill_mode={req.fill_mode}).\n"
        f"Musical Context: {ctx_line}\n"
        f"Genre/Style: {req.genre}. User Prompt: {req.prompt!r}.\n"
        f"Generate {req.bars} bars ({max_beats:g} beats, {step_count} 16th steps) "
        f"covering roles: [{roles_line}].\n"
        "Return ONLY valid JSON with shape:\n"
        '{"pattern_name": "...", "swing": 0.0, "parts": [{'
        '"role": "drums|bass|chords|lead|arp|pad", "name": "...", '
        '"kind": "sampler|synth|fm_synth|drum_kit", "color": "#f97316", '
        '"instrument_json": {}, "mixer_insert_index": 1, '
        '"steps": [{"active": true, "velocity": 0.9, "pitch_offset": 0}], '
        '"notes": [{"pitch": 60, "start": 0.0, "duration": 0.5, "velocity": 0.85}]}]}\n'
        f"Every part must have active steps or notes within 0 <= start < {max_beats:g}."
    )
    if retry_feedback:
        prompt += f"\nPrevious output failed validation: {retry_feedback}. Fix strictly."
    return prompt


_NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404})
_MAX_PROVIDER_ATTEMPTS = 2


class OpenAIBeatFillProvider:
    name = "openai"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_beat_fill_prompt(req, retry_feedback)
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
                                    "content": (
                                        "You are a DAW producer outputting strict JSON only."
                                    ),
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
                    time.sleep(0.4 * (2**attempt))
            except Exception as exc:
                last_err = exc
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.4 * (2**attempt))
        raise RuntimeError(f"OpenAI beat/fill request failed: {last_err}") from last_err


class GeminiBeatFillProvider:
    name = "gemini"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_beat_fill_prompt(req, retry_feedback)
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
                    time.sleep(0.4 * (2**attempt))
            except Exception as exc:
                last_err = exc
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.4 * (2**attempt))
        raise RuntimeError(f"Gemini beat/fill request failed: {last_err}") from last_err


def _steps_from_hits(step_count: int, hits: set[int], base_vel: float = 0.88) -> list[dict]:
    out = []
    for i in range(step_count):
        local = i % 16
        active = local in hits or i in hits
        vel = base_vel if local % 4 == 0 else max(0.55, base_vel - 0.12)
        out.append({"active": active, "velocity": round(vel, 2), "pitch_offset": 0})
    return out


class RuleBasedMockBeatFillProvider:
    """Deterministic genre- & context-aware Beat Maker and Fill provider (zero-key fallback)."""

    name = "mock"

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
        del retry_feedback
        bpb = beats_per_bar_for_sig(req.time_signature)
        max_beats = round(req.bars * bpb, 4)
        step_count = max(16, min(64, int(round(max_beats * 4))))

        seed = hashlib.sha256(
            f"{req.mode}|{req.fill_mode}|{req.genre}|{req.prompt}|{req.key}|{req.bpm}|{req.bars}".encode()
        ).digest()
        style = f"{req.genre} {req.prompt}".lower()

        if any(w in style for w in ("house", "techno", "edm", "dance", "club")):
            kick_hits = {0, 4, 8, 12}
            snare_hits = {4, 12}
            hat_hits = {2, 6, 10, 14}
            swing = 0.06
        elif any(w in style for w in ("trap", "drill", "808", "hip", "boom")):
            kick_hits = {0, 6, 10} if seed[0] % 2 == 0 else {0, 7, 10}
            snare_hits = {4, 12}
            hat_hits = {0, 2, 3, 4, 6, 8, 10, 11, 12, 14, 15}
            swing = 0.12
        elif any(w in style for w in ("lofi", "chill", "jazz", "neo", "soul")):
            kick_hits = {0, 7, 10}
            snare_hits = {4, 12}
            hat_hits = {0, 2, 4, 6, 8, 10, 12, 14}
            swing = 0.22
        elif any(w in style for w in ("dnb", "drum", "jungle", "break")):
            kick_hits = {0, 10}
            snare_hits = {4, 12, 15}
            hat_hits = set(range(0, 16, 2))
            swing = 0.04
        elif any(w in style for w in ("afro", "reggae", "latin")):
            kick_hits = {0, 3, 6, 10, 12}
            snare_hits = {4, 11}
            hat_hits = {2, 6, 10, 14}
            swing = 0.14
        else:
            kick_hits = {0, 8, 10}
            snare_hits = {4, 12}
            hat_hits = {0, 2, 4, 6, 8, 10, 12, 14}
            swing = 0.08

        # Horizontal fill adds a turnaround fill on the last bar
        if req.mode == "fill" and req.fill_mode == "horizontal" and step_count >= 16:
            last_bar_start = step_count - 16
            snare_hits = set(snare_hits) | {last_bar_start + 13, last_bar_start + 14}

        ctx = req.context
        bar_chords = ctx.bar_chords if ctx and ctx.bar_chords else []
        scale_pcs = ctx.scale_pitch_classes if ctx else [0, 2, 4, 5, 7, 9, 11]

        def root_for_bar(bar_idx: int) -> int:
            if bar_chords:
                return bar_chords[bar_idx % len(bar_chords)].root_midi
            # Default diatonic progression in octave 2 (36..47)
            deg_offsets = [0, 7, 9, 5]
            base = 36 + (scale_pcs[0] if scale_pcs else 0)
            return base + deg_offsets[bar_idx % len(deg_offsets)]

        parts: list[dict[str, Any]] = []
        roles = req.target_roles or ["drums", "bass"]

        if "drums" in roles:
            parts.extend(
                [
                    {
                        "role": "drums",
                        "name": "AI Kick",
                        "kind": "sampler",
                        "color": "#f97316",
                        "instrument_json": {"sampleUrl": "/samples/kick-punch.wav", "rootNote": 60},
                        "mixer_insert_index": 1,
                        "steps": _steps_from_hits(step_count, kick_hits, 0.94),
                        "notes": [],
                    },
                    {
                        "role": "drums",
                        "name": "AI Snare",
                        "kind": "sampler",
                        "color": "#2dd4bf",
                        "instrument_json": {
                            "sampleUrl": "/samples/snare-crisp.wav",
                            "rootNote": 60,
                        },
                        "mixer_insert_index": 2,
                        "steps": _steps_from_hits(step_count, snare_hits, 0.88),
                        "notes": [],
                    },
                    {
                        "role": "drums",
                        "name": "AI Hi-Hat",
                        "kind": "sampler",
                        "color": "#facc15",
                        "instrument_json": {"sampleUrl": "/samples/hat-closed.wav", "rootNote": 60},
                        "mixer_insert_index": 4,
                        "steps": _steps_from_hits(step_count, hat_hits, 0.72),
                        "notes": [],
                    },
                ]
            )

        if "bass" in roles:
            bass_notes: list[dict[str, Any]] = []
            for bar_idx in range(req.bars):
                r = _snap_pitch_to_scale(root_for_bar(bar_idx), scale_pcs)
                b0 = bar_idx * bpb
                bass_notes.append({"pitch": r, "start": b0, "duration": 1.25, "velocity": 0.9})
                if bpb >= 3.0:
                    bass_notes.append(
                        {"pitch": r, "start": b0 + 1.5, "duration": 0.75, "velocity": 0.82}
                    )
                    fifth = _snap_pitch_to_scale(r + 7, scale_pcs)
                    bass_notes.append(
                        {"pitch": fifth, "start": b0 + 2.5, "duration": 1.0, "velocity": 0.86}
                    )
            parts.append(
                {
                    "role": "bass",
                    "name": "AI Sub Bass",
                    "kind": "synth",
                    "color": ROLE_COLOR["bass"],
                    "instrument_json": {"waveform": "triangle", "rootNote": 36},
                    "mixer_insert_index": ROLE_MIXER_INSERT["bass"],
                    "steps": [],
                    "notes": bass_notes,
                }
            )

        if "chords" in roles or "pad" in roles:
            chord_role = "chords" if "chords" in roles else "pad"
            chord_notes: list[dict[str, Any]] = []
            for bar_idx in range(req.bars):
                r = _snap_pitch_to_scale(root_for_bar(bar_idx) + 12, scale_pcs)
                third = _snap_pitch_to_scale(r + 3, scale_pcs)
                fifth = _snap_pitch_to_scale(r + 7, scale_pcs)
                b0 = bar_idx * bpb
                for p in (r, third, fifth):
                    chord_notes.append(
                        {
                            "pitch": p,
                            "start": b0,
                            "duration": max(1.0, bpb - 0.25),
                            "velocity": 0.74,
                        }
                    )
            parts.append(
                {
                    "role": chord_role,
                    "name": "AI Warm Chords" if chord_role == "chords" else "AI Pad",
                    "kind": "fm_synth",
                    "color": ROLE_COLOR[chord_role],
                    "instrument_json": {"harmonicity": 2.0, "modulationIndex": 3.5, "rootNote": 60},
                    "mixer_insert_index": ROLE_MIXER_INSERT[chord_role],
                    "steps": [],
                    "notes": chord_notes,
                }
            )

        if "lead" in roles or "arp" in roles:
            lead_role = "arp" if "arp" in roles else "lead"
            lead_notes: list[dict[str, Any]] = []
            step_dur = 0.5 if lead_role == "arp" else 0.75
            cursor = 0.0
            i = 0
            while cursor < max_beats - 0.01:
                bar_idx = int(cursor // bpb)
                r = root_for_bar(bar_idx) + 24
                offset = [0, 3, 7, 10, 12, 7][(i + seed[i % len(seed)]) % 6]
                pitch = _snap_pitch_to_scale(r + offset, scale_pcs)
                dur = min(step_dur * 0.85, max_beats - cursor)
                if dur > 0.05:
                    lead_notes.append(
                        {
                            "pitch": pitch,
                            "start": round(cursor, 4),
                            "duration": round(dur, 4),
                            "velocity": 0.82,
                        }
                    )
                cursor += step_dur
                i += 1
            parts.append(
                {
                    "role": lead_role,
                    "name": "AI Arp" if lead_role == "arp" else "AI Lead",
                    "kind": "synth",
                    "color": ROLE_COLOR[lead_role],
                    "instrument_json": {"waveform": "sawtooth", "rootNote": 60},
                    "mixer_insert_index": ROLE_MIXER_INSERT[lead_role],
                    "steps": [],
                    "notes": lead_notes,
                }
            )

        label_prefix = "AI Fill" if req.mode == "fill" else f"AI {req.genre.title()} Beat"
        payload = {
            "pattern_name": f"{label_prefix} ({req.key})",
            "swing": swing,
            "parts": parts,
        }
        return json.dumps(payload)


def select_beat_fill_provider(settings: Settings) -> BeatFillProvider:
    mode = settings.llm_provider.lower().strip()
    if mode == "mock":
        return RuleBasedMockBeatFillProvider()
    if mode == "openai" and settings.openai_api_key:
        return OpenAIBeatFillProvider(settings)
    if mode == "gemini" and settings.gemini_api_key:
        return GeminiBeatFillProvider(settings)
    if mode == "auto":
        if settings.openai_api_key:
            return OpenAIBeatFillProvider(settings)
        if settings.gemini_api_key:
            return GeminiBeatFillProvider(settings)
    return RuleBasedMockBeatFillProvider()


class BeatFillService:
    """Runs Beat Maker / Context Fill with strict schema validation and retry-on-invalid."""

    def __init__(self, provider: BeatFillProvider, max_attempts: int = 3) -> None:
        self.provider = provider
        self.max_attempts = max(1, max_attempts)

    def generate(self, req: BeatFillRequest) -> BeatFillResult:
        start_ns = time.monotonic_ns()
        scale_pcs = (
            req.context.scale_pitch_classes if req.context is not None else [0, 2, 4, 5, 7, 9, 11]
        )
        feedback: str | None = None
        last_err: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            raw = self.provider.generate_raw_json(req, retry_feedback=feedback)
            try:
                normalized, warnings = validate_and_normalize_beat_fill(
                    raw,
                    bars=req.bars,
                    time_signature=req.time_signature,
                    scale_pcs=scale_pcs,
                    scale_lock=req.scale_lock,
                )
                latency_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
                cost = (
                    0.0
                    if self.provider.name == "mock"
                    else round(ESTIMATED_LLM_BEAT_FILL_COST_USD * attempt, 6)
                )
                return BeatFillResult(
                    pattern_name=normalized["pattern_name"],
                    step_count=normalized["step_count"],
                    length_beats=normalized["length_beats"],
                    swing=normalized["swing"],
                    parts=normalized["parts"],
                    provider=self.provider.name,
                    attempts=attempt,
                    latency_ms=latency_ms,
                    cost_estimate=cost,
                    warnings=warnings,
                )
            except ValueError as exc:
                last_err = exc
                feedback = str(exc)

        raise ValueError(
            f"AI {req.mode} failed schema validation after {self.max_attempts} attempts: {last_err}"
        )
