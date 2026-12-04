from __future__ import annotations

import io
import json
import re
from typing import Any

import mido
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from musico_api.schemas import MidiNote


class RawNoteListPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    notes: list[MidiNote] = Field(min_length=1, max_length=256)


def extract_json_payload(raw_text: str) -> Any:
    """Extract JSON object/list from raw LLM output, stripping markdown code fences if present."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return json.loads(cleaned)


def _expand_compact_notes(raw_items: list[Any]) -> list[Any]:
    """Expand compact [pitch, start, duration, velocity?] tuples into MidiNote dicts."""
    expanded: list[Any] = []
    for item in raw_items:
        if isinstance(item, list | tuple) and len(item) >= 3:
            vel = float(item[3]) if len(item) >= 4 else 0.82
            expanded.append(
                {
                    "pitch": int(item[0]),
                    "start": float(item[1]),
                    "duration": float(item[2]),
                    "velocity": max(0.05, min(1.0, vel)),
                }
            )
        else:
            expanded.append(item)
    return expanded


def validate_note_list_json(raw_text: str, *, max_beats: float) -> list[MidiNote]:
    """Parse and validate strict JSON note list (compact or verbose) via Pydantic."""
    parsed = extract_json_payload(raw_text)
    if isinstance(parsed, list):
        parsed = {"notes": _expand_compact_notes(parsed)}
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object with a 'notes' or 'nt' array.")

    raw_notes = parsed.get("notes") if "notes" in parsed else parsed.get("nt")
    if isinstance(raw_notes, list):
        parsed = {"notes": _expand_compact_notes(raw_notes)}

    try:
        validated = RawNoteListPayload.model_validate(parsed)
    except ValidationError as exc:
        raise ValueError(f"Invalid note schema: {exc}") from exc

    notes: list[MidiNote] = []
    for note in validated.notes:
        if note.start >= max_beats:
            raise ValueError(
                f"Note start beat {note.start} exceeds clip length ({max_beats} beats)."
            )
        clamped_duration = min(note.duration, max(0.125, max_beats - note.start))
        notes.append(
            MidiNote(
                pitch=note.pitch,
                start=round(note.start, 4),
                duration=round(clamped_duration, 4),
                velocity=round(note.velocity, 4),
            )
        )

    notes.sort(key=lambda n: (n.start, n.pitch))
    return notes


def notes_to_midi_bytes(
    notes: list[MidiNote],
    *,
    bpm: int = 120,
    time_signature: str = "4/4",
    track_name: str = "AI Melody",
    ticks_per_beat: int = 480,
) -> bytes:
    """Convert validated MidiNote objects into a valid Standard MIDI File (SMF Type 1)."""
    midi = mido.MidiFile(type=1, ticks_per_beat=ticks_per_beat)

    meta_track = mido.MidiTrack()
    meta_track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=0))
    num_str, den_str = time_signature.split("/")
    meta_track.append(
        mido.MetaMessage(
            "time_signature",
            numerator=int(num_str),
            denominator=int(den_str),
            time=0,
        )
    )
    meta_track.append(mido.MetaMessage("end_of_track", time=0))
    midi.tracks.append(meta_track)

    note_track = mido.MidiTrack()
    note_track.append(mido.MetaMessage("track_name", name=track_name, time=0))

    events: list[tuple[int, int, mido.Message]] = []
    for note in notes:
        start_tick = max(0, int(round(note.start * ticks_per_beat)))
        end_tick = max(start_tick + 1, int(round((note.start + note.duration) * ticks_per_beat)))
        vel = max(1, min(127, int(round(note.velocity * 127))))
        # Sort note_off (priority 0) before note_on (priority 1) at the same tick.
        events.append((start_tick, 1, mido.Message("note_on", note=note.pitch, velocity=vel)))
        events.append((end_tick, 0, mido.Message("note_off", note=note.pitch, velocity=0)))

    events.sort(key=lambda item: (item[0], item[1]))

    last_tick = 0
    for tick, _, msg in events:
        delta = max(0, tick - last_tick)
        note_track.append(msg.copy(time=delta))
        last_tick = tick

    note_track.append(mido.MetaMessage("end_of_track", time=0))
    midi.tracks.append(note_track)

    buf = io.BytesIO()
    midi.save(file=buf)
    raw = buf.getvalue()

    # Roundtrip sanity check with mido parser.
    parsed = mido.MidiFile(file=io.BytesIO(raw))
    if len(parsed.tracks) < 2:
        raise ValueError("Generated MIDI file missing note track.")
    return raw
