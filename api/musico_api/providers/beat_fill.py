from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from musico_api.config import Settings
from musico_api.providers.arrangement import (
    default_arrangement_plan,
    expand_song_arrangement,
    parse_llm_arrangement_plan,
)
from musico_api.providers.base import TokenUsage
from musico_api.providers.chords import parse_music21_key
from musico_api.providers.context import AnalyzedProjectContext, beats_per_bar_for_sig
from musico_api.providers.presets_catalog import (
    PRESET_CATALOG,
    VALID_STARTER_SAMPLE_URLS,
    build_preset_instrument_json,
    format_full_preset_catalog_compact,
    infer_mixer_insert,
    normalize_genre,
    pick_preset_for_role,
)
from musico_api.providers.provider_status import (
    MAX_LLM_OUTPUT_TOKENS,
    ProviderOutputError,
    build_gemini_generation_config,
    build_openai_chat_payload,
    build_provider_client,
    extract_gemini_response_text,
    format_empty_content_detail,
    openai_chat_completion_with_fallback,
    read_bounded_json,
    sanitize_error_text,
    summarize_provider_error,
)
from musico_api.providers.quality_gate import (
    BEAT_FILL_JSON_SCHEMA,
    assert_beat_fill_quality,
    openai_strict_response_format,
    repair_notes,
    repair_steps,
)
from musico_api.providers.style_engine import (
    PromptMusicPlan,
    build_part_mix_spec,
    parse_prompt_music_plan,
)

logger = logging.getLogger(__name__)

BeatRole = Literal["drums", "bass", "chords", "lead", "arp", "pad"]
FillMode = Literal["vertical", "horizontal"]

FALLBACK_PROVIDER_NAME = "rule-based-fallback"
ESTIMATED_LLM_BEAT_FILL_COST_USD = 0.0006

# Approximate blended $/token for gpt-6-luna and gemini-3.5-flash-lite
_INPUT_USD_PER_TOKEN = 0.15 / 1_000_000
_OUTPUT_USD_PER_TOKEN = 0.60 / 1_000_000

_NOTE_NAMES_SHARP = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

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

_VALID_ROLES = frozenset({"drums", "bass", "chords", "lead", "arp", "pad"})
_VALID_KINDS = frozenset({"synth", "fm_synth", "drum_kit", "sampler"})

_BEAT_FILL_SYSTEM_PROMPT = (
    "You are a hit music producer writing editable DAW MIDI/step data. "
    "Output must match the supplied JSON schema exactly (no prose, no markdown). "
    "Hard constraints you must obey: stay in the given key/scale, respect tempo, bar count, "
    "and time signature, cover every requested role, map named instruments to catalog "
    "preset_id values (e.g. violin solo -> solo-violin), and keep genre-appropriate density. "
    "Craft producer-grade grooves: dynamic velocities, ghost notes, hi-hat accents/rolls, "
    "kick-locked 808/bass on chord roots/5ths, voice-led chords, phrased melodies with rests, "
    "and bar-to-bar variation (never copy bar 1 identically across the loop)."
)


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
    volume: float = Field(default=0.85, ge=0.0, le=1.25)
    pan: float = Field(default=0.0, ge=-1.0, le=1.0)
    effects: list[dict[str, Any]] = Field(default_factory=list)
    sends: list[dict[str, Any]] = Field(default_factory=list)
    steps: list[GeneratedStepModel] = Field(default_factory=list)
    notes: list[GeneratedNoteModel] = Field(default_factory=list)


class RawBeatFillPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pattern_name: str = Field(default="AI Pattern", min_length=1, max_length=120)
    swing: float = Field(default=0.0, ge=0.0, le=0.75)
    parts: list[GeneratedChannelPartModel] = Field(min_length=1, max_length=14)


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
    song_bars: int = 4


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
    token_usage: TokenUsage | None = None
    arrangement_sections: list[dict[str, Any]] = field(default_factory=list)
    total_bars: int = 4
    style_profile: str | None = None


class BeatFillProvider(Protocol):
    name: str

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str: ...


def _scale_pcs_for_request(req: BeatFillRequest) -> list[int]:
    if req.context is not None and req.context.scale_pitch_classes:
        return list(req.context.scale_pitch_classes)
    try:
        parsed = parse_music21_key(req.key)
        pitches = parsed.getScale().getPitches("C4", "B4")
        pcs = sorted({int(p.pitchClass) for p in pitches})
        if pcs:
            return pcs
    except Exception:
        pass
    return [0, 2, 4, 5, 7, 9, 11]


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


def _clamp_vel(val: Any, default: float = 0.85) -> float:
    try:
        return round(max(0.05, min(1.0, float(val))), 3)
    except (TypeError, ValueError):
        return default


def _expand_compact_steps(raw_steps: Any, step_count: int) -> list[dict[str, Any]]:
    """Decode verbose grids, structured {index,...} hits, or compact [idx, vel?] tuples."""
    if not isinstance(raw_steps, list) or not raw_steps:
        return []
    # Structured Outputs / sparse hit objects: {"index": 0, "velocity": 0.9, "pitch_offset": 0}
    if isinstance(raw_steps[0], dict) and "index" in raw_steps[0]:
        grid = [{"active": False, "velocity": 0.85, "pitch_offset": 0} for _ in range(step_count)]
        for item in raw_steps:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item["index"])
            except (KeyError, TypeError, ValueError):
                continue
            if 0 <= idx < step_count:
                grid[idx] = {
                    "active": True,
                    "velocity": _clamp_vel(item.get("velocity", 0.86), 0.86),
                    "pitch_offset": max(-24, min(24, int(item.get("pitch_offset", 0) or 0))),
                }
        return grid
    # Verbose full-grid format: list of {"active": ..., "velocity": ..., "pitch_offset": ...}
    if isinstance(raw_steps[0], dict):
        return [s for s in raw_steps if isinstance(s, dict)]

    # Compact sparse format: [0, 4, 8] or [[0, 0.95], [7, 0.55, -2], ...]
    grid = [{"active": False, "velocity": 0.85, "pitch_offset": 0} for _ in range(step_count)]
    for item in raw_steps:
        if isinstance(item, int | float):
            idx = int(item)
            vel = 0.86
            poff = 0
        elif isinstance(item, list | tuple) and len(item) >= 1:
            try:
                idx = int(item[0])
            except (TypeError, ValueError):
                continue
            vel = _clamp_vel(item[1], 0.86) if len(item) >= 2 else 0.86
            try:
                poff = max(-24, min(24, int(item[2]))) if len(item) >= 3 else 0
            except (TypeError, ValueError):
                poff = 0
        else:
            continue
        if 0 <= idx < step_count:
            grid[idx] = {"active": True, "velocity": vel, "pitch_offset": poff}
    return grid


def _expand_compact_notes(raw_notes: Any) -> list[dict[str, Any]]:
    """Decode either verbose note dicts or compact [pitch, start, duration, vel?] tuples."""
    if not isinstance(raw_notes, list) or not raw_notes:
        return []
    out: list[dict[str, Any]] = []
    for item in raw_notes:
        if isinstance(item, dict):
            out.append(item)
        elif isinstance(item, list | tuple) and len(item) >= 3:
            try:
                pitch = max(24, min(108, int(round(float(item[0])))))
                start = max(0.0, float(item[1]))
                dur = max(0.0625, min(16.0, float(item[2])))
                vel = _clamp_vel(item[3], 0.82) if len(item) >= 4 else 0.82
            except (TypeError, ValueError):
                continue
            out.append({"pitch": pitch, "start": start, "duration": dur, "velocity": vel})
    return out


_HEAVY_808_IDS = frozenset({"saturated-808", "glide-808", "trap-808", "sub-808-pure"})


def _resolve_preset_with_plan(
    *,
    role: str,
    part_name: str,
    preset_id_raw: Any,
    inst_json: dict[str, Any],
    genre: str,
    prompt: str,
    plan: PromptMusicPlan,
) -> tuple[Any, dict[str, Any]]:
    """Resolve and enforce preset + style/named-instrument locks & anti-chiptune policy."""
    preset_meta = (
        PRESET_CATALOG.get(str(preset_id_raw).strip())
        if isinstance(preset_id_raw, str) and preset_id_raw.strip()
        else None
    )

    # 1. Explicitly named instruments ALWAYS win (e.g. "violin solo" -> solo-violin)
    locked_id = plan.named_instruments.get(role)
    if locked_id and locked_id in PRESET_CATALOG:
        preset_meta = PRESET_CATALOG[locked_id]
        # Strip any conflicting raw oscillator keys when enforcing a locked preset
        cleaned_inst = {
            k: v
            for k, v in inst_json.items()
            if k not in ("waveform", "sampleUrl", "presetId", "presetName", "presetCategory")
        }
        return preset_meta, build_preset_instrument_json(preset_meta.id, cleaned_inst)

    # 2. Block chiptune-square / harsh square wave unless explicitly requested
    raw_wave = str(inst_json.get("waveform") or "").lower()
    if not plan.allow_chiptune and (
        (preset_meta is not None and preset_meta.id == "chiptune-square") or raw_wave == "square"
    ):
        fallback_id = (
            plan.style.default_lead_preset
            if role in ("lead", "arp")
            else plan.style.default_chords_preset
            if role == "chords"
            else plan.style.default_pad_preset
            if role == "pad"
            else plan.style.preferred_808_preset
        )
        preset_meta = PRESET_CATALOG.get(fallback_id) or pick_preset_for_role(
            genre, role, prompt, part_name
        )
        cleaned_inst = {k: v for k, v in inst_json.items() if k != "waveform"}
        return preset_meta, build_preset_instrument_json(preset_meta.id, cleaned_inst)

    # 3. Heavy 808 enforcement for bass role
    if role == "bass" and plan.heavy_808:
        if preset_meta is None or preset_meta.id not in _HEAVY_808_IDS:
            target_808 = plan.style.preferred_808_preset
            if target_808 not in _HEAVY_808_IDS:
                target_808 = "glide-808" if plan.glide_808 else "saturated-808"
            preset_meta = PRESET_CATALOG[target_808]
            return preset_meta, build_preset_instrument_json(preset_meta.id)

    # 4. Sanitize hallucinated sampleUrl or missing preset
    raw_sample_url = inst_json.get("sampleUrl")
    has_bad_sample = (
        isinstance(raw_sample_url, str) and raw_sample_url not in VALID_STARTER_SAMPLE_URLS
    )
    has_legacy_config = (
        any(k in inst_json for k in ("sampleUrl", "waveform", "harmonicity", "modulationIndex"))
        and not has_bad_sample
    )
    if preset_meta is None and (preset_id_raw is not None or not has_legacy_config):
        if role == "chords":
            preset_meta = PRESET_CATALOG.get(plan.style.default_chords_preset)
        elif role == "lead":
            preset_meta = PRESET_CATALOG.get(plan.style.default_lead_preset)
        elif role == "pad":
            preset_meta = PRESET_CATALOG.get(plan.style.default_pad_preset)
        elif role == "bass":
            preset_meta = PRESET_CATALOG.get(plan.style.preferred_808_preset)
        if preset_meta is None:
            preset_meta = pick_preset_for_role(genre, role, prompt, part_name)

    if preset_meta is not None:
        return preset_meta, build_preset_instrument_json(preset_meta.id, inst_json)
    return None, inst_json


def _normalize_raw_payload_dict(
    parsed_obj: Any,
    *,
    step_count: int,
    genre: str,
    prompt: str,
    plan: PromptMusicPlan | None = None,
) -> tuple[dict[str, Any], Any]:
    """Translate compact LLM wire JSON (or legacy verbose JSON) into RawBeatFillPayload shape."""
    if not isinstance(parsed_obj, dict):
        raise ProviderOutputError(
            "Expected top-level JSON object.",
            error_kind="schema_error",
            parse_error_type="NonObjectJsonError",
        )

    effective_plan = plan or parse_prompt_music_plan(prompt, genre)
    pattern_name = parsed_obj.get("pattern_name") or parsed_obj.get("name") or "AI Pattern"
    swing = parsed_obj.get("swing", parsed_obj.get("sw", effective_plan.style.swing))
    raw_parts = parsed_obj.get("parts") or parsed_obj.get("p")
    if not isinstance(raw_parts, list) or not raw_parts:
        raise ProviderOutputError(
            "Missing non-empty 'parts' array.",
            error_kind="schema_error",
            parse_error_type="MissingPartsError",
        )

    raw_arr = parsed_obj.get("arr") or parsed_obj.get("arrangement")

    normalized_parts: list[dict[str, Any]] = []
    for raw_part in raw_parts:
        if not isinstance(raw_part, dict):
            continue
        role_raw = str(raw_part.get("role") or raw_part.get("r") or "lead").strip().lower()
        role = role_raw if role_raw in _VALID_ROLES else "lead"
        part_name = str(raw_part.get("name") or raw_part.get("n") or role.title()).strip()[:80]
        if not part_name:
            part_name = role.title()

        raw_inst = raw_part.get("instrument_json")
        inst_json: dict[str, Any] = dict(raw_inst) if isinstance(raw_inst, dict) else {}

        preset_id_raw = (
            raw_part.get("p")
            or raw_part.get("preset_id")
            or raw_part.get("presetId")
            or inst_json.get("presetId")
        )

        preset_meta, inst_json = _resolve_preset_with_plan(
            role=role,
            part_name=part_name,
            preset_id_raw=preset_id_raw,
            inst_json=inst_json,
            genre=genre,
            prompt=prompt,
            plan=effective_plan,
        )

        # Update generic LLM label if a locked named instrument overrode it
        if preset_meta is not None and role in effective_plan.named_instruments:
            if (
                preset_meta.id == "solo-violin"
                and "violin" not in part_name.lower()
                and "string" not in part_name.lower()
            ):
                part_name = preset_meta.name
            elif "piano" in preset_meta.id and "piano" not in part_name.lower():
                part_name = preset_meta.name

        kind_raw = raw_part.get("kind") or raw_part.get("k")
        if preset_meta is not None:
            kind = preset_meta.kind
        elif isinstance(kind_raw, str) and kind_raw in _VALID_KINDS:
            kind = kind_raw
        else:
            kind = "drum_kit" if role == "drums" else "synth"

        color_raw = raw_part.get("color") or raw_part.get("c")
        if isinstance(color_raw, str) and 4 <= len(color_raw) <= 24:
            color = color_raw
        elif preset_meta is not None:
            color = preset_meta.color
        else:
            color = ROLE_COLOR.get(role, "#38bdf8")

        insert_raw = raw_part.get("mixer_insert_index", raw_part.get("ins"))
        if isinstance(insert_raw, int) and 1 <= insert_raw <= 14:
            mixer_insert = insert_raw
        else:
            mixer_insert = infer_mixer_insert(
                role, part_name, preset_meta.id if preset_meta else None
            )

        vol, pan, fx_list, send_list = build_part_mix_spec(
            role=role,
            part_name=part_name,
            preset_id=preset_meta.id if preset_meta else None,
            plan=effective_plan,
        )
        if isinstance(raw_part.get("volume"), int | float):
            vol = max(0.0, min(1.25, float(raw_part["volume"])))
        if isinstance(raw_part.get("pan"), int | float):
            pan = max(-1.0, min(1.0, float(raw_part["pan"])))
        if isinstance(raw_part.get("effects"), list) and raw_part["effects"]:
            fx_list = raw_part["effects"]
        if isinstance(raw_part.get("sends"), list) and raw_part["sends"]:
            send_list = raw_part["sends"]

        raw_steps = raw_part.get("steps") if "steps" in raw_part else raw_part.get("s")
        raw_notes = raw_part.get("notes") if "notes" in raw_part else raw_part.get("nt")

        normalized_parts.append(
            {
                "role": role,
                "name": part_name,
                "kind": kind,
                "color": color,
                "instrument_json": inst_json,
                "mixer_insert_index": mixer_insert,
                "volume": round(vol, 3),
                "pan": round(pan, 3),
                "effects": fx_list,
                "sends": send_list,
                "steps": _expand_compact_steps(raw_steps, step_count),
                "notes": _expand_compact_notes(raw_notes),
            }
        )

    return (
        {
            "pattern_name": str(pattern_name)[:120],
            "swing": max(0.0, min(0.75, float(swing))) if isinstance(swing, int | float) else 0.0,
            "parts": normalized_parts,
        },
        raw_arr,
    )


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*\r?\n?([\s\S]*?)```", re.IGNORECASE)
_OPENING_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?", re.IGNORECASE)
_MAX_EMBEDDED_OBJECT_SCANS = 5


def _parse_json_object_tolerant(raw_json: str) -> Any:
    """Parse JSON tolerating markdown code fences and leading/trailing prose."""
    text = raw_json.lstrip("\ufeff").strip()
    if not text:
        raise ProviderOutputError(
            "Invalid JSON syntax: empty response.",
            error_kind="parse_error",
            parse_error_type="JSONDecodeError",
        )

    try:
        return json.loads(text)
    except json.JSONDecodeError as orig_exc:
        first_err = orig_exc

    for match in _JSON_FENCE_RE.finditer(text):
        candidate = match.group(1).strip()
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    if text.startswith("```"):
        unfenced = _OPENING_FENCE_RE.sub("", text).strip()
        if unfenced:
            try:
                return json.loads(unfenced)
            except json.JSONDecodeError:
                pass

    decoder = json.JSONDecoder()
    search_start = 0
    for _ in range(_MAX_EMBEDDED_OBJECT_SCANS):
        brace_idx = text.find("{", search_start)
        if brace_idx < 0:
            break
        try:
            obj, _end = decoder.raw_decode(text, brace_idx)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        search_start = brace_idx + 1

    raise ProviderOutputError(
        f"Invalid JSON syntax: {first_err.msg}",
        error_kind="parse_error",
        parse_error_type="JSONDecodeError",
    ) from first_err


def validate_and_normalize_beat_fill(
    raw_json: str,
    *,
    bars: int,
    time_signature: str,
    scale_pcs: list[int],
    scale_lock: bool,
    genre: str = "trap",
    prompt: str = "",
    song_bars: int | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Strictly validate raw JSON into normalized DAW channel parts + arrangement."""
    parsed_obj = _parse_json_object_tolerant(raw_json)

    bpb = beats_per_bar_for_sig(time_signature)
    max_beats = round(bars * bpb, 4)
    step_count = max(16, min(64, int(round(max_beats * 4))))
    plan = parse_prompt_music_plan(prompt, genre)

    translated, raw_arr = _normalize_raw_payload_dict(
        parsed_obj, step_count=step_count, genre=genre, prompt=prompt, plan=plan
    )

    try:
        model = RawBeatFillPayload.model_validate(translated)
    except ValidationError as exc:
        raise ProviderOutputError(
            f"Schema validation failed: {exc.errors()[0]['msg']}",
            error_kind="schema_error",
            parse_error_type="ValidationError",
        ) from exc

    warnings: list[str] = []
    normalized_parts: list[dict[str, Any]] = []
    for part in model.parts:
        steps = repair_steps([s.model_dump() for s in part.steps], step_count)
        raw_note_dicts = [
            {
                "pitch": n.pitch,
                "start": n.start,
                "duration": n.duration,
                "velocity": n.velocity,
            }
            for n in part.notes
        ]
        before_count = len(raw_note_dicts)
        norm_notes = repair_notes(
            raw_note_dicts,
            max_beats=max_beats,
            scale_pcs=scale_pcs,
            scale_lock=scale_lock,
            role=part.role,
            snap_pitch_fn=_snap_pitch_to_scale,
        )
        if before_count > len(norm_notes):
            trimmed = before_count - len(norm_notes)
            warnings.append(f"Repaired/trimmed {trimmed} out-of-range notes in {part.name}.")

        has_activity = any(s["active"] for s in steps) or len(norm_notes) > 0
        if not has_activity:
            raise ProviderOutputError(
                f"Generated part '{part.name}' has neither active steps nor notes.",
                error_kind="schema_error",
                parse_error_type="EmptyPartError",
            )

        normalized_parts.append(
            {
                "role": part.role,
                "name": part.name,
                "kind": part.kind,
                "color": part.color or ROLE_COLOR.get(part.role, "#38bdf8"),
                "instrument_json": part.instrument_json,
                "mixer_insert_index": part.mixer_insert_index,
                "volume": part.volume,
                "pan": part.pan,
                "effects": part.effects,
                "sends": part.sends,
                "steps": steps,
                "notes": norm_notes,
            }
        )

    effective_song_bars = song_bars if song_bars is not None else bars
    arrangement_sections: list[dict[str, Any]] = []
    total_bars = bars
    if effective_song_bars >= 16:
        available_roles = list(dict.fromkeys(str(p["role"]) for p in normalized_parts))
        # Accept either compact arr tuples or structured arrangement objects.
        arr_payload = raw_arr
        if isinstance(parsed_obj, dict) and not arr_payload:
            arr_payload = parsed_obj.get("arrangement")
        section_specs = parse_llm_arrangement_plan(
            arr_payload,
            total_bars=effective_song_bars,
            available_roles=available_roles,
            plan=plan,
        )
        arrangement_sections, total_bars = expand_song_arrangement(
            base_parts=normalized_parts,
            step_count=step_count,
            length_beats=max_beats,
            swing=round(float(model.swing), 3),
            section_specs=section_specs,
            scale_pcs=scale_pcs,
            plan=plan,
        )

    return (
        {
            "pattern_name": model.pattern_name,
            "step_count": step_count,
            "length_beats": max_beats,
            "swing": round(float(model.swing), 3),
            "parts": normalized_parts,
            "arrangement_sections": arrangement_sections,
            "total_bars": total_bars,
            "style_profile": plan.style.id,
        },
        warnings,
    )


def _build_beat_fill_prompt(req: BeatFillRequest, retry_feedback: str | None = None) -> str:
    bpb = beats_per_bar_for_sig(req.time_signature)
    max_beats = req.bars * bpb
    step_count = max(16, min(64, int(round(max_beats * 4))))
    plan = parse_prompt_music_plan(req.prompt, req.genre)
    scale_pcs = _scale_pcs_for_request(req)
    scale_names = ",".join(_NOTE_NAMES_SHARP[pc % 12] for pc in scale_pcs)
    roles = req.target_roles or ["drums", "bass"]
    # Keep prompt compact for LLM context while style parsing still sees full prompt
    # (#28: collapse newlines / bound snippet; #33: richer Task/Key/Tempo hard constraints).
    prompt_snippet = " ".join(req.prompt.split())[:240]
    lines = [
        f"Task:{req.mode}/{req.fill_mode} style={plan.style.label}",
        f"Key:{req.key} scale=[{scale_names}] scale_lock={req.scale_lock}",
        f"Tempo:{req.bpm}BPM sig={req.time_signature} motif_bars={req.bars} "
        f"beats={max_beats:g} steps={step_count} song_bars={req.song_bars}",
        f"Prompt:{prompt_snippet}",
        f"Roles:{','.join(roles)}",
        "Hard rules: every melodic pitch in scale; 0<=note.start<"
        f"{max_beats:g}; duration>0; velocity 0.05..1.0; "
        f"drum step index 0..{step_count - 1}; vary each bar; no empty requested roles.",
    ]
    if plan.named_instruments:
        locks = ",".join(f"{r}={pid}" for r, pid in plan.named_instruments.items())
        lines.append(f"LOCKED_PRESETS:{locks} (must use these exact preset_id values)")
    if plan.heavy_808:
        lines.append(
            "808: use saturated-808 or glide-808; MIDI 32-48; sustain 1.5-3.2 beats; "
            "vel 0.90-0.98; lock to kick."
        )
    density = plan.style.id
    if density in ("ovo_late_night", "lofi", "rnb"):
        lines.append("Density: sparse-medium drums, sustained chords, lyrical lead with rests.")
    elif density in ("trap", "drill"):
        lines.append("Density: punchy kicks, rolling hats, heavy 808, sparse dark chords.")
    else:
        lines.append("Density: genre-authentic groove; avoid machine-gun fills every step.")

    if req.context and req.context.bar_chords:
        chords_str = " ".join(
            f"B{c.bar + 1}:{c.symbol}({c.root_midi})" for c in req.context.bar_chords[: req.bars]
        )
        lines.append(f"Chords:{chords_str}")
        if req.mode == "fill":
            existing = ",".join(req.context.existing_roles) or "none"
            fill_hint = "complement" if req.fill_mode == "vertical" else "extend+turnaround"
            lines.append(f"Existing:{existing} density:{req.context.rhythmic_density}({fill_hint})")

    lines.append(format_full_preset_catalog_compact(allow_chiptune=plan.allow_chiptune))
    lines.append(f"Groove:{plan.style.groove_hint}")
    lines.append(
        "Schema fields: pattern_name, swing, parts[{role,name,preset_id,steps[{index,velocity,"
        "pitch_offset}],notes[{pitch,start,duration,velocity}]}], arrangement"
        "[{name,bars,active_roles,variation}]."
    )
    if req.mode == "beat" and req.song_bars >= 16:
        # Keep LLM JSON small: server expands Intro/Verse/Hook/Beat Switch/Outro from the motif.
        lines.append(
            f"Arrangement: return [] — server expands a {req.song_bars}-bar "
            "Intro/Verse/Hook/Beat Switch/Outro form from this motif."
        )
    else:
        lines.append("Arrangement: return [] when not building a full-song form.")
    lines.append(
        "Drums: 3-5 kit parts with preset_id from Catalog. Lead MIDI usually 55-88; "
        "bass 28-52; chords/pad 48-84."
    )
    if retry_feedback:
        lines.append(f"CORRECTIVE_FEEDBACK:{retry_feedback[:280]}")
    return "\n".join(lines)


def _extract_openai_usage(data: dict[str, Any]) -> TokenUsage | None:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    details = usage.get("completion_tokens_details")
    reasoning_tokens = 0
    if isinstance(details, dict):
        reasoning_tokens = int(details.get("reasoning_tokens") or 0)
    if (
        prompt_tokens == 0
        and completion_tokens == 0
        and total_tokens == 0
        and reasoning_tokens == 0
    ):
        return None
    return TokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        reasoning_tokens=reasoning_tokens,
    )


def _extract_gemini_usage(data: dict[str, Any]) -> TokenUsage | None:
    usage = data.get("usageMetadata")
    if not isinstance(usage, dict):
        return None
    prompt_tokens = int(usage.get("promptTokenCount") or 0)
    candidates_tokens = int(usage.get("candidatesTokenCount") or 0)
    thoughts_tokens = int(usage.get("thoughtsTokenCount") or 0)
    completion_tokens = candidates_tokens + thoughts_tokens
    total_tokens = int(usage.get("totalTokenCount") or (prompt_tokens + completion_tokens))
    if prompt_tokens == 0 and completion_tokens == 0 and total_tokens == 0:
        return None
    return TokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        reasoning_tokens=thoughts_tokens,
    )


def _beat_output_token_budget(
    settings: Settings,
    req: BeatFillRequest,
    *,
    retry: bool = False,
) -> int:
    """Pick max completion / output tokens for a beat or fill call."""
    base = int(settings.llm_max_output_tokens_beat)
    if retry:
        return MAX_LLM_OUTPUT_TOKENS
    if req.mode == "fill":
        return max(1, min(base, 4096, MAX_LLM_OUTPUT_TOKENS))
    # Full songs and dense role sets get the full configured budget (capped at hard max).
    return max(1, min(max(base, 6144), MAX_LLM_OUTPUT_TOKENS))


def _role_generation_chunks(roles: list[str]) -> list[list[str]]:
    """Split dense multi-role songs into smaller LLM calls (rhythm, then color)."""
    ordered = list(dict.fromkeys(roles))
    if len(ordered) <= 3:
        return [ordered]
    rhythm = [r for r in ordered if r in ("drums", "bass")]
    color = [r for r in ordered if r not in ("drums", "bass")]
    chunks: list[list[str]] = []
    if rhythm:
        chunks.append(rhythm)
    for idx in range(0, len(color), 2):
        chunks.append(color[idx : idx + 2])
    return chunks or [ordered]


def _should_chunk_beat_request(req: BeatFillRequest) -> bool:
    roles = list(dict.fromkeys(req.target_roles or []))
    return req.mode == "beat" and req.song_bars >= 16 and len(roles) >= 4


def _estimate_cost(provider_name: str, attempts: int, usage: TokenUsage | None) -> float:
    if provider_name == FALLBACK_PROVIDER_NAME:
        return 0.0
    if usage is not None and usage.total_tokens > 0:
        est = (
            usage.prompt_tokens * _INPUT_USD_PER_TOKEN
            + usage.completion_tokens * _OUTPUT_USD_PER_TOKEN
        )
        return round(max(0.00001, est), 6)
    return round(ESTIMATED_LLM_BEAT_FILL_COST_USD * attempts, 6)


_NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404})
_MAX_PROVIDER_ATTEMPTS = 2
_RETRYABLE_OUTPUT_KINDS = frozenset({"empty_output", "refusal", "truncated"})


def _openai_message_content_or_raise(
    data: dict[str, Any],
    *,
    usage: TokenUsage | None,
    max_output_tokens: int,
) -> str:
    """Return non-empty assistant content or raise a diagnostic EmptyContentError."""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ProviderOutputError(
            "OpenAI returned no choices.",
            error_kind="empty_output",
            parse_error_type="EmptyContentError",
            finish_reason="NO_CHOICES",
            max_output_tokens=max_output_tokens,
        )
    choice = choices[0] if isinstance(choices[0], dict) else {}
    raw_finish = choice.get("finish_reason")
    finish_reason = (
        str(raw_finish).strip() if isinstance(raw_finish, str) and raw_finish.strip() else None
    )
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    refusal_raw = message.get("refusal") if isinstance(message, dict) else None
    refusal = (
        str(refusal_raw).strip() if isinstance(refusal_raw, str) and refusal_raw.strip() else None
    )
    content = message.get("content") if isinstance(message, dict) else None
    reasoning_tokens = usage.reasoning_tokens if usage is not None else None
    completion_tokens = usage.completion_tokens if usage is not None else None
    detail = format_empty_content_detail(
        finish_reason=finish_reason,
        reasoning_tokens=reasoning_tokens,
        completion_tokens=completion_tokens,
        max_output_tokens=max_output_tokens,
        refusal=bool(refusal),
    )
    if refusal:
        raise ProviderOutputError(
            f"OpenAI refused beat JSON ({detail or 'refusal'}).",
            error_kind="refusal",
            parse_error_type="EmptyContentError",
            finish_reason=finish_reason or "REFUSAL",
            detail=detail or "refusal",
            max_output_tokens=max_output_tokens,
            reasoning_tokens=reasoning_tokens,
            completion_tokens=completion_tokens,
        )
    if not content or not str(content).strip():
        raise ProviderOutputError(
            f"OpenAI returned empty beat JSON ({detail or 'empty content'}).",
            error_kind="empty_output",
            parse_error_type="EmptyContentError",
            finish_reason=finish_reason or "EMPTY",
            detail=detail or "empty content",
            max_output_tokens=max_output_tokens,
            reasoning_tokens=reasoning_tokens,
            completion_tokens=completion_tokens,
        )
    return str(content)


class OpenAIBeatFillProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = settings.openai_beat_model or settings.openai_model
        self.name = f"openai:{self.model}"
        self.last_token_usage: TokenUsage | None = None

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_beat_fill_prompt(req, retry_feedback)
        self.last_token_usage = None
        api_key = self.settings.openai_api_key
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        last_err: Exception | None = None
        accum_usage: TokenUsage | None = None
        configured_model = self.model
        luna_model = (self.settings.openai_model or "").strip()
        force_luna_after_empty = False
        for attempt in range(_MAX_PROVIDER_ATTEMPTS):
            is_retry = attempt > 0
            max_tokens = _beat_output_token_budget(self.settings, req, retry=is_retry)
            # Sol/Astra reject none|minimal — payload builder defaults to "low".
            # Do not force "minimal" here (PR #36 regression → HTTP 400 every beat).
            primary_model = configured_model
            if (
                force_luna_after_empty
                and luna_model
                and luna_model.lower() != configured_model.lower()
            ):
                primary_model = luna_model
            try:
                with build_provider_client(
                    self.settings.openai_beat_timeout_s,
                    max_timeout_s=60.0,
                ) as client:

                    def _payload(model: str, *, _max=max_tokens) -> dict:
                        return build_openai_chat_payload(
                            model,
                            messages=[
                                {"role": "system", "content": _BEAT_FILL_SYSTEM_PROMPT},
                                {"role": "user", "content": prompt},
                            ],
                            max_tokens=_max,
                            temperature=self.settings.llm_temperature,
                            response_format=openai_strict_response_format(
                                "beat_fill", BEAT_FILL_JSON_SCHEMA
                            ),
                        )

                    # Param recovery (e.g. unsupported reasoning_effort) + Luna before Gemini.
                    extra_fast = (luna_model,) if luna_model else ()
                    resp, model_used, used_fallback = openai_chat_completion_with_fallback(
                        client,
                        api_key=api_key,
                        primary_model=primary_model,
                        make_payload=_payload,
                        fallback_model=self.settings.openai_fallback_model,
                        org_id=self.settings.openai_org_id,
                        project_id=self.settings.openai_project_id,
                        timeout_retries=1,
                        extra_fast_models=extra_fast,
                        primary_read_timeout_s=self.settings.openai_beat_timeout_s,
                        fallback_read_timeout_s=min(18.0, self.settings.openai_beat_timeout_s),
                        allow_param_recovery=True,
                        allow_non_auth_model_failover=True,
                    )
                    if used_fallback or model_used != configured_model:
                        self.model = model_used
                        self.name = f"openai:{model_used}"
                        logger.warning(
                            "OpenAI %s used %s (requested %s)",
                            req.mode,
                            model_used,
                            configured_model,
                        )
                    data = read_bounded_json(resp)
                    call_usage = _extract_openai_usage(data)
                    if call_usage is not None:
                        accum_usage = (
                            call_usage if accum_usage is None else accum_usage + call_usage
                        )
                    self.last_token_usage = accum_usage
                    if call_usage is not None:
                        logger.info(
                            "OpenAI %s (%s) tokens: prompt=%d completion=%d reasoning=%d total=%d",
                            req.mode,
                            model_used,
                            call_usage.prompt_tokens,
                            call_usage.completion_tokens,
                            call_usage.reasoning_tokens,
                            call_usage.total_tokens,
                        )
                    return _openai_message_content_or_raise(
                        data,
                        usage=call_usage,
                        max_output_tokens=max_tokens,
                    )
            except ProviderOutputError as exc:
                last_err = exc
                if (
                    exc.error_kind in _RETRYABLE_OUTPUT_KINDS
                    and attempt < _MAX_PROVIDER_ATTEMPTS - 1
                ):
                    # Empty/truncated on Sol: next attempt bumps tokens and prefers Luna.
                    if (
                        luna_model
                        and luna_model.lower() != configured_model.lower()
                        and not force_luna_after_empty
                    ):
                        force_luna_after_empty = True
                        logger.warning(
                            "OpenAI %s empty/truncated on %s (%s); retrying with %s",
                            req.mode,
                            configured_model,
                            exc.detail or exc.finish_reason or exc.error_kind,
                            luna_model,
                        )
                    else:
                        logger.warning(
                            "OpenAI %s empty/truncated output (%s); retrying with larger budget",
                            req.mode,
                            exc.detail or exc.finish_reason or exc.error_kind,
                        )
                    time.sleep(0.2)
                    continue
                raise
            except httpx.TimeoutException as exc:
                # openai_chat_completion_with_fallback already retried once + tried faster models.
                last_err = exc
                break
            except httpx.HTTPStatusError as exc:
                last_err = exc
                # Auth failures stop immediately; other 4xx already exhausted model chain.
                if exc.response.status_code in {401}:
                    break
                if exc.response.status_code in _NON_RETRYABLE_STATUS_CODES:
                    break
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.25 * (2**attempt))
            except Exception as exc:
                last_err = exc
                if attempt < _MAX_PROVIDER_ATTEMPTS - 1:
                    time.sleep(0.25 * (2**attempt))
        if isinstance(last_err, ProviderOutputError):
            raise last_err
        detail = summarize_provider_error(
            self.name,
            last_err or RuntimeError("unknown OpenAI beat/fill failure"),
            secrets=(api_key,),
            timeout_budget_s=self.settings.openai_beat_timeout_s,
        )
        raise RuntimeError(f"OpenAI beat/fill request failed: {detail}") from last_err


class GeminiBeatFillProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.name = f"gemini:{settings.gemini_model}"
        self.last_token_usage: TokenUsage | None = None

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
        prompt = _build_beat_fill_prompt(req, retry_feedback)
        self.last_token_usage = None
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        last_err: Exception | None = None
        accum_usage: TokenUsage | None = None
        for attempt in range(_MAX_PROVIDER_ATTEMPTS):
            is_retry = attempt > 0
            max_tokens = _beat_output_token_budget(self.settings, req, retry=is_retry)
            try:
                with build_provider_client(self.settings.external_request_timeout_s) as client:
                    resp = client.post(
                        url,
                        params={"key": self.settings.gemini_api_key},
                        json={
                            "systemInstruction": {"parts": [{"text": _BEAT_FILL_SYSTEM_PROMPT}]},
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": build_gemini_generation_config(
                                self.settings.gemini_model,
                                max_output_tokens=max_tokens,
                                temperature=self.settings.llm_temperature,
                                response_mime_type="application/json",
                                prefer_minimal_thinking=True,
                            ),
                        },
                    )
                    resp.raise_for_status()
                    data = read_bounded_json(resp)
                    call_usage = _extract_gemini_usage(data)
                    if call_usage is not None:
                        accum_usage = (
                            call_usage if accum_usage is None else accum_usage + call_usage
                        )
                    self.last_token_usage = accum_usage
                    if call_usage is not None:
                        logger.info(
                            "Gemini %s (%s) tokens: prompt=%d completion=%d thoughts=%d total=%d",
                            req.mode,
                            self.settings.gemini_model,
                            call_usage.prompt_tokens,
                            call_usage.completion_tokens,
                            call_usage.reasoning_tokens,
                            call_usage.total_tokens,
                        )
                    try:
                        return extract_gemini_response_text(data, require_complete=True)
                    except ProviderOutputError as exc:
                        # Attach the token budget used for this attempt into diagnostics.
                        if exc.max_output_tokens is None:
                            exc.max_output_tokens = max_tokens
                        if exc.detail is None and exc.error_kind == "truncated":
                            exc.detail = format_empty_content_detail(
                                finish_reason=exc.finish_reason,
                                reasoning_tokens=exc.reasoning_tokens
                                or (call_usage.reasoning_tokens if call_usage else None),
                                completion_tokens=exc.completion_tokens
                                or (call_usage.completion_tokens if call_usage else None),
                                max_output_tokens=max_tokens,
                            )
                        raise
            except ProviderOutputError as exc:
                last_err = exc
                if (
                    exc.error_kind in _RETRYABLE_OUTPUT_KINDS
                    and attempt < _MAX_PROVIDER_ATTEMPTS - 1
                ):
                    logger.warning(
                        "Gemini %s truncated/empty (%s); retrying with larger maxOutputTokens",
                        req.mode,
                        exc.finish_reason or exc.error_kind,
                    )
                    time.sleep(0.25)
                    continue
                raise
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
        if isinstance(last_err, ProviderOutputError):
            raise last_err
        raise RuntimeError(
            f"Gemini beat/fill request failed: {sanitize_error_text(str(last_err))}"
        ) from last_err


# ── Producer-Grade Built-In Musical Engine (Fallback / Zero-Key Mode) ────────

StepSpec = dict[int, tuple[float, int]]  # step_index -> (velocity, pitch_offset)


def _steps_from_spec(step_count: int, spec: StepSpec) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(step_count):
        if i in spec:
            vel, poff = spec[i]
            out.append(
                {
                    "active": True,
                    "velocity": round(max(0.05, min(1.0, vel)), 2),
                    "pitch_offset": max(-24, min(24, poff)),
                }
            )
        else:
            out.append({"active": False, "velocity": 0.85, "pitch_offset": 0})
    return out


def _tile_bar_pattern(
    step_count: int,
    bar1: StepSpec,
    bar2: StepSpec | None = None,
    turnaround: StepSpec | None = None,
) -> StepSpec:
    """Repeat bar1/bar2 across step_count with optional final-bar turnaround fill."""
    out: StepSpec = {}
    num_bars = max(1, (step_count + 15) // 16)
    for bar_idx in range(num_bars):
        base = bar_idx * 16
        src = bar2 if (bar2 is not None and bar_idx % 2 == 1) else bar1
        for s, val in src.items():
            idx = base + s
            if idx < step_count:
                out[idx] = val
        if turnaround and bar_idx == num_bars - 1:
            for s, val in turnaround.items():
                idx = base + s
                if idx < step_count:
                    out[idx] = val
    return out


def _scale_degree_pitch(root_midi: int, scale_pcs: list[int], degree_offset: int) -> int:
    """Step diatonically by `degree_offset` scale steps from `root_midi`."""
    pcs = sorted(set(scale_pcs)) or [0, 2, 4, 5, 7, 9, 11]
    root_snapped = _snap_pitch_to_scale(root_midi, pcs)
    root_pc = root_snapped % 12
    idx = pcs.index(root_pc) if root_pc in pcs else 0
    total = idx + degree_offset
    octave_shift, new_idx = divmod(total, len(pcs))
    base_oct = (root_snapped // 12) * 12
    pitch = base_oct + pcs[new_idx] + octave_shift * 12
    # Keep octave alignment exact relative to root_snapped
    if degree_offset > 0 and pitch < root_snapped:
        pitch += 12
    elif degree_offset < 0 and pitch > root_snapped:
        pitch -= 12
    return max(24, min(108, pitch))


def _voice_lead_chord(
    root_midi: int,
    scale_pcs: list[int],
    *,
    seventh: bool = True,
    center: int = 60,
) -> list[int]:
    """Build a diatonic triad or 7th chord inverted smoothly near `center` (MIDI 48..69)."""
    degrees = (0, 2, 4, 6) if seventh else (0, 2, 4)
    tones: list[int] = []
    for d in degrees:
        p = _scale_degree_pitch(root_midi + 12, scale_pcs, d)
        while p < center - 7:
            p += 12
        while p > center + 9:
            p -= 12
        tones.append(max(48, min(72, p)))
    return sorted(set(tones))


def _build_genre_drums(
    genre: str,
    step_count: int,
    seed: bytes,
    *,
    is_horizontal_fill: bool,
    prompt: str,
    plan: PromptMusicPlan | None = None,
) -> tuple[list[dict[str, Any]], float, list[int]]:
    """Build genre- & style-authentic multi-layer drum parts + return (parts, swing, kick_steps)."""
    v = seed[0] % 2
    style_id = plan.style.id if plan is not None else genre

    if style_id == "ovo_late_night":
        # Authentic Drake / 40 / OVO nocturnal half-time pocket: deep spaced kick,
        # filtered rim/snare on beat 3 (step 8), sparse atmospheric hi-hats with tasteful roll
        swing = 0.14
        kick_b1 = {0: (0.94, 0), 10: (0.86, 0)} if v == 0 else {0: (0.94, 0), 11: (0.82, 0)}
        kick_b2 = {0: (0.95, 0), 6: (0.70, 0), 10: (0.88, 0)}
        snare_b1 = {8: (0.88, 0)}
        snare_b2 = {8: (0.90, 0), 15: (0.34, 0)}
        rim_b1 = {8: (0.64, 0)}
        rim_b2 = {8: (0.66, 0), 14: (0.36, 0)}
        # Sparse nocturnal hi-hats (NOT dense machine-gun 16ths)
        hat_b1: StepSpec = {
            0: (0.64, 0),
            4: (0.58, 0),
            6: (0.44, 0),
            8: (0.62, 0),
            12: (0.56, 0),
            14: (0.48, -1),
        }
        hat_b2: StepSpec = {
            0: (0.64, 0),
            4: (0.56, 0),
            8: (0.62, 0),
            10: (0.46, 0),
            12: (0.58, 0),
            14: (0.52, -2),
            15: (0.44, -4),
        }
        ohat_b1: StepSpec = {}
        ohat_b2: StepSpec = {6: (0.54, 0)}
        specs = [
            ("OVO Deep Kick", "kick-trap", 1, _tile_bar_pattern(step_count, kick_b1, kick_b2)),
            (
                "Nocturnal Snare",
                "snare-lofi",
                2,
                _tile_bar_pattern(
                    step_count,
                    snare_b1,
                    snare_b2,
                    {13: (0.46, 0), 14: (0.60, 0), 15: (0.74, 0)} if is_horizontal_fill else None,
                ),
            ),
            ("Late-Night Rim", "perc-rim-wood", 3, _tile_bar_pattern(step_count, rim_b1, rim_b2)),
            (
                "Sparse Hi-Hat",
                "hat-trap-closed",
                4,
                _tile_bar_pattern(step_count, hat_b1, hat_b2),
            ),
            ("Airy Open Hat", "hat-drill-open", 4, _tile_bar_pattern(step_count, ohat_b1, ohat_b2)),
        ]
    elif style_id == "drill":
        # UK / NY Drill: skipping 3-3-2 hi-hat bounce, delayed snare on step 8 & bar-2 step 11
        swing = 0.08
        kick_b1 = {0: (0.96, 0), 10: (0.90, 0)}
        kick_b2 = {0: (0.96, 0), 3: (0.78, 0), 10: (0.90, 0), 14: (0.82, 0)}
        snare_b1 = {8: (0.94, 0)}
        snare_b2 = {11: (0.94, 0), 15: (0.42, 0)}
        hat_b1: StepSpec = {
            0: (0.76, 0),
            3: (0.62, 0),
            6: (0.74, 0),
            8: (0.66, 0),
            11: (0.60, 0),
            14: (0.70, -2),
            15: (0.54, -4),
        }
        hat_b2: StepSpec = {
            0: (0.76, 0),
            3: (0.60, 0),
            6: (0.72, 0),
            9: (0.64, 0),
            12: (0.68, -1),
            14: (0.64, -3),
            15: (0.52, -5),
        }
        ohat_b1 = {6: (0.66, 0)}
        ohat_b2 = {14: (0.70, 0)}
        specs = [
            ("Drill Kick", "kick-drill", 1, _tile_bar_pattern(step_count, kick_b1, kick_b2)),
            (
                "Drill Snare",
                "snare-trap",
                2,
                _tile_bar_pattern(
                    step_count,
                    snare_b1,
                    snare_b2,
                    {13: (0.54, 0), 14: (0.70, 0), 15: (0.84, 0)} if is_horizontal_fill else None,
                ),
            ),
            (
                "Drill Counter Hat",
                "hat-trap-closed",
                4,
                _tile_bar_pattern(step_count, hat_b1, hat_b2),
            ),
            (
                "Drill Open Hat",
                "hat-drill-open",
                4,
                _tile_bar_pattern(step_count, ohat_b1, ohat_b2),
            ),
        ]
    elif genre == "trap":
        swing = 0.10
        kick_b1 = (
            {0: (0.96, 0), 6: (0.84, 0), 10: (0.92, 0)}
            if v == 0
            else {
                0: (0.96, 0),
                7: (0.82, 0),
                10: (0.90, 0),
            }
        )
        kick_b2 = {0: (0.96, 0), 3: (0.74, 0), 10: (0.92, 0), 14: (0.78, 0)}
        snare_b1 = {8: (0.94, 0), 15: (0.36, 0)}
        snare_b2 = {8: (0.96, 0), 11: (0.34, 0), 15: (0.44, 0)}
        clap_b1 = {8: (0.86, 0)}
        hat_b1: StepSpec = {
            0: (0.78, 0),
            2: (0.56, 0),
            4: (0.74, 0),
            6: (0.58, 0),
            7: (0.50, -2),
            8: (0.80, 0),
            10: (0.60, 0),
            12: (0.74, 0),
            14: (0.66, -2),
            15: (0.54, -4),
        }
        hat_b2: StepSpec = {
            0: (0.78, 0),
            2: (0.54, 0),
            3: (0.46, -2),
            4: (0.74, 0),
            6: (0.58, 0),
            8: (0.80, 0),
            10: (0.62, 0),
            11: (0.50, -2),
            12: (0.76, 0),
            13: (0.56, -2),
            14: (0.62, -3),
            15: (0.50, -5),
        }
        ohat_b1 = {6: (0.68, 0)}
        ohat_b2 = {14: (0.72, 0)}
        specs = [
            (
                "Trap Kick",
                "kick-drill" if "drill" in prompt.lower() else "kick-trap",
                1,
                _tile_bar_pattern(step_count, kick_b1, kick_b2),
            ),
            (
                "Trap Snare",
                "snare-trap",
                2,
                _tile_bar_pattern(
                    step_count,
                    snare_b1,
                    snare_b2,
                    {13: (0.52, 0), 14: (0.68, 0), 15: (0.82, 0)} if is_horizontal_fill else None,
                ),
            ),
            ("Trap Clap", "clap-trap", 3, _tile_bar_pattern(step_count, clap_b1, clap_b1)),
            ("Closed Hi-Hat", "hat-trap-closed", 4, _tile_bar_pattern(step_count, hat_b1, hat_b2)),
            ("Open Hi-Hat", "hat-drill-open", 4, _tile_bar_pattern(step_count, ohat_b1, ohat_b2)),
        ]
    elif genre == "lofi":
        swing = 0.24
        kick_b1 = {0: (0.90, 0), 7: (0.72, 0), 10: (0.84, 0)}
        kick_b2 = {0: (0.90, 0), 7: (0.70, 0), 10: (0.82, 0), 14: (0.58, 0)}
        snare_b1 = {4: (0.84, 0), 9: (0.34, 0), 12: (0.86, 0), 15: (0.36, 0)}
        snare_b2 = {4: (0.84, 0), 7: (0.32, 0), 12: (0.88, 0)}
        hat_b1 = {
            0: (0.66, 0),
            2: (0.42, 0),
            4: (0.60, 0),
            6: (0.40, 0),
            8: (0.64, 0),
            10: (0.44, 0),
            12: (0.58, 0),
            14: (0.42, 0),
        }
        hat_b2 = {**hat_b1, 15: (0.36, 0)}
        rim_b1 = {3: (0.48, 0), 11: (0.52, 0)}
        specs = [
            ("Lo-Fi Kick", "kick-lofi", 1, _tile_bar_pattern(step_count, kick_b1, kick_b2)),
            (
                "Lo-Fi Snare",
                "snare-lofi",
                2,
                _tile_bar_pattern(
                    step_count,
                    snare_b1,
                    snare_b2,
                    {14: (0.54, 0), 15: (0.68, 0)} if is_horizontal_fill else None,
                ),
            ),
            ("Dusty Hat", "hat-trap-closed", 4, _tile_bar_pattern(step_count, hat_b1, hat_b2)),
            (
                "Wood Rim",
                "perc-rim-wood",
                4,
                _tile_bar_pattern(step_count, rim_b1, {14: (0.46, 0)}),
            ),
        ]
    elif genre == "house":
        swing = 0.08
        kick_b1 = {0: (0.96, 0), 4: (0.90, 0), 8: (0.94, 0), 12: (0.90, 0)}
        clap_b1 = {4: (0.88, 0), 12: (0.90, 0)}
        clap_b2 = {4: (0.88, 0), 12: (0.90, 0), 15: (0.46, 0)}
        ohat_b1 = {2: (0.76, 0), 6: (0.74, 0), 10: (0.76, 0), 14: (0.78, 0)}
        chat_b1 = {
            0: (0.42, 0),
            3: (0.38, 0),
            4: (0.44, 0),
            7: (0.40, 0),
            8: (0.42, 0),
            11: (0.40, 0),
            12: (0.44, 0),
            15: (0.46, 0),
        }
        perc_b1 = {3: (0.58, 0), 10: (0.64, 2), 14: (0.54, -2)}
        specs = [
            ("House Kick", "kick-house", 1, _tile_bar_pattern(step_count, kick_b1)),
            (
                "House Clap",
                "clap-house",
                3,
                _tile_bar_pattern(
                    step_count,
                    clap_b1,
                    clap_b2,
                    {14: (0.64, 0), 15: (0.78, 0)} if is_horizontal_fill else None,
                ),
            ),
            ("Open Hi-Hat", "hat-drill-open", 4, _tile_bar_pattern(step_count, ohat_b1)),
            ("Shuffle Hat", "hat-trap-closed", 4, _tile_bar_pattern(step_count, chat_b1)),
            ("House Conga", "perc-conga-latin", 4, _tile_bar_pattern(step_count, perc_b1)),
        ]
    elif genre == "boom_bap":
        swing = 0.21
        kick_b1 = {0: (0.95, 0), 2: (0.72, 0), 7: (0.82, 0), 10: (0.90, 0)}
        kick_b2 = {0: (0.95, 0), 7: (0.80, 0), 9: (0.68, 0), 10: (0.92, 0)}
        snare_b1 = {4: (0.94, 0), 9: (0.36, 0), 12: (0.95, 0), 15: (0.40, 0)}
        snare_b2 = {4: (0.94, 0), 12: (0.96, 0), 14: (0.46, 0)}
        hat_b1 = {
            0: (0.74, 0),
            2: (0.50, 0),
            4: (0.70, 0),
            6: (0.48, 0),
            8: (0.72, 0),
            10: (0.52, 0),
            12: (0.68, 0),
            14: (0.50, 0),
        }
        ohat_b2 = {14: (0.68, 0)}
        specs = [
            ("Boom Bap Kick", "kick-boombap", 1, _tile_bar_pattern(step_count, kick_b1, kick_b2)),
            (
                "Boom Bap Snare",
                "snare-boombap",
                2,
                _tile_bar_pattern(
                    step_count,
                    snare_b1,
                    snare_b2,
                    {13: (0.55, 0), 14: (0.72, 0), 15: (0.86, 0)} if is_horizontal_fill else None,
                ),
            ),
            ("Swung Hat", "hat-trap-closed", 4, _tile_bar_pattern(step_count, hat_b1)),
            ("Open Hat", "hat-drill-open", 4, _tile_bar_pattern(step_count, {}, ohat_b2)),
        ]
    elif genre == "pop":
        swing = 0.05
        kick_b1 = {0: (0.94, 0), 6: (0.82, 0), 8: (0.90, 0), 14: (0.76, 0)}
        kick_b2 = {0: (0.94, 0), 6: (0.82, 0), 8: (0.90, 0), 11: (0.70, 0)}
        snare_b1 = {4: (0.90, 0), 12: (0.92, 0)}
        clap_b1 = {4: (0.76, 0), 12: (0.80, 0)}
        hat_b1 = {
            0: (0.74, 0),
            2: (0.56, 0),
            4: (0.70, 0),
            6: (0.58, 0),
            8: (0.74, 0),
            10: (0.56, 0),
            12: (0.70, 0),
            14: (0.62, 0),
            15: (0.48, 0),
        }
        specs = [
            ("Pop Kick", "kick-house", 1, _tile_bar_pattern(step_count, kick_b1, kick_b2)),
            (
                "Pop Snare",
                "snare-trap",
                2,
                _tile_bar_pattern(
                    step_count,
                    snare_b1,
                    snare_b1,
                    {14: (0.64, 0), 15: (0.78, 0)} if is_horizontal_fill else None,
                ),
            ),
            ("Pop Clap", "clap-house", 3, _tile_bar_pattern(step_count, clap_b1)),
            ("Pop Hi-Hat", "hat-trap-closed", 4, _tile_bar_pattern(step_count, hat_b1)),
        ]
    elif genre == "rnb":
        swing = 0.18
        kick_b1 = {0: (0.90, 0), 6: (0.76, 0), 10: (0.84, 0)}
        kick_b2 = {0: (0.90, 0), 11: (0.78, 0)}
        snare_b1 = {4: (0.82, 0), 12: (0.84, 0), 15: (0.34, 0)}
        rim_b1 = {4: (0.72, 0), 9: (0.44, 0), 12: (0.74, 0)}
        hat_b1 = {
            0: (0.62, 0),
            2: (0.42, 0),
            4: (0.58, 0),
            6: (0.44, 0),
            8: (0.60, 0),
            10: (0.42, 0),
            12: (0.58, 0),
            14: (0.48, 0),
        }
        ohat_b1 = {6: (0.54, 0)}
        specs = [
            ("R&B Kick", "kick-lofi", 1, _tile_bar_pattern(step_count, kick_b1, kick_b2)),
            (
                "R&B Snare",
                "snare-lofi",
                2,
                _tile_bar_pattern(
                    step_count,
                    snare_b1,
                    snare_b1,
                    {14: (0.52, 0), 15: (0.66, 0)} if is_horizontal_fill else None,
                ),
            ),
            ("Rim Perc", "perc-rim-wood", 3, _tile_bar_pattern(step_count, rim_b1)),
            ("Silky Hat", "hat-trap-closed", 4, _tile_bar_pattern(step_count, hat_b1)),
            (
                "Airy Open Hat",
                "hat-drill-open",
                4,
                _tile_bar_pattern(step_count, ohat_b1, {14: (0.58, 0)}),
            ),
        ]
    else:  # edm
        swing = 0.04
        kick_b1 = {0: (0.98, 0), 4: (0.94, 0), 8: (0.96, 0), 12: (0.94, 0)}
        clap_b1 = {4: (0.92, 0), 12: (0.94, 0)}
        snare_turn = {12: (0.86, 0), 13: (0.74, 0), 14: (0.84, 0), 15: (0.94, 0)}
        ohat_b1 = {2: (0.82, 0), 6: (0.80, 0), 10: (0.82, 0), 14: (0.84, 0)}
        chat_b1 = {i: (0.48 if i % 2 == 0 else 0.36, 0) for i in range(16)}
        specs = [
            ("EDM Kick", "kick-house", 1, _tile_bar_pattern(step_count, kick_b1)),
            ("EDM Clap", "clap-house", 3, _tile_bar_pattern(step_count, clap_b1)),
            (
                "EDM Snare",
                "snare-trap",
                2,
                _tile_bar_pattern(step_count, {4: (0.72, 0), 12: (0.76, 0)}, turnaround=snare_turn),
            ),
            ("Open Hi-Hat", "hat-drill-open", 4, _tile_bar_pattern(step_count, ohat_b1)),
            ("16th Hat", "hat-trap-closed", 4, _tile_bar_pattern(step_count, chat_b1)),
        ]

    kick_steps = sorted(specs[0][3].keys())
    parts: list[dict[str, Any]] = []
    for label, preset_id, insert_idx, step_spec in specs:
        meta = PRESET_CATALOG[preset_id]
        parts.append(
            {
                "role": "drums",
                "name": label,
                "kind": meta.kind,
                "color": meta.color,
                "instrument_json": build_preset_instrument_json(preset_id),
                "mixer_insert_index": insert_idx,
                "steps": _steps_from_spec(step_count, step_spec),
                "notes": [],
            }
        )
    return parts, swing, kick_steps


class RuleBasedMockBeatFillProvider:
    """Style-, genre-, & theory-aware producer Beat Maker / Fill engine (zero-key fallback)."""

    name = FALLBACK_PROVIDER_NAME
    last_token_usage: TokenUsage | None = None

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
        del retry_feedback
        bpb = beats_per_bar_for_sig(req.time_signature)
        max_beats = round(req.bars * bpb, 4)
        step_count = max(16, min(64, int(round(max_beats * 4))))

        seed = hashlib.sha256(
            f"{req.mode}|{req.fill_mode}|{req.genre}|{req.prompt}|{req.key}|{req.bpm}|{req.bars}".encode()
        ).digest()
        plan = parse_prompt_music_plan(req.prompt, req.genre)
        genre = normalize_genre(req.genre, req.prompt)
        scale_pcs = _scale_pcs_for_request(req)
        ctx = req.context
        bar_chords = ctx.bar_chords if ctx and ctx.bar_chords else []
        is_minor = "minor" in req.key.lower() or "m" == req.key.strip().lower()[-1:]
        prog_spec = (
            plan.style.chord_progression_minor if is_minor else plan.style.chord_progression_major
        )

        def root_for_bar(bar_idx: int) -> int:
            if bar_chords:
                r = bar_chords[bar_idx % len(bar_chords)].root_midi
            else:
                tonic_pc = scale_pcs[0] if scale_pcs else 0
                base = 36 + tonic_pc
                deg = (
                    prog_spec[bar_idx % len(prog_spec)][0]
                    if prog_spec
                    else [0, 5, 2, 6][bar_idx % 4]
                )
                r = _scale_degree_pitch(base, scale_pcs, deg)
            lo_bass = 32 if plan.heavy_808 else 36
            hi_bass = 46 if plan.heavy_808 else 47
            while r > hi_bass:
                r -= 12
            while r < lo_bass:
                r += 12
            return _snap_pitch_to_scale(r, scale_pcs)

        def pick_role_preset(role_name: str):
            locked = plan.named_instruments.get(role_name)
            if locked and locked in PRESET_CATALOG:
                return PRESET_CATALOG[locked]
            if role_name == "bass":
                if plan.heavy_808:
                    pid = "glide-808" if plan.glide_808 else "saturated-808"
                    return PRESET_CATALOG[pid]
                return PRESET_CATALOG.get(plan.style.preferred_808_preset) or pick_preset_for_role(
                    genre, "bass", req.prompt
                )
            if role_name == "chords":
                return PRESET_CATALOG.get(plan.style.default_chords_preset) or pick_preset_for_role(
                    genre, "chords", req.prompt
                )
            if role_name == "lead":
                return PRESET_CATALOG.get(plan.style.default_lead_preset) or pick_preset_for_role(
                    genre, "lead", req.prompt
                )
            if role_name == "pad":
                return PRESET_CATALOG.get(plan.style.default_pad_preset) or pick_preset_for_role(
                    genre, "pad", req.prompt
                )
            return pick_preset_for_role(genre, role_name, req.prompt)

        roles = list(dict.fromkeys(req.target_roles or ["drums", "bass"]))
        is_horizontal_fill = req.mode == "fill" and req.fill_mode == "horizontal"
        drum_parts, swing, kick_steps = _build_genre_drums(
            genre,
            step_count,
            seed,
            is_horizontal_fill=is_horizontal_fill,
            prompt=req.prompt,
            plan=plan,
        )

        parts: list[dict[str, Any]] = []
        if "drums" in roles:
            parts.extend(drum_parts)
            # Add transition FX layer for full-song arrangements or atmospheric styles
            if req.song_bars >= 16 or plan.style.default_fx_preset:
                fx_pid = plan.style.default_fx_preset or "fx-riser"
                fx_meta = PRESET_CATALOG.get(fx_pid, PRESET_CATALOG["fx-riser"])
                fx_steps_spec: StepSpec = (
                    {0: (0.48, 0), 16: (0.44, 0), 32: (0.48, 0), 48: (0.44, 0)}
                    if "vinyl" in fx_meta.id
                    else {max(0, step_count - 8): (0.72, 0)}
                )
                parts.append(
                    {
                        "role": "drums",
                        "name": fx_meta.name,
                        "kind": fx_meta.kind,
                        "color": fx_meta.color,
                        "instrument_json": build_preset_instrument_json(fx_meta.id),
                        "mixer_insert_index": 10,
                        "steps": _steps_from_spec(step_count, fx_steps_spec),
                        "notes": [],
                    }
                )
                # For full songs with vinyl texture, also include Synth Riser for transitions
                if req.song_bars >= 16 and fx_meta.id != "fx-riser":
                    riser_meta = PRESET_CATALOG["fx-riser"]
                    parts.append(
                        {
                            "role": "drums",
                            "name": riser_meta.name,
                            "kind": riser_meta.kind,
                            "color": riser_meta.color,
                            "instrument_json": build_preset_instrument_json(riser_meta.id),
                            "mixer_insert_index": 10,
                            "steps": _steps_from_spec(
                                step_count, {max(0, step_count - 8): (0.72, 0)}
                            ),
                            "notes": [],
                        }
                    )

        # ── Kick-locked Heavy / Gliding 808 or Bass ──────────────────────────
        if "bass" in roles:
            bass_preset = pick_role_preset("bass")
            bass_notes: list[dict[str, Any]] = []
            is_glide = bass_preset.id == "glide-808" or plan.glide_808
            for bar_idx in range(req.bars):
                b0 = bar_idx * bpb
                b1 = min(max_beats, (bar_idx + 1) * bpb)
                r = root_for_bar(bar_idx)
                fifth = _scale_degree_pitch(r, scale_pcs, 4)
                if fifth > 52:
                    fifth -= 12
                octave_up = min(56, r + 12)

                if genre in ("house", "edm"):
                    onsets = [
                        (0.5, r, 0.90),
                        (1.5, r, 0.84),
                        (2.5, fifth, 0.88),
                        (3.5, octave_up if bar_idx % 2 else r, 0.82),
                    ]
                    for rel, p, vel in onsets:
                        st = b0 + rel
                        if st < b1 - 0.1:
                            bass_notes.append(
                                {
                                    "pitch": _snap_pitch_to_scale(p, scale_pcs),
                                    "start": round(st, 4),
                                    "duration": round(min(0.75, b1 - st), 4),
                                    "velocity": vel,
                                }
                            )
                else:
                    bar_kicks = sorted(
                        (s - bar_idx * 16) * 0.25
                        for s in kick_steps
                        if bar_idx * 16 <= s < (bar_idx + 1) * 16
                    )
                    if not bar_kicks:
                        bar_kicks = (
                            [0.0, 2.5] if plan.style.id == "ovo_late_night" else [0.0, 1.5, 2.5]
                        )
                    max_sustain = 3.25 if plan.heavy_808 else 1.85
                    for k_idx, rel in enumerate(bar_kicks):
                        st = b0 + rel
                        if st >= b1 - 0.0625:
                            continue
                        next_st = b0 + bar_kicks[k_idx + 1] if k_idx + 1 < len(bar_kicks) else b1
                        dur = max(0.35, min(max_sustain, (next_st - st) - 0.04))
                        if k_idx == 0:
                            p = r
                            vel = 0.97 if plan.heavy_808 else 0.94
                        elif k_idx == len(bar_kicks) - 1 and bar_idx % 2 == 1:
                            p = octave_up if (is_glide or genre == "trap") else fifth
                            vel = 0.92 if plan.heavy_808 else 0.86
                        else:
                            p = fifth if (k_idx % 2 == 1 and genre not in ("trap",)) else r
                            vel = 0.91 if plan.heavy_808 else 0.85
                        bass_notes.append(
                            {
                                "pitch": _snap_pitch_to_scale(p, scale_pcs),
                                "start": round(st, 4),
                                "duration": round(min(dur, max_beats - st), 4),
                                "velocity": vel,
                            }
                        )
                    # Add expressive octave glide tail on bar 2/4 for glide-808
                    if is_glide and bar_idx % 2 == 1 and b0 + 3.5 < b1 - 0.05:
                        bass_notes.append(
                            {
                                "pitch": _snap_pitch_to_scale(octave_up, scale_pcs),
                                "start": round(b0 + 3.5, 4),
                                "duration": round(min(0.45, b1 - (b0 + 3.5)), 4),
                                "velocity": 0.88,
                            }
                        )

            parts.append(
                {
                    "role": "bass",
                    "name": bass_preset.name,
                    "kind": bass_preset.kind,
                    "color": ROLE_COLOR["bass"],
                    "instrument_json": build_preset_instrument_json(bass_preset.id),
                    "mixer_insert_index": ROLE_MIXER_INSERT["bass"],
                    "steps": [],
                    "notes": bass_notes,
                }
            )

        # ── Voice-led 7th/9th Chords & Atmospheric Pad ───────────────────────
        for harmonic_role in ("chords", "pad"):
            if harmonic_role not in roles:
                continue
            preset = pick_role_preset(harmonic_role)
            chord_notes: list[dict[str, Any]] = []
            use_seventh = plan.style.id in ("ovo_late_night", "lofi", "rnb", "boom_bap", "house")
            strum_step = (
                0.018
                if harmonic_role == "chords" and plan.style.id in ("ovo_late_night", "lofi", "rnb")
                else 0.0
            )
            for bar_idx in range(req.bars):
                b0 = bar_idx * bpb
                b1 = min(max_beats, (bar_idx + 1) * bpb)
                r = root_for_bar(bar_idx)
                center_pitch = 57 if plan.style.id == "ovo_late_night" else 60
                voicing = _voice_lead_chord(r, scale_pcs, seventh=use_seventh, center=center_pitch)

                if harmonic_role == "pad":
                    hits = [(0.0, max(1.0, b1 - b0 - 0.12), 0.64)]
                elif plan.style.id == "ovo_late_night":
                    # Warm nocturnal half-time Rhodes/piano chords with bar 2/4 anticipation
                    hits = (
                        [(0.0, max(1.0, b1 - b0 - 0.12), 0.72)]
                        if bar_idx % 2 == 0
                        else [(0.0, 2.5, 0.70), (2.75, max(0.5, b1 - (b0 + 2.75) - 0.08), 0.62)]
                    )
                elif genre == "trap":
                    hits = [(0.0, max(1.0, b1 - b0 - 0.15), 0.68)]
                elif genre == "house":
                    hits = [(0.5, 0.75, 0.74), (2.0, 0.75, 0.70), (3.5, 0.45, 0.66)]
                elif genre in ("lofi", "rnb", "boom_bap"):
                    hits = [(0.0, 2.25, 0.72), (2.5, max(0.5, b1 - (b0 + 2.5) - 0.1), 0.64)]
                else:
                    hits = [(0.0, 1.75, 0.76), (2.0, 1.75, 0.72)]

                for rel, dur, vel in hits:
                    st_base = b0 + rel
                    if st_base >= b1 - 0.0625:
                        continue
                    for idx_t, pitch in enumerate(voicing):
                        st = min(b1 - 0.12, st_base + idx_t * strum_step)
                        clamped_dur = max(0.25, min(dur, b1 - st))
                        chord_notes.append(
                            {
                                "pitch": _snap_pitch_to_scale(pitch, scale_pcs),
                                "start": round(st, 4),
                                "duration": round(clamped_dur, 4),
                                "velocity": round(max(0.42, vel - idx_t * 0.03), 3),
                            }
                        )

            parts.append(
                {
                    "role": harmonic_role,
                    "name": preset.name,
                    "kind": preset.kind,
                    "color": ROLE_COLOR[harmonic_role],
                    "instrument_json": build_preset_instrument_json(preset.id),
                    "mixer_insert_index": ROLE_MIXER_INSERT[harmonic_role],
                    "steps": [],
                    "notes": chord_notes,
                }
            )

        # ── Expressive Phrased Lead / Solo Violin / Arp ──────────────────────
        for melodic_role in ("lead", "arp"):
            if melodic_role not in roles:
                continue
            preset = pick_role_preset(melodic_role)
            mel_notes: list[dict[str, Any]] = []

            if melodic_role == "arp":
                pattern_degs = (
                    [0, 2, 4, 6, 4, 2] if genre in ("lofi", "rnb") else [0, 2, 4, 7, 4, 2]
                )
                for bar_idx in range(req.bars):
                    b0 = bar_idx * bpb
                    r = root_for_bar(bar_idx) + 24
                    for step_i in range(int(bpb * 2)):
                        if step_i in (3, 7):
                            continue
                        st = b0 + step_i * 0.5
                        if st >= max_beats - 0.05:
                            break
                        deg = pattern_degs[(step_i + seed[bar_idx % len(seed)]) % len(pattern_degs)]
                        p = _scale_degree_pitch(r, scale_pcs, deg)
                        while p > 81:
                            p -= 12
                        mel_notes.append(
                            {
                                "pitch": p,
                                "start": round(st, 4),
                                "duration": round(min(0.42, max_beats - st), 4),
                                "velocity": 0.78 if step_i % 2 == 0 else 0.64,
                            }
                        )
            elif preset.id == "solo-violin":
                # Lyrical, sustained emotive violin solo phrasing (A - A' - B - B' across 4 bars)
                violin_bars = [
                    # Bar 1: yearning ascending minor-6th call + sustained vibrato hold
                    [(0.0, 4, 1.25, 0.78), (1.25, 5, 0.5, 0.72), (1.75, 4, 1.5, 0.86)],
                    # Bar 2: tender descending response with breath before bar 3
                    [
                        (0.5, 2, 0.75, 0.74),
                        (1.25, 4, 0.5, 0.80),
                        (1.75, 2, 0.75, 0.76),
                        (2.5, 0, 1.15, 0.72),
                    ],
                    # Bar 3: emotional peak climbing to octave + 9th
                    [
                        (0.0, 7, 1.0, 0.88),
                        (1.0, 6, 0.5, 0.80),
                        (1.5, 5, 0.75, 0.82),
                        (2.5, 4, 1.25, 0.84),
                    ],
                    # Bar 4: haunting late-night cadence resolving down to tonic
                    [(0.25, 2, 0.75, 0.76), (1.0, 1, 0.5, 0.70), (1.5, 0, 1.75, 0.80)],
                ]
                for bar_idx in range(req.bars):
                    b0 = bar_idx * bpb
                    r = root_for_bar(bar_idx) + 24
                    motif = violin_bars[bar_idx % len(violin_bars)]
                    for rel, deg, dur, vel in motif:
                        st = b0 + rel
                        if st >= max_beats - 0.05:
                            continue
                        p = _scale_degree_pitch(r, scale_pcs, deg)
                        while p > 84:
                            p -= 12
                        while p < 62:
                            p += 12
                        mel_notes.append(
                            {
                                "pitch": p,
                                "start": round(st, 4),
                                "duration": round(min(dur, max_beats - st), 4),
                                "velocity": vel,
                            }
                        )
            else:
                # Genre-authentic A-A'-B-B' phrased topline with intentional rests
                phrase_a = (
                    [
                        (0.0, 4, 0.75, 0.84),
                        (1.0, 2, 0.5, 0.72),
                        (1.5, 4, 1.0, 0.80),
                        (3.0, 5, 0.5, 0.76),
                    ]
                    if genre in ("trap", "boom_bap")
                    else [(0.5, 4, 0.75, 0.80), (1.5, 2, 0.75, 0.74), (2.5, 0, 1.0, 0.82)]
                    if genre in ("lofi", "rnb")
                    else [
                        (0.0, 4, 0.5, 0.84),
                        (0.75, 5, 0.5, 0.78),
                        (1.5, 4, 0.75, 0.82),
                        (2.5, 2, 1.0, 0.76),
                    ]
                )
                phrase_b = (
                    [(0.0, 4, 0.5, 0.82), (0.75, 2, 0.75, 0.76), (2.0, 0, 1.25, 0.86)]
                    if genre in ("trap", "boom_bap")
                    else [(0.5, 6, 0.5, 0.78), (1.25, 4, 0.75, 0.76), (2.5, 2, 1.0, 0.80)]
                    if genre in ("lofi", "rnb")
                    else [
                        (0.0, 7, 0.5, 0.86),
                        (0.5, 5, 0.5, 0.76),
                        (1.25, 4, 0.75, 0.82),
                        (2.5, 0, 1.25, 0.84),
                    ]
                )
                shift = 0 if seed[1] % 2 == 0 else 2
                for bar_idx in range(req.bars):
                    b0 = bar_idx * bpb
                    r = root_for_bar(bar_idx) + 24
                    motif = phrase_a if bar_idx % 2 == 0 else phrase_b
                    for rel, deg, dur, vel in motif:
                        st = b0 + rel
                        if st >= max_beats - 0.05:
                            continue
                        p = _scale_degree_pitch(r, scale_pcs, deg + shift)
                        while p > 82:
                            p -= 12
                        while p < 60:
                            p += 12
                        mel_notes.append(
                            {
                                "pitch": p,
                                "start": round(st, 4),
                                "duration": round(min(dur, max_beats - st), 4),
                                "velocity": vel,
                            }
                        )

            parts.append(
                {
                    "role": melodic_role,
                    "name": preset.name,
                    "kind": preset.kind,
                    "color": ROLE_COLOR[melodic_role],
                    "instrument_json": build_preset_instrument_json(preset.id),
                    "mixer_insert_index": ROLE_MIXER_INSERT[melodic_role],
                    "steps": [],
                    "notes": mel_notes,
                }
            )

        style_label = (
            plan.style.label if plan.style_explicitly_matched else genre.replace("_", " ").title()
        )
        label_prefix = "AI Fill" if req.mode == "fill" else f"AI {style_label}"
        payload: dict[str, Any] = {
            "pattern_name": f"{label_prefix} ({req.key})",
            "swing": swing,
            "parts": parts,
        }
        if req.mode == "beat" and req.song_bars >= 16:
            avail_roles = list(dict.fromkeys(str(p["role"]) for p in parts))
            arr_specs = default_arrangement_plan(req.song_bars, avail_roles, plan)
            payload["arr"] = [[s.name, s.bars, s.active_roles, s.variation] for s in arr_specs]
        return json.dumps(payload)


def select_beat_fill_providers(settings: Settings) -> list[BeatFillProvider]:
    """Return the ordered failover chain of providers for the configured LLM_PROVIDER mode."""
    mode = settings.llm_provider.lower().strip()
    if mode == "mock":
        return [RuleBasedMockBeatFillProvider()]
    if mode == "openai":
        if settings.openai_api_key:
            return [OpenAIBeatFillProvider(settings)]
        return [RuleBasedMockBeatFillProvider()]
    if mode == "gemini":
        if settings.gemini_api_key:
            return [GeminiBeatFillProvider(settings)]
        return [RuleBasedMockBeatFillProvider()]

    # auto mode: OpenAI -> Gemini -> built-in producer fallback
    chain: list[BeatFillProvider] = []
    if settings.openai_api_key:
        chain.append(OpenAIBeatFillProvider(settings))
    if settings.gemini_api_key:
        chain.append(GeminiBeatFillProvider(settings))
    chain.append(RuleBasedMockBeatFillProvider())
    return chain


def select_beat_fill_provider(settings: Settings) -> BeatFillProvider:
    return select_beat_fill_providers(settings)[0]


class BeatFillService:
    """Runs Beat Maker / Context Fill with schema validation, repair, and quality-gate retry."""

    def __init__(self, provider: BeatFillProvider, max_attempts: int = 2) -> None:
        self.provider = provider
        self.max_attempts = max(1, max_attempts)

    def generate(self, req: BeatFillRequest) -> BeatFillResult:
        start_ns = time.monotonic_ns()
        skip_quality_gate = _is_fallback_provider_name(self.provider.name)
        try:
            return self._generate_single(req, start_ns=start_ns)
        except ProviderOutputError as exc:
            # After provider-level empty/truncated retries, try smaller role chunks once.
            if (
                not skip_quality_gate
                and exc.error_kind in _RETRYABLE_OUTPUT_KINDS
                and _should_chunk_beat_request(req)
            ):
                logger.warning(
                    "Single-call beat hit %s; retrying as role chunks",
                    exc.error_kind,
                )
                return self._generate_chunked(req, start_ns=start_ns)
            raise

    def _generate_single(
        self,
        req: BeatFillRequest,
        *,
        start_ns: int | None = None,
    ) -> BeatFillResult:
        started = time.monotonic_ns() if start_ns is None else start_ns
        scale_pcs = _scale_pcs_for_request(req)
        feedback: str | None = None
        last_err: Exception | None = None
        accum_usage: TokenUsage | None = None
        skip_quality_gate = _is_fallback_provider_name(self.provider.name)

        for attempt in range(1, self.max_attempts + 1):
            try:
                raw = self.provider.generate_raw_json(req, retry_feedback=feedback)
            except ProviderOutputError:
                raise
            call_usage = getattr(self.provider, "last_token_usage", None)
            if isinstance(call_usage, TokenUsage):
                accum_usage = call_usage if accum_usage is None else accum_usage + call_usage
            try:
                normalized, warnings = validate_and_normalize_beat_fill(
                    raw,
                    bars=req.bars,
                    time_signature=req.time_signature,
                    scale_pcs=scale_pcs,
                    scale_lock=req.scale_lock,
                    genre=req.genre,
                    prompt=req.prompt,
                    song_bars=req.song_bars,
                )
                if not skip_quality_gate:
                    assert_beat_fill_quality(
                        normalized,
                        bars=req.bars,
                        time_signature=req.time_signature,
                        song_bars=req.song_bars,
                        target_roles=req.target_roles,
                    )
                latency_ms = int((time.monotonic_ns() - started) / 1_000_000)
                cost = _estimate_cost(self.provider.name, attempt, accum_usage)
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
                    token_usage=accum_usage,
                    arrangement_sections=normalized.get("arrangement_sections", []),
                    total_bars=int(normalized.get("total_bars", req.bars)),
                    style_profile=normalized.get("style_profile"),
                )
            except ValueError as exc:
                last_err = exc
                # Short corrective message for the next OpenAI/Gemini attempt.
                feedback = str(exc)[:280]

        raise ValueError(
            f"AI {req.mode} failed schema/quality validation after "
            f"{self.max_attempts} attempts: {last_err}"
        ) from last_err

    def _generate_chunked(self, req: BeatFillRequest, *, start_ns: int) -> BeatFillResult:
        """Generate long multi-role songs in role chunks, then merge + quality-gate."""
        scale_pcs = _scale_pcs_for_request(req)
        roles = list(dict.fromkeys(req.target_roles or ["drums", "bass"]))
        chunks = _role_generation_chunks(roles)
        merged_parts: list[dict[str, Any]] = []
        warnings: list[str] = []
        accum_usage: TokenUsage | None = None
        pattern_name = "AI Pattern"
        swing = 0.0
        step_count = 16
        length_beats = float(req.bars * beats_per_bar_for_sig(req.time_signature))
        style_profile: str | None = None
        attempts = 0

        for chunk_roles in chunks:
            # Motif-only request keeps each LLM JSON small; arrangement expands later.
            chunk_req = BeatFillRequest(
                mode=req.mode,
                prompt=req.prompt,
                genre=req.genre,
                key=req.key,
                bpm=req.bpm,
                bars=req.bars,
                time_signature=req.time_signature,
                scale_lock=req.scale_lock,
                target_roles=chunk_roles,
                fill_mode=req.fill_mode,
                context=req.context,
                song_bars=req.bars,
            )
            feedback: str | None = None
            last_err: Exception | None = None
            chunk_ok = False
            for _attempt in range(1, self.max_attempts + 1):
                attempts += 1
                raw = self.provider.generate_raw_json(chunk_req, retry_feedback=feedback)
                call_usage = getattr(self.provider, "last_token_usage", None)
                if isinstance(call_usage, TokenUsage):
                    accum_usage = call_usage if accum_usage is None else accum_usage + call_usage
                try:
                    normalized, chunk_warnings = validate_and_normalize_beat_fill(
                        raw,
                        bars=req.bars,
                        time_signature=req.time_signature,
                        scale_pcs=scale_pcs,
                        scale_lock=req.scale_lock,
                        genre=req.genre,
                        prompt=req.prompt,
                        song_bars=req.bars,
                    )
                    pattern_name = str(normalized.get("pattern_name") or pattern_name)
                    swing = float(normalized.get("swing", swing))
                    step_count = int(normalized.get("step_count") or step_count)
                    length_beats = float(normalized.get("length_beats") or length_beats)
                    style_profile = normalized.get("style_profile") or style_profile
                    wanted = set(chunk_roles)
                    # Keep only roles asked for this chunk (LLMs sometimes over-emit).
                    filtered = [
                        p
                        for p in list(normalized.get("parts") or [])
                        if str(p.get("role")) in wanted
                    ]
                    if not filtered:
                        raise ValueError(
                            f"Chunk {chunk_roles} returned no parts for the requested roles."
                        )
                    merged_parts.extend(filtered)
                    warnings.extend(chunk_warnings)
                    chunk_ok = True
                    break
                except ValueError as exc:
                    last_err = exc
                    feedback = str(exc)[:280]
            if not chunk_ok:
                raise ValueError(
                    f"AI beat chunk {chunk_roles} failed after {self.max_attempts} attempts: "
                    f"{last_err}"
                ) from last_err

        merged_payload = {
            "pattern_name": pattern_name,
            "swing": swing,
            "parts": merged_parts,
            "arrangement": [],
        }
        normalized, merge_warnings = validate_and_normalize_beat_fill(
            json.dumps(merged_payload),
            bars=req.bars,
            time_signature=req.time_signature,
            scale_pcs=scale_pcs,
            scale_lock=req.scale_lock,
            genre=req.genre,
            prompt=req.prompt,
            song_bars=req.song_bars,
        )
        warnings.extend(merge_warnings)
        warnings.append(
            f"Generated full-song beat in {len(chunks)} role chunks to stay within token budgets."
        )
        assert_beat_fill_quality(
            normalized,
            bars=req.bars,
            time_signature=req.time_signature,
            song_bars=req.song_bars,
            target_roles=req.target_roles,
        )
        latency_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        cost = _estimate_cost(self.provider.name, max(1, attempts), accum_usage)
        return BeatFillResult(
            pattern_name=normalized["pattern_name"],
            step_count=normalized["step_count"],
            length_beats=normalized["length_beats"],
            swing=normalized["swing"],
            parts=normalized["parts"],
            provider=self.provider.name,
            attempts=max(1, attempts),
            latency_ms=latency_ms,
            cost_estimate=cost,
            warnings=warnings,
            token_usage=accum_usage,
            arrangement_sections=normalized.get("arrangement_sections", []),
            total_bars=int(normalized.get("total_bars", req.song_bars)),
            style_profile=normalized.get("style_profile") or style_profile,
        )


def _is_fallback_provider_name(provider_name: str) -> bool:
    return provider_name in (FALLBACK_PROVIDER_NAME, "mock")
