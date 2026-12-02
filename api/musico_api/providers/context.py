from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from music21 import chord as m21_chord
from music21 import note as m21_note
from music21 import roman as m21_roman
from music21 import stream as m21_stream

from musico_api.providers.chords import parse_music21_key

VALID_ROLES = ("drums", "bass", "chords", "lead", "arp", "pad")


@dataclass(frozen=True)
class BarChordSummary:
    bar: int
    symbol: str
    roman: str
    root_midi: int


@dataclass(frozen=True)
class AnalyzedProjectContext:
    key: str
    detected_key: str
    scale_pitch_classes: list[int]
    bpm: int
    time_signature: str
    beats_per_bar: float
    bar_start: int
    bar_end: int
    bar_chords: list[BarChordSummary]
    rhythmic_density: str  # sparse | medium | dense
    avg_onsets_per_bar: float
    existing_roles: list[str]
    total_notes_analyzed: int
    summary_text: str = field(default="")


def beats_per_bar_for_sig(time_signature: str) -> float:
    try:
        num_str, den_str = time_signature.split("/")
        num = int(num_str)
        den = int(den_str)
        if num > 0 and den > 0:
            return float(num * (4.0 / den))
    except Exception:
        pass
    return 4.0


def infer_role_from_channel(channel: dict[str, Any]) -> str:
    kind = str(channel.get("kind") or "").lower()
    name = str(channel.get("name") or "").lower()
    sample_url = str((channel.get("instrument_json") or {}).get("sampleUrl") or "").lower()

    if kind == "drum_kit" or any(
        tok in name or tok in sample_url
        for tok in ("kick", "snare", "clap", "hat", "perc", "tom", "rim", "drum", "808 kick")
    ):
        return "drums"
    if any(tok in name or tok in sample_url for tok in ("bass", "sub", "808")):
        return "bass"
    if any(tok in name for tok in ("chord", "piano", "keys", "rhodes", "ep", "organ")):
        return "chords"
    if any(tok in name for tok in ("pad", "string", "ambient", "warm")):
        return "pad"
    if any(tok in name for tok in ("arp", "pluck", "seq")):
        return "arp"
    return "lead"


def _default_bar_chord_for_key(key_name: str, bar_index: int) -> BarChordSummary:
    parsed = parse_music21_key(key_name)
    is_minor = parsed.mode.lower() == "minor"
    degrees = ("i", "VI", "III", "VII") if is_minor else ("I", "V", "vi", "IV")
    rn_str = degrees[bar_index % len(degrees)]
    rn = m21_roman.RomanNumeral(rn_str, parsed)
    root_midi = int(rn.root().midi) if rn.root() is not None else 60
    # Normalize root into bass octave C2..B2 (36..47)
    while root_midi > 47:
        root_midi -= 12
    while root_midi < 36:
        root_midi += 12
    symbol = f"{rn.root().name.replace('-', 'b')}{'m' if rn.isMinorTriad() else ''}"
    return BarChordSummary(bar=bar_index, symbol=symbol, roman=rn_str, root_midi=root_midi)


class ProjectContextAnalyzer:
    """Deterministically analyzes project DAW JSON with music21 for AI Context Fill."""

    def analyze(
        self,
        *,
        key: str,
        bpm: int,
        time_signature: str = "4/4",
        channels: list[dict[str, Any]] | None = None,
        patterns: list[dict[str, Any]] | None = None,
        playlist_lanes: list[dict[str, Any]] | None = None,
        bar_start: int = 0,
        bar_end: int = 4,
    ) -> AnalyzedProjectContext:
        bpb = beats_per_bar_for_sig(time_signature)
        safe_start = max(0, bar_start)
        safe_end = max(safe_start + 1, bar_end)

        channel_list = channels or []
        pattern_list = patterns or []
        lane_list = playlist_lanes or []

        channel_by_id = {str(ch.get("id")): ch for ch in channel_list if ch.get("id")}
        pattern_by_id = {str(pat.get("id")): pat for pat in pattern_list if pat.get("id")}

        existing_roles_set: set[str] = set()
        pitched_notes: list[tuple[float, int]] = []  # (beat, midi_pitch)
        onset_beats: list[float] = []

        def collect_from_pattern(pat: dict[str, Any], beat_offset: float, max_len: float) -> None:
            step_count = int(pat.get("step_count") or 16)
            pat_beats = float(pat.get("length_beats") or (step_count * 0.25))
            step_beats = pat_beats / max(1, step_count)
            ch_data = pat.get("channel_data") or {}
            if not isinstance(ch_data, dict):
                return
            for ch_id, entry in ch_data.items():
                if not isinstance(entry, dict):
                    continue
                ch = channel_by_id.get(str(ch_id), {})
                role = infer_role_from_channel(ch) if ch else "lead"

                steps = entry.get("steps") or []
                active_steps = 0
                for idx, step in enumerate(steps):
                    if isinstance(step, dict) and step.get("active"):
                        rel_beat = idx * step_beats
                        if rel_beat < max_len:
                            active_steps += 1
                            onset_beats.append(beat_offset + rel_beat)
                            if role != "drums":
                                root_note = int(
                                    (ch.get("instrument_json") or {}).get("rootNote") or 60
                                )
                                pitch = root_note + int(step.get("pitch_offset") or 0)
                                pitched_notes.append((beat_offset + rel_beat, pitch))

                notes = entry.get("notes") or []
                active_notes = 0
                for n in notes:
                    if not isinstance(n, dict):
                        continue
                    rel_beat = float(n.get("start") or 0.0)
                    pitch = int(n.get("pitch") or 60)
                    if 0.0 <= rel_beat < max_len:
                        active_notes += 1
                        onset_beats.append(beat_offset + rel_beat)
                        if role != "drums":
                            pitched_notes.append((beat_offset + rel_beat, pitch))

                if active_steps > 0 or active_notes > 0:
                    existing_roles_set.add(role)

        # Prefer Playlist items when present, otherwise inspect all patterns directly
        used_playlist = False
        for lane in lane_list:
            for item in lane.get("items") or []:
                if item.get("kind") == "pattern" and item.get("pattern_id"):
                    pat = pattern_by_id.get(str(item["pattern_id"]))
                    if pat is not None:
                        used_playlist = True
                        collect_from_pattern(
                            pat,
                            float(item.get("start_beat") or 0.0),
                            float(item.get("length_beats") or bpb),
                        )

        if not used_playlist:
            for pat in pattern_list:
                pat_len = float(pat.get("length_beats") or bpb)
                collect_from_pattern(pat, 0.0, pat_len)

        # Key confirmation / inference via music21
        project_key_obj = parse_music21_key(key)
        detected_key = f"{project_key_obj.tonic.name.replace('-', 'b')} {project_key_obj.mode}"
        if len(pitched_notes) >= 6:
            s = m21_stream.Stream()
            for _, midi_pitch in pitched_notes[:128]:
                s.append(m21_note.Note(midi_pitch))
            try:
                analyzed = s.analyze("key")
                if analyzed is not None and analyzed.tonic is not None:
                    detected_key = f"{analyzed.tonic.name.replace('-', 'b')} {analyzed.mode}"
            except Exception:
                pass

        # Use project key's scale pitch classes so generation stays locked to project key
        scale_pitches = project_key_obj.getScale().getPitches("C4", "B4")
        scale_pcs = sorted({int(p.pitchClass) for p in scale_pitches}) or [0, 2, 4, 5, 7, 9, 11]

        # Extract per-bar chords across [safe_start, safe_end)
        bar_chords: list[BarChordSummary] = []
        for bar_idx in range(safe_start, safe_end):
            b0 = bar_idx * bpb
            b1 = (bar_idx + 1) * bpb
            bar_pitches = [p for beat, p in pitched_notes if b0 <= beat < b1]
            # If target bar is empty (horizontal fill), borrow harmony from preceding bar
            if not bar_pitches and pitched_notes:
                prev_b0 = max(0.0, (bar_idx - 1) * bpb)
                prev_b1 = prev_b0 + bpb
                bar_pitches = [p for beat, p in pitched_notes if prev_b0 <= beat < prev_b1]

            unique_pcs = sorted({p % 12 for p in bar_pitches})
            if len(unique_pcs) >= 2:
                try:
                    c = m21_chord.Chord([pc + 60 for pc in unique_pcs[:4]])
                    rn = m21_roman.romanNumeralFromChord(c, project_key_obj)
                    root = c.root()
                    root_midi = int(root.midi) if root is not None else 48
                    while root_midi > 47:
                        root_midi -= 12
                    while root_midi < 36:
                        root_midi += 12
                    root_name = root.name.replace("-", "b") if root is not None else "C"
                    qual = "m" if c.isMinorTriad() else ("dim" if c.isDiminishedTriad() else "")
                    bar_chords.append(
                        BarChordSummary(
                            bar=bar_idx,
                            symbol=f"{root_name}{qual}",
                            roman=rn.figure,
                            root_midi=root_midi,
                        )
                    )
                    continue
                except Exception:
                    pass
            bar_chords.append(_default_bar_chord_for_key(key, bar_idx))

        total_bars = max(1, safe_end - safe_start)
        avg_onsets = round(len(onset_beats) / total_bars, 2)
        if avg_onsets < 4.0:
            density = "sparse"
        elif avg_onsets < 12.0:
            density = "medium"
        else:
            density = "dense"

        existing_roles = sorted(existing_roles_set)
        chord_str = " | ".join(f"Bar {c.bar + 1}: {c.symbol} ({c.roman})" for c in bar_chords)
        roles_str = ", ".join(existing_roles) if existing_roles else "none"
        summary_text = (
            f"Key: {key} (detected: {detected_key}), Tempo: {bpm} BPM ({time_signature}), "
            f"Target Bars: {safe_start + 1}-{safe_end}, Density: {density} ({avg_onsets}/bar), "
            f"Active Roles: {roles_str}, Chords: {chord_str}"
        )

        return AnalyzedProjectContext(
            key=key,
            detected_key=detected_key,
            scale_pitch_classes=scale_pcs,
            bpm=bpm,
            time_signature=time_signature,
            beats_per_bar=bpb,
            bar_start=safe_start,
            bar_end=safe_end,
            bar_chords=bar_chords,
            rhythmic_density=density,
            avg_onsets_per_bar=avg_onsets,
            existing_roles=existing_roles,
            total_notes_analyzed=len(pitched_notes),
            summary_text=summary_text,
        )
