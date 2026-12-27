from __future__ import annotations

import uuid
from typing import Any

STARTER_TRACKS: list[dict[str, Any]] = [
    {
        "id": "midnight-lofi",
        "title": "Midnight Lo-Fi",
        "bpm": 84,
        "key": "A minor",
        "time_signature": "4/4",
        "blurb": "Dusty Rhodes chords, swung hats, and a warm sub bass.",
        "swing": 0.18,
    },
    {
        "id": "neon-drive",
        "title": "Neon Drive",
        "bpm": 118,
        "key": "F# minor",
        "time_signature": "4/4",
        "blurb": "Synthwave pulse with a bright lead and four-on-the-floor kick.",
        "swing": 0.04,
    },
    {
        "id": "sunday-pocket",
        "title": "Sunday Pocket",
        "bpm": 96,
        "key": "C major",
        "time_signature": "4/4",
        "blurb": "Boom-bap drums, piano stabs, and a laid-back bass line.",
        "swing": 0.12,
    },
]


def _steps(hits: set[int], velocity: float = 0.9) -> list[dict[str, Any]]:
    return [
        {"active": i in hits, "velocity": velocity if i in hits else 0.0, "pitch_offset": 0}
        for i in range(16)
    ]


def _notes(rows: list[tuple[int, float, float, float]]) -> list[dict[str, Any]]:
    return [
        {"pitch": pitch, "start": start, "duration": duration, "velocity": velocity}
        for pitch, start, duration, velocity in rows
    ]


def starter_daw_payload(preset_id: str, project_id: uuid.UUID) -> dict[str, Any]:
    preset = next((item for item in STARTER_TRACKS if item["id"] == preset_id), None)
    if preset is None:
        raise KeyError(preset_id)

    kick = uuid.uuid4()
    snare = uuid.uuid4()
    hat = uuid.uuid4()
    bass = uuid.uuid4()
    keys = uuid.uuid4()
    lead = uuid.uuid4()
    pattern_id = uuid.uuid4()
    lane_ids = [uuid.uuid4() for _ in range(4)]

    if preset_id == "midnight-lofi":
        kick_hits, snare_hits, hat_hits = {0, 7, 10}, {4, 12}, {0, 2, 4, 6, 8, 10, 12, 14}
        bass_notes = _notes([(45, 0, 1.5, 0.86), (45, 2, 1.0, 0.8), (48, 3, 1.0, 0.82)])
        key_notes = _notes(
            [
                (57, 0, 2, 0.7),
                (60, 0, 2, 0.68),
                (64, 0, 2, 0.66),
                (55, 2, 2, 0.7),
                (59, 2, 2, 0.68),
                (62, 2, 2, 0.66),
            ]
        )
        lead_notes = _notes([(72, 0.5, 0.5, 0.74), (71, 1.5, 0.5, 0.7), (69, 2.5, 1.0, 0.76)])
        keys_kind, keys_inst = (
            "fm_synth",
            {"harmonicity": 2.0, "modulationIndex": 3.2, "rootNote": 60},
        )
        lead_inst = {"waveform": "triangle", "rootNote": 60}
    elif preset_id == "neon-drive":
        kick_hits, snare_hits, hat_hits = {0, 4, 8, 12}, {4, 12}, {2, 6, 10, 14}
        bass_notes = _notes(
            [(42, 0, 0.5, 0.9), (42, 1, 0.5, 0.84), (45, 2, 0.5, 0.88), (42, 3, 0.5, 0.84)]
        )
        key_notes = _notes([(54, 0, 4, 0.55), (57, 0, 4, 0.52), (61, 0, 4, 0.5)])
        lead_notes = _notes(
            [
                (66, 0, 0.5, 0.86),
                (69, 0.5, 0.5, 0.84),
                (73, 1, 0.5, 0.88),
                (69, 1.5, 0.5, 0.82),
                (66, 2, 1, 0.86),
                (64, 3, 1, 0.8),
            ]
        )
        keys_kind, keys_inst = "synth", {"waveform": "sawtooth", "rootNote": 60}
        lead_inst = {"waveform": "square", "rootNote": 60}
    else:
        kick_hits, snare_hits, hat_hits = {0, 6, 10}, {4, 12}, {0, 2, 3, 4, 6, 8, 10, 11, 12, 14}
        bass_notes = _notes([(36, 0, 1.5, 0.88), (36, 2, 0.5, 0.8), (43, 2.5, 1.5, 0.84)])
        key_notes = _notes(
            [
                (60, 0, 0.5, 0.78),
                (64, 0, 0.5, 0.74),
                (67, 0, 0.5, 0.72),
                (65, 2, 0.5, 0.76),
                (69, 2, 0.5, 0.72),
                (72, 2, 0.5, 0.7),
            ]
        )
        lead_notes = _notes([(76, 1, 0.5, 0.7), (74, 1.5, 0.5, 0.68), (72, 3, 1, 0.74)])
        keys_kind, keys_inst = "synth", {"waveform": "triangle", "rootNote": 60}
        lead_inst = {"waveform": "sawtooth", "rootNote": 60}

    channels = [
        {
            "id": kick,
            "name": "Kick Punch",
            "kind": "sampler",
            "color": "#f97316",
            "instrument_json": {"sampleUrl": "/samples/kick-punch.wav", "rootNote": 60},
            "volume": 0.92,
            "mixer_insert_index": 1,
            "order": 0,
        },
        {
            "id": snare,
            "name": "Snare Crisp",
            "kind": "sampler",
            "color": "#2dd4bf",
            "instrument_json": {"sampleUrl": "/samples/snare-crisp.wav", "rootNote": 60},
            "volume": 0.85,
            "mixer_insert_index": 2,
            "order": 1,
        },
        {
            "id": hat,
            "name": "Closed Hat",
            "kind": "sampler",
            "color": "#facc15",
            "instrument_json": {"sampleUrl": "/samples/hat-closed.wav", "rootNote": 60},
            "volume": 0.72,
            "mixer_insert_index": 3,
            "order": 2,
        },
        {
            "id": bass,
            "name": "Warm Sub Bass",
            "kind": "synth",
            "color": "#a78bfa",
            "instrument_json": {"waveform": "triangle", "rootNote": 36},
            "volume": 0.8,
            "mixer_insert_index": 4,
            "order": 3,
        },
        {
            "id": keys,
            "name": "Keys",
            "kind": keys_kind,
            "color": "#38bdf8",
            "instrument_json": keys_inst,
            "volume": 0.74,
            "mixer_insert_index": 5,
            "order": 4,
        },
        {
            "id": lead,
            "name": "Lead",
            "kind": "synth",
            "color": "#fb7185",
            "instrument_json": lead_inst,
            "volume": 0.7,
            "mixer_insert_index": 6,
            "order": 5,
        },
    ]
    channel_data = {
        str(kick): {"steps": _steps(kick_hits, 0.94), "notes": []},
        str(snare): {"steps": _steps(snare_hits, 0.88), "notes": []},
        str(hat): {"steps": _steps(hat_hits, 0.7), "notes": []},
        str(bass): {"steps": _steps(set(), 0.0), "notes": bass_notes},
        str(keys): {"steps": _steps(set(), 0.0), "notes": key_notes},
        str(lead): {"steps": _steps(set(), 0.0), "notes": lead_notes},
    }
    lanes = []
    names = ["Drums", "Bass", "Keys", "Lead"]
    for idx, lane_id in enumerate(lane_ids):
        lanes.append(
            {
                "id": lane_id,
                "name": names[idx],
                "color": ["#f97316", "#a78bfa", "#38bdf8", "#fb7185"][idx],
                "order": idx,
                "items": [
                    {
                        "kind": "pattern",
                        "name": preset["title"],
                        "start_beat": 0,
                        "length_beats": 4,
                        "pattern_id": pattern_id,
                    }
                ]
                if idx == 0
                else [],
            }
        )
    return {
        "title": preset["title"],
        "bpm": preset["bpm"],
        "key": preset["key"],
        "time_signature": preset["time_signature"],
        "swing": preset["swing"],
        "playback_mode": "song",
        "channels": channels,
        "patterns": [
            {
                "id": pattern_id,
                "name": "Pattern 1",
                "color": "#2dd4bf",
                "length_beats": 4,
                "step_count": 16,
                "swing": preset["swing"],
                "channel_data": channel_data,
                "order": 0,
            }
        ],
        "playlist_lanes": lanes,
        "project_id": project_id,
    }
