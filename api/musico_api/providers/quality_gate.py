"""Server-side repair + musical quality gate for LLM beat/melody/chord JSON."""

from __future__ import annotations

from typing import Any

from musico_api.providers.provider_status import ProviderOutputError

# Melodic MIDI range expectations by role (inclusive). Soft enough for genre
# variation while still catching clearly unusable ranges (e.g. violin at MIDI 20).
_ROLE_PITCH_RANGE: dict[str, tuple[int, int]] = {
    "bass": (24, 60),
    "chords": (40, 88),
    "pad": (40, 88),
    "lead": (48, 96),
    "arp": (48, 96),
}
# Roles that are optional enrichments — missing them is a warning-level gap, not a hard fail.
_OPTIONAL_ROLES = frozenset({"pad", "arp"})


def repair_notes(
    notes: list[dict[str, Any]],
    *,
    max_beats: float,
    scale_pcs: list[int] | None,
    scale_lock: bool,
    role: str,
    snap_pitch_fn: Any,
) -> list[dict[str, Any]]:
    """Clamp timing/velocity, snap scale, drop invalid notes, and resolve overlaps."""
    cleaned: list[dict[str, Any]] = []
    for raw in notes:
        try:
            pitch = int(round(float(raw["pitch"])))
            start = float(raw["start"])
            duration = float(raw["duration"])
            velocity = float(raw.get("velocity", 0.85))
        except (KeyError, TypeError, ValueError):
            continue
        if start >= max_beats:
            continue
        duration = max(0.0625, min(16.0, duration, max_beats - start))
        if duration <= 0:
            continue
        velocity = max(0.05, min(1.0, velocity))
        pitch = max(24, min(108, pitch))
        if scale_lock and role != "drums" and scale_pcs:
            pitch = int(snap_pitch_fn(pitch, scale_pcs))
        cleaned.append(
            {
                "pitch": pitch,
                "start": round(start, 4),
                "duration": round(duration, 4),
                "velocity": round(velocity, 3),
            }
        )

    cleaned.sort(key=lambda n: (n["start"], n["pitch"]))
    # Resolve same-pitch overlaps by truncating the earlier note.
    by_pitch: dict[int, list[dict[str, Any]]] = {}
    for note in cleaned:
        by_pitch.setdefault(int(note["pitch"]), []).append(note)
    repaired: list[dict[str, Any]] = []
    for pitch_notes in by_pitch.values():
        for idx, note in enumerate(pitch_notes):
            end = note["start"] + note["duration"]
            if idx + 1 < len(pitch_notes):
                next_start = pitch_notes[idx + 1]["start"]
                if end > next_start:
                    note = {
                        **note,
                        "duration": round(max(0.0625, next_start - note["start"]), 4),
                    }
            if note["duration"] > 0:
                repaired.append(note)
    repaired.sort(key=lambda n: (n["start"], n["pitch"]))
    return repaired


def repair_steps(steps: list[dict[str, Any]], step_count: int) -> list[dict[str, Any]]:
    """Normalize a step grid to exact length with clamped velocities/offsets."""
    out: list[dict[str, Any]] = []
    for i in range(step_count):
        if i < len(steps) and isinstance(steps[i], dict):
            raw = steps[i]
            try:
                vel = float(raw.get("velocity", 0.85))
            except (TypeError, ValueError):
                vel = 0.85
            try:
                poff = int(raw.get("pitch_offset", 0))
            except (TypeError, ValueError):
                poff = 0
            out.append(
                {
                    "active": bool(raw.get("active", False)),
                    "velocity": round(max(0.05, min(1.0, vel)), 3),
                    "pitch_offset": max(-24, min(24, poff)),
                }
            )
        else:
            out.append({"active": False, "velocity": 0.85, "pitch_offset": 0})
    return out


def _bar_signature(steps: list[dict[str, Any]], bar_idx: int) -> tuple[int, ...]:
    base = bar_idx * 16
    sig: list[int] = []
    for i in range(16):
        idx = base + i
        if idx < len(steps) and steps[idx].get("active"):
            sig.append(i)
    return tuple(sig)


def _notes_bar_signature(notes: list[dict[str, Any]], bar_idx: int, bpb: float) -> tuple[int, ...]:
    start = bar_idx * bpb
    end = start + bpb
    cells: list[int] = []
    for n in notes:
        if start <= float(n["start"]) < end:
            # Quantize to 16th-note cells within the bar.
            cell = int(round(((float(n["start"]) - start) / bpb) * 16))
            cells.append(cell * 128 + (int(n["pitch"]) % 12))
    return tuple(sorted(cells))


def evaluate_beat_fill_quality(
    normalized: dict[str, Any],
    *,
    bars: int,
    time_signature: str,
    song_bars: int,
    target_roles: list[str] | None = None,
) -> list[str]:
    """Return human-readable quality failures (empty list means pass)."""
    failures: list[str] = []
    parts = normalized.get("parts") or []
    if not isinstance(parts, list) or not parts:
        return ["no parts generated"]

    try:
        num_s, den_s = time_signature.split("/")
        bpb = float(int(num_s) * (4.0 / int(den_s)))
    except Exception:
        bpb = 4.0

    roles_present = {str(p.get("role")) for p in parts if isinstance(p, dict)}
    wanted = set(target_roles or [])

    drum_parts = [p for p in parts if isinstance(p, dict) and p.get("role") == "drums"]
    if "drums" in wanted or drum_parts:
        if not drum_parts:
            failures.append("empty drum lanes: drums role requested but missing")
        else:
            active_total = 0
            empty_lanes = 0
            for dp in drum_parts:
                steps = dp.get("steps") or []
                active = sum(1 for s in steps if isinstance(s, dict) and s.get("active"))
                active_total += active
                if active == 0 and not (dp.get("notes") or []):
                    empty_lanes += 1
            if empty_lanes == len(drum_parts):
                failures.append("empty drum lanes: no active drum steps")
            # Density across kit lanes (keep tolerant for sparse OVO / lo-fi pockets).
            min_hits = max(2, bars)
            max_hits = max(64, bars * 36)
            if active_total < min_hits:
                failures.append(f"too sparse: only {active_total} drum hits across {bars} bars")
            elif active_total > max_hits:
                failures.append(f"too dense: {active_total} drum hits across {bars} bars")

            # Repeated single-bar loop with no variation.
            if bars >= 2 and drum_parts:
                primary = drum_parts[0].get("steps") or []
                if isinstance(primary, list) and len(primary) >= 32:
                    sig0 = _bar_signature(primary, 0)
                    if sig0 and all(_bar_signature(primary, b) == sig0 for b in range(1, bars)):
                        failures.append("single repeated bar: drum pattern identical every bar")

    for role in ("bass", "chords", "lead", "arp", "pad"):
        if wanted and role not in wanted:
            continue
        role_parts = [p for p in parts if isinstance(p, dict) and p.get("role") == role]
        if wanted and role in wanted and not role_parts:
            if role in _OPTIONAL_ROLES:
                continue
            failures.append(f"missing required role: {role}")
            continue
        for part in role_parts:
            notes = [n for n in (part.get("notes") or []) if isinstance(n, dict)]
            if not notes:
                failures.append(f"too sparse: {role} part '{part.get('name', role)}' has no notes")
                continue
            lo, hi = _ROLE_PITCH_RANGE.get(role, (24, 108))
            out_of_range = sum(1 for n in notes if not (lo <= int(n["pitch"]) <= hi))
            if out_of_range > max(1, len(notes) // 2):
                failures.append(
                    f"melody out of range: {role} has {out_of_range}/{len(notes)} "
                    f"notes outside MIDI {lo}-{hi}"
                )
            # Melodic density bounds (per bar).
            notes_per_bar = len(notes) / max(1, bars)
            if role in ("lead", "arp") and notes_per_bar < 0.4:
                failures.append(f"too sparse: {role} averages {notes_per_bar:.1f} notes/bar")
            if role in ("lead", "arp") and notes_per_bar > 16.0:
                failures.append(f"too dense: {role} averages {notes_per_bar:.1f} notes/bar")
            if bars >= 2 and role in ("lead", "bass", "chords") and len(notes) >= 4:
                sig0 = _notes_bar_signature(notes, 0, bpb)
                if sig0 and all(
                    _notes_bar_signature(notes, b, bpb) == sig0 for b in range(1, bars)
                ):
                    failures.append(f"single repeated bar: {role} motif identical every bar")

    if song_bars >= 16:
        sections = normalized.get("arrangement_sections") or []
        if not isinstance(sections, list) or len(sections) < 3:
            failures.append("no section variation: full-song arrangement missing distinct sections")
        else:
            names = [str(s.get("name", "")).lower() for s in sections if isinstance(s, dict)]
            variations = {str(s.get("variation", "")) for s in sections if isinstance(s, dict)}
            if len(set(names)) < 3:
                failures.append("no section variation: arrangement section names not distinct")
            if len(variations) < 2:
                failures.append("no section variation: arrangement uses a single variation mode")

    if wanted and not (roles_present & (wanted - _OPTIONAL_ROLES)):
        failures.append("too sparse: none of the requested roles were generated")

    # Cap message list for retry prompts.
    return failures[:8]


def assert_beat_fill_quality(
    normalized: dict[str, Any],
    *,
    bars: int,
    time_signature: str,
    song_bars: int,
    target_roles: list[str] | None = None,
) -> None:
    failures = evaluate_beat_fill_quality(
        normalized,
        bars=bars,
        time_signature=time_signature,
        song_bars=song_bars,
        target_roles=target_roles,
    )
    if failures:
        raise ProviderOutputError(
            "Quality gate failed: " + "; ".join(failures),
            error_kind="quality_gate",
            parse_error_type="QualityGateError",
        )


def evaluate_melody_quality(
    notes: list[dict[str, Any]],
    *,
    bars: int,
    max_beats: float,
    scale_pcs: list[int] | None = None,
) -> list[str]:
    failures: list[str] = []
    if not notes:
        return ["too sparse: melody has no notes"]
    min_notes = max(3, bars)
    max_notes = max(24, bars * 14)
    if len(notes) < min_notes:
        failures.append(f"too sparse: only {len(notes)} melody notes")
    if len(notes) > max_notes:
        failures.append(f"too dense: {len(notes)} melody notes")
    out_of_range = sum(1 for n in notes if not (48 <= int(n["pitch"]) <= 84))
    if out_of_range:
        failures.append(f"melody out of range: {out_of_range} notes outside MIDI 48-84")
    if any(float(n["start"]) + float(n["duration"]) > max_beats + 0.01 for n in notes):
        failures.append("notes exceed bar count / max beats")
    if scale_pcs:
        off = sum(1 for n in notes if (int(n["pitch"]) % 12) not in scale_pcs)
        if off > len(notes) // 2:
            failures.append(f"out of scale: {off}/{len(notes)} notes not in key")
    return failures[:6]


# Strict OpenAI Structured Outputs schema for beat/fill generation.
BEAT_FILL_JSON_SCHEMA: dict[str, Any] = {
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
                    "role": {
                        "type": "string",
                        "enum": ["drums", "bass", "chords", "lead", "arp", "pad"],
                    },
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


MELODY_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["notes"],
    "properties": {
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
        }
    },
}


def openai_strict_response_format(name: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": schema,
        },
    }
