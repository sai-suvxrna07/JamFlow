from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from musico_api.providers.style_engine import PromptMusicPlan


@dataclass
class ArrangementSectionSpec:
    name: str
    section_kind: str  # intro | verse | chorus | bridge | beat_switch | outro
    bars: int
    active_roles: list[str]
    variation: str  # filtered | sparse | full | groove_b | beat_switch | climax | fade


def default_arrangement_plan(
    total_bars: int,
    available_roles: list[str],
    plan: PromptMusicPlan,
) -> list[ArrangementSectionSpec]:
    """Build a full-song arrangement scaled to total_bars (32-64 bars, or 4-bar loop)."""
    has_lead = "lead" in available_roles
    has_pad = "pad" in available_roles
    has_chords = "chords" in available_roles
    has_bass = "bass" in available_roles
    has_drums = "drums" in available_roles

    def _pick(*wanted: str) -> list[str]:
        out = [r for r in wanted if r in available_roles]
        return out or list(available_roles)

    if total_bars <= 8:
        return [
            ArrangementSectionSpec(
                name="Main Loop",
                section_kind="chorus",
                bars=max(1, total_bars),
                active_roles=list(available_roles),
                variation="full",
            )
        ]

    intro_roles = _pick("chords", "pad")
    if not intro_roles:
        intro_roles = _pick("lead", "bass", "drums")

    verse1_roles = _pick("drums", "bass", "chords")
    if not has_chords and has_pad:
        verse1_roles = _pick("drums", "bass", "pad")

    hook_roles = list(available_roles)

    verse2_roles = _pick("drums", "bass", "chords", "pad")
    if not verse2_roles:
        verse2_roles = list(available_roles)

    switch_roles = _pick("drums", "bass", "chords", "lead", "pad")
    if not has_lead and not has_pad:
        switch_roles = _pick("drums", "bass", "chords")

    outro_roles = _pick("chords", "pad", "lead") if has_lead else _pick("chords", "pad")
    if not outro_roles:
        outro_roles = _pick("bass", "drums")

    # Ensure intro & verse differ meaningfully from hook even when fewer roles exist
    if not has_drums and has_bass and "bass" in intro_roles:
        intro_roles = [r for r in intro_roles if r != "bass"] or intro_roles

    if total_bars <= 32:
        # 4 + 4 + 8 + 4 + 4 + 4 + 4 = 32 bars
        bar_map = [4, 4, 8, 4, 4, 4, 4]
    elif total_bars <= 48:
        # 4 + 8 + 8 + 8 + 8 + 8 + 4 = 48 bars
        bar_map = [4, 8, 8, 8, 8, 8, 4]
    else:
        # 4 + 8 + 12 + 8 + 8 + 16 + 8 = 64 bars
        bar_map = [4, 8, 12, 8, 8, 16, 8]

    hook_label = (
        "Hook / Violin Solo" if plan.named_instruments.get("lead") == "solo-violin" else "Hook"
    )
    switch_label = "Beat Switch"

    return [
        ArrangementSectionSpec("Intro", "intro", bar_map[0], intro_roles, "filtered"),
        ArrangementSectionSpec("Verse 1", "verse", bar_map[1], verse1_roles, "sparse"),
        ArrangementSectionSpec(hook_label, "chorus", bar_map[2], hook_roles, "full"),
        ArrangementSectionSpec("Verse 2", "verse", bar_map[3], verse2_roles, "groove_b"),
        ArrangementSectionSpec(
            switch_label, "beat_switch", bar_map[4], switch_roles, "beat_switch"
        ),
        ArrangementSectionSpec(f"Final {hook_label}", "chorus", bar_map[5], hook_roles, "climax"),
        ArrangementSectionSpec("Outro", "outro", bar_map[6], outro_roles, "fade"),
    ]


def parse_llm_arrangement_plan(
    raw_arr: Any,
    *,
    total_bars: int,
    available_roles: list[str],
    plan: PromptMusicPlan,
) -> list[ArrangementSectionSpec]:
    """Parse compact LLM `arr` entries `[[name, bars, roles, variation], ...]` safely."""
    if total_bars <= 8 or not isinstance(raw_arr, list) or len(raw_arr) < 4:
        return default_arrangement_plan(total_bars, available_roles, plan)

    valid_vars = {"filtered", "sparse", "full", "groove_b", "beat_switch", "climax", "fade"}
    specs: list[ArrangementSectionSpec] = []
    has_switch = False
    for item in raw_arr[:10]:
        if isinstance(item, list | tuple) and len(item) >= 3:
            name = str(item[0]).strip()[:32] or f"Section {len(specs) + 1}"
            bars = int(item[1]) if isinstance(item[1], int | float) else 4
            bars = max(4, min(16, (bars // 4) * 4 or 4))
            raw_roles = item[2] if isinstance(item[2], list) else available_roles
            roles = [
                str(r).strip().lower()
                for r in raw_roles
                if str(r).strip().lower() in available_roles
            ]
            if not roles:
                roles = list(available_roles)
            var = str(item[3]).strip().lower() if len(item) >= 4 else "full"
            if var not in valid_vars:
                var = "beat_switch" if "switch" in name.lower() else "full"
        elif isinstance(item, dict):
            name = str(item.get("name") or f"Section {len(specs) + 1}").strip()[:32]
            bars_raw = item.get("bars", 4)
            bars = int(bars_raw) if isinstance(bars_raw, int | float) else 4
            bars = max(4, min(16, (bars // 4) * 4 or 4))
            raw_roles = item.get("roles") or item.get("active_roles") or available_roles
            roles = [
                str(r).strip().lower()
                for r in (raw_roles if isinstance(raw_roles, list) else available_roles)
                if str(r).strip().lower() in available_roles
            ]
            if not roles:
                roles = list(available_roles)
            var = str(item.get("variation") or item.get("v") or "full").strip().lower()
            if var not in valid_vars:
                var = "full"
        else:
            continue

        lower_n = name.lower()
        if "switch" in lower_n or var == "beat_switch":
            kind = "beat_switch"
            var = "beat_switch"
            has_switch = True
        elif "intro" in lower_n:
            kind = "intro"
        elif "outro" in lower_n:
            kind = "outro"
        elif "verse" in lower_n:
            kind = "verse"
        elif "bridge" in lower_n:
            kind = "bridge"
        else:
            kind = "chorus"

        specs.append(
            ArrangementSectionSpec(
                name=name,
                section_kind=kind,
                bars=bars,
                active_roles=roles,
                variation=var,
            )
        )

    total_planned = sum(s.bars for s in specs)
    if len(specs) < 4 or total_planned < 24 or not has_switch:
        return default_arrangement_plan(total_bars, available_roles, plan)

    return specs


def _is_fx_part(part: dict[str, Any]) -> bool:
    pid = str(part.get("instrument_json", {}).get("presetId") or "")
    cat = str(part.get("instrument_json", {}).get("presetCategory") or "")
    name = str(part.get("name") or "").lower()
    return (
        cat == "fx_textures"
        or pid.startswith("fx-")
        or any(
            w in name for w in ("riser", "downlifter", "sweep", "vinyl", "crackle", "impact", "fx")
        )
    )


def _is_drum_subrole(part: dict[str, Any], keyword: str) -> bool:
    tok = f"{part.get('name', '')} {part.get('instrument_json', {}).get('presetId', '')}".lower()
    return keyword in tok


def _transform_steps_for_variation(
    base_steps: list[dict[str, Any]],
    *,
    part: dict[str, Any],
    variation: str,
    add_turnaround_fill: bool,
) -> list[dict[str, Any]]:
    steps = copy.deepcopy(base_steps)
    n = len(steps)
    if n == 0:
        return steps

    is_kick = _is_drum_subrole(part, "kick")
    is_snare = (
        _is_drum_subrole(part, "snare")
        or _is_drum_subrole(part, "clap")
        or _is_drum_subrole(part, "rim")
    )
    is_hat = _is_drum_subrole(part, "hat")
    is_fx = _is_fx_part(part)

    if is_fx:
        # Place riser/sweep FX cleanly on the final bar leading into the next section,
        # or vinyl crackle lightly on bar 1 downbeat.
        pid = str(part.get("instrument_json", {}).get("presetId") or "")
        for s in steps:
            s["active"] = False
        if "vinyl" in pid:
            for bar_step in range(0, n, 16):
                steps[bar_step]["active"] = True
                steps[bar_step]["velocity"] = 0.55 if variation in ("filtered", "fade") else 0.42
        elif add_turnaround_fill or variation in ("filtered", "beat_switch", "climax"):
            trigger_step = max(0, n - 8)
            steps[trigger_step]["active"] = True
            steps[trigger_step]["velocity"] = 0.78
        return steps

    if variation == "filtered":
        # Intro: strip drums almost completely (or soft rim/hat pickup on last 2 beats)
        for i, s in enumerate(steps):
            if is_snare and i >= n - 4 and i in (n - 4, n - 2):
                s["active"] = True
                s["velocity"] = round(0.42 + (i - (n - 4)) * 0.08, 2)
            else:
                s["active"] = False
        return steps

    if variation == "fade":
        # Outro: strip heavy drums out for calm resolution
        for s in steps:
            s["active"] = False
        return steps

    if variation == "sparse":
        # Verse 1: give vocalist space — thin out busy hats & soft offbeat kicks
        for i, s in enumerate(steps):
            if not s["active"]:
                continue
            if is_hat and (i % 4 == 1 or i % 4 == 3):
                s["active"] = False
            else:
                s["velocity"] = round(max(0.25, float(s["velocity"]) * 0.92), 2)

    elif variation == "groove_b":
        # Verse 2: add tasteful ghost snare / syncopated kick bounce in bar 2 & 4
        if is_snare and n >= 32:
            for ghost_idx in (25, 31, n - 3):
                if 0 <= ghost_idx < n and not steps[ghost_idx]["active"]:
                    steps[ghost_idx]["active"] = True
                    steps[ghost_idx]["velocity"] = 0.44
        if is_kick and n >= 32:
            for extra in (14, 46):
                if extra < n:
                    steps[extra]["active"] = True
                    steps[extra]["velocity"] = 0.76

    elif variation == "beat_switch":
        # True Beat Switch: invert / transform the rhythmic pocket cleanly!
        new_steps = [{"active": False, "velocity": 0.75, "pitch_offset": 0} for _ in range(n)]
        if is_kick:
            # Switch to dramatic syncopated / half-time breakdown kick pocket
            for bar_start in range(0, n, 16):
                pattern = (
                    [(0, 0.96), (3, 0.78), (10, 0.90)]
                    if (bar_start // 16) % 2 == 0
                    else [(0, 0.95), (6, 0.84), (11, 0.86), (14, 0.74)]
                )
                for rel, vel in pattern:
                    if bar_start + rel < n:
                        new_steps[bar_start + rel] = {
                            "active": True,
                            "velocity": vel,
                            "pitch_offset": 0,
                        }
        elif is_snare:
            # Half-time heavy snare on beat 3 (step 8) + dramatic bar-end turnaround
            for bar_start in range(0, n, 16):
                if bar_start + 8 < n:
                    new_steps[bar_start + 8] = {"active": True, "velocity": 0.92, "pitch_offset": 0}
                if bar_start + 15 < n and (bar_start // 16) % 2 == 1:
                    new_steps[bar_start + 15] = {
                        "active": True,
                        "velocity": 0.50,
                        "pitch_offset": 0,
                    }
        elif is_hat:
            # Skipping triplet-like / drill-influenced bounce with pitch-dip rolls
            for bar_start in range(0, n, 16):
                for rel, vel, poff in [
                    (0, 0.70, 0),
                    (3, 0.56, 0),
                    (6, 0.68, 0),
                    (8, 0.64, 0),
                    (11, 0.58, 0),
                    (13, 0.62, -2),
                    (14, 0.66, -3),
                    (15, 0.56, -5),
                ]:
                    if bar_start + rel < n:
                        new_steps[bar_start + rel] = {
                            "active": True,
                            "velocity": vel,
                            "pitch_offset": poff,
                        }
        else:
            # Accent perc on offbeats
            for bar_start in range(0, n, 16):
                for rel in (4, 12):
                    if bar_start + rel < n:
                        new_steps[bar_start + rel] = {
                            "active": True,
                            "velocity": 0.68,
                            "pitch_offset": 0,
                        }
        steps = new_steps

    elif variation == "climax":
        # Final Hook: boost accents slightly + fuller energy
        for s in steps:
            if s["active"]:
                s["velocity"] = round(min(1.0, float(s["velocity"]) * 1.05), 2)
        if is_hat and n >= 16:
            # Add expressive bar-end roll on final bar
            for rel, vel, poff in (
                (n - 4, 0.68, 0),
                (n - 3, 0.62, -1),
                (n - 2, 0.66, -2),
                (n - 1, 0.58, -4),
            ):
                if 0 <= rel < n:
                    steps[rel] = {"active": True, "velocity": vel, "pitch_offset": poff}

    # Transition turnaround fill on final 2 beats before the next section
    if add_turnaround_fill and is_snare and n >= 16:
        for rel, vel in ((n - 4, 0.56), (n - 3, 0.64), (n - 2, 0.76), (n - 1, 0.88)):
            if 0 <= rel < n:
                steps[rel] = {"active": True, "velocity": vel, "pitch_offset": 0}

    return steps


def _transform_notes_for_variation(
    base_notes: list[dict[str, Any]],
    *,
    role: str,
    variation: str,
    max_beats: float,
    scale_pcs: list[int],
    heavy_808: bool,
) -> list[dict[str, Any]]:
    notes = copy.deepcopy(base_notes)
    if not notes:
        return notes

    scale_set = set(scale_pcs) if scale_pcs else {0, 2, 3, 5, 7, 8, 10}

    def _snap(pitch: int, lo: int, hi: int) -> int:
        p = max(lo, min(hi, pitch))
        if (p % 12) in scale_set:
            return p
        for d in (1, -1, 2, -2):
            cand = p + d
            if lo <= cand <= hi and (cand % 12) in scale_set:
                return cand
        return p

    if variation == "filtered":
        # Intro: softer warm keys/pad with longer sustain
        for nt in notes:
            nt["velocity"] = round(max(0.32, float(nt["velocity"]) * 0.78), 2)
            nt["duration"] = round(
                min(max_beats - float(nt["start"]), float(nt["duration"]) * 1.1), 3
            )
        return notes

    if variation == "fade":
        # Outro: taper velocities down smoothly across the section
        for nt in notes:
            progress = min(1.0, float(nt["start"]) / max(1.0, max_beats))
            scale_v = 0.82 - 0.35 * progress
            nt["velocity"] = round(max(0.28, float(nt["velocity"]) * scale_v), 2)
        if role == "lead":
            # Keep only first half of phrase as a gentle closing echo
            notes = [nt for nt in notes if float(nt["start"]) < max_beats * 0.6]
        return notes

    if variation == "sparse":
        if role == "bass":
            # Hold root notes cleanly with breathing space
            notes = [
                nt for i, nt in enumerate(notes) if i % 2 == 0 or float(nt["start"]) % 4.0 < 0.25
            ]
            for nt in notes:
                nt["velocity"] = round(min(0.98, float(nt["velocity"]) * 0.94), 2)
        elif role == "chords":
            for nt in notes:
                nt["velocity"] = round(max(0.35, float(nt["velocity"]) * 0.88), 2)
        return notes

    if variation == "groove_b":
        if role == "bass":
            # Add occasional fifth/octave bounce at end of bar 2/4
            extras: list[dict[str, Any]] = []
            for nt in notes:
                if float(nt["start"]) % 8.0 == 4.0 and float(nt["start"]) + 3.0 < max_beats:
                    extras.append(
                        {
                            "pitch": _snap(int(nt["pitch"]) + 7, 30, 56),
                            "start": round(float(nt["start"]) + 3.0, 3),
                            "duration": 0.75,
                            "velocity": round(min(0.96, float(nt["velocity"]) * 0.88), 2),
                        }
                    )
            notes.extend(extras)
            notes.sort(key=lambda x: (float(x["start"]), int(x["pitch"])))
        elif role == "chords":
            # Slight rhythmic anticipation on bar 2/4
            for nt in notes:
                st = float(nt["start"])
                if st >= 4.0 and abs(st % 4.0) < 0.08:
                    nt["start"] = round(max(0.0, st - 0.25), 3)
        return notes

    if variation == "beat_switch":
        if role == "bass":
            # Beat switch: transform 808 rhythm into syncopated bounce with octave slides in key!
            switched: list[dict[str, Any]] = []
            bars_count = max(1, int(round(max_beats / 4.0)))
            # Collect per-bar root pitches from base bass notes
            bar_roots: list[int] = []
            for b in range(bars_count):
                b_notes = [nt for nt in notes if b * 4.0 <= float(nt["start"]) < (b + 1) * 4.0]
                bar_roots.append(int(b_notes[0]["pitch"]) if b_notes else int(notes[0]["pitch"]))
            for b in range(bars_count):
                r = bar_roots[b]
                b0 = b * 4.0
                fifth = _snap(r + 7, 30, 56)
                oct_up = _snap(r + 12, 36, 58)
                vel_base = 0.95 if heavy_808 else 0.88
                hits = [
                    (0.0, r, 1.5, vel_base),
                    (1.75, r, 0.75, round(vel_base * 0.88, 2)),
                    (2.5, fifth if b % 2 == 0 else oct_up, 1.0, round(vel_base * 0.92, 2)),
                ]
                if b % 2 == 1:
                    hits.append((3.5, _snap(r + 5, 30, 56), 0.45, round(vel_base * 0.84, 2)))
                for rel, p, dur, vel in hits:
                    if b0 + rel < max_beats - 0.05:
                        switched.append(
                            {
                                "pitch": p,
                                "start": round(b0 + rel, 3),
                                "duration": round(min(dur, max_beats - (b0 + rel)), 3),
                                "velocity": vel,
                            }
                        )
            return switched
        if role == "chords":
            # Re-voice chords slightly darker (drop top note an octave or half-note pulse)
            for nt in notes:
                p = int(nt["pitch"])
                if p >= 64:
                    nt["pitch"] = _snap(p - 12, 45, 67)
                nt["duration"] = round(min(2.0, float(nt["duration"])), 3)
            return notes
        if role == "lead":
            # Dramatic beat-switch melodic turnaround (lower octave call + rising tail)
            for nt in notes:
                p = int(nt["pitch"])
                if float(nt["start"]) < max_beats * 0.5 and p >= 67:
                    nt["pitch"] = _snap(p - 12, 55, 84)
            return notes

    if variation == "climax":
        if role == "lead":
            # Final Hook climax: lift second half of solo phrase up an octave for emotional peak!
            for nt in notes:
                if float(nt["start"]) >= max_beats * 0.5:
                    nt["pitch"] = _snap(int(nt["pitch"]) + 12, 55, 88)
                nt["velocity"] = round(min(1.0, float(nt["velocity"]) * 1.08), 2)
        elif role == "bass":
            for nt in notes:
                nt["velocity"] = round(min(1.0, float(nt["velocity"]) * 1.04), 2)
        return notes

    return notes


def expand_song_arrangement(
    *,
    base_parts: list[dict[str, Any]],
    step_count: int,
    length_beats: float,
    swing: float,
    section_specs: list[ArrangementSectionSpec],
    scale_pcs: list[int],
    plan: PromptMusicPlan,
) -> tuple[list[dict[str, Any]], int]:
    """Expand compact 4-bar core motifs + section plan into full 32-64 bar song sections.

    Each returned section maps directly to a distinct DAW Pattern placed sequentially
    on the Playlist, sharing the same channels/mixer inserts with genuine contrast.
    """
    sections_out: list[dict[str, Any]] = []
    bar_cursor = 0
    pattern_bars = max(1, int(round(length_beats / 4.0)))
    beats_per_bar = length_beats / float(pattern_bars)

    for idx, spec in enumerate(section_specs):
        is_last = idx == len(section_specs) - 1
        next_spec = section_specs[idx + 1] if not is_last else None
        add_turnaround = (
            next_spec is not None
            and next_spec.section_kind in ("chorus", "beat_switch", "verse")
            and spec.section_kind != "outro"
        )

        # Each section pattern holds up to 4 bars (64 steps) and tiles across spec.bars
        sec_pattern_bars = min(pattern_bars, spec.bars)
        sec_length_beats = round(sec_pattern_bars * beats_per_bar, 3)
        sec_step_count = 64 if sec_pattern_bars >= 4 else (32 if sec_pattern_bars >= 2 else 16)
        sec_swing = swing
        if spec.variation == "beat_switch":
            sec_swing = round(max(0.04, min(0.32, swing + (0.06 if swing < 0.16 else -0.06))), 3)

        active_set = set(spec.active_roles)
        section_parts_data: list[dict[str, Any]] = []
        effective_active_roles: set[str] = set()

        for part_idx, part in enumerate(base_parts):
            role = str(part["role"])
            is_fx = _is_fx_part(part)
            is_active = (role in active_set) or (
                is_fx and spec.variation in ("filtered", "full", "beat_switch", "climax", "fade")
            )

            if not is_active:
                continue

            base_steps = list(part.get("steps") or [])[:sec_step_count]
            base_notes = [
                nt for nt in (part.get("notes") or []) if float(nt["start"]) < sec_length_beats
            ]
            has_active_base_steps = any(s.get("active") for s in base_steps)

            if base_notes:
                t_notes = _transform_notes_for_variation(
                    base_notes,
                    role=role,
                    variation=spec.variation,
                    max_beats=sec_length_beats,
                    scale_pcs=scale_pcs,
                    heavy_808=plan.heavy_808,
                )
                if not t_notes:
                    continue
                section_parts_data.append(
                    {
                        "part_index": part_idx,
                        "part_name": part["name"],
                        "role": role,
                        "steps": [],
                        "notes": t_notes,
                    }
                )
                effective_active_roles.add(role)
            elif has_active_base_steps:
                t_steps = _transform_steps_for_variation(
                    base_steps,
                    part=part,
                    variation=spec.variation,
                    add_turnaround_fill=add_turnaround,
                )
                has_any_step = any(s.get("active") for s in t_steps)
                if not has_any_step:
                    continue
                section_parts_data.append(
                    {
                        "part_index": part_idx,
                        "part_name": part["name"],
                        "role": role,
                        "steps": t_steps,
                        "notes": [],
                    }
                )
                effective_active_roles.add("fx" if is_fx else role)

        sections_out.append(
            {
                "name": spec.name,
                "section_kind": spec.section_kind,
                "bar_start": bar_cursor,
                "bars": spec.bars,
                "pattern_bars": sec_pattern_bars,
                "step_count": sec_step_count,
                "length_beats": sec_length_beats,
                "swing": sec_swing,
                "variation": spec.variation,
                "active_roles": sorted(effective_active_roles),
                "parts_data": section_parts_data,
            }
        )
        bar_cursor += spec.bars

    return sections_out, bar_cursor
