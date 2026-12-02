#!/usr/bin/env python3
"""Automated 20-prompt evaluation suite for Musico AI Beat Maker & Context Fill.

Measures real schema-validity rate, retry attempts, and latency across 10 Beat Maker
prompts and 10 Context Fill prompts (both vertical and horizontal) using BeatFillService.

Usage:
    python scripts/eval_ai_beat_fill.py
    python scripts/eval_ai_beat_fill.py --json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

# Ensure api/ is importable when running as a standalone script
ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from musico_api.config import get_settings  # noqa: E402
from musico_api.providers.beat_fill import (  # noqa: E402
    BeatFillRequest,
    BeatFillService,
    select_beat_fill_provider,
)
from musico_api.providers.context import ProjectContextAnalyzer  # noqa: E402

SAMPLE_CHORD_PROJECT: dict[str, Any] = {
    "channels": [
        {
            "id": "ch-keys",
            "name": "Warm Rhodes Chords",
            "kind": "fm_synth",
            "instrument_json": {"rootNote": 60},
        }
    ],
    "patterns": [
        {
            "id": "pat-1",
            "name": "Chord Loop",
            "length_beats": 8.0,
            "step_count": 32,
            "channel_data": {
                "ch-keys": {
                    "steps": [],
                    "notes": [
                        {"pitch": 57, "start": 0.0, "duration": 3.5, "velocity": 0.8},
                        {"pitch": 60, "start": 0.0, "duration": 3.5, "velocity": 0.8},
                        {"pitch": 64, "start": 0.0, "duration": 3.5, "velocity": 0.8},
                        {"pitch": 53, "start": 4.0, "duration": 3.5, "velocity": 0.8},
                        {"pitch": 57, "start": 4.0, "duration": 3.5, "velocity": 0.8},
                        {"pitch": 60, "start": 4.0, "duration": 3.5, "velocity": 0.8},
                    ],
                }
            },
        }
    ],
    "playlist_lanes": [
        {
            "id": "lane-1",
            "name": "Chords",
            "items": [
                {
                    "kind": "pattern",
                    "start_beat": 0.0,
                    "length_beats": 8.0,
                    "pattern_id": "pat-1",
                }
            ],
        }
    ],
}

EVAL_CASES: list[dict[str, Any]] = [
    # 10 Beat Maker cases
    {
        "mode": "beat",
        "genre": "trap",
        "key": "A minor",
        "bpm": 140,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "hard dark 808 trap beat with rolling hi-hats",
    },
    {
        "mode": "beat",
        "genre": "house",
        "key": "F minor",
        "bpm": 124,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "lead"],
        "prompt": "deep garage house groove with punchy four on the floor",
    },
    {
        "mode": "beat",
        "genre": "lofi",
        "key": "D major",
        "bpm": 84,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "dusty chilled lofi boom bap drums",
    },
    {
        "mode": "beat",
        "genre": "dnb",
        "key": "G minor",
        "bpm": 172,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "liquid drum and bass breakbeat",
    },
    {
        "mode": "beat",
        "genre": "afrobeats",
        "key": "C minor",
        "bpm": 106,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "lead"],
        "prompt": "syncopated summer afrobeats percussion",
    },
    {
        "mode": "beat",
        "genre": "synthwave",
        "key": "E minor",
        "bpm": 116,
        "bars": 4,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "lead"],
        "prompt": "retro 80s neon synthwave drive",
    },
    {
        "mode": "beat",
        "genre": "hiphop",
        "key": "B minor",
        "bpm": 92,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "classic 90s east coast boom bap",
    },
    {
        "mode": "beat",
        "genre": "techno",
        "key": "C# minor",
        "bpm": 132,
        "bars": 1,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "driving Berlin club techno loop",
    },
    {
        "mode": "beat",
        "genre": "pop",
        "key": "G major",
        "bpm": 118,
        "bars": 2,
        "time_signature": "3/4",
        "roles": ["drums", "bass", "lead"],
        "prompt": "upbeat indie pop waltz groove",
    },
    {
        "mode": "beat",
        "genre": "jazz",
        "key": "Bb major",
        "bpm": 108,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "swung neo-soul pocket rhythm",
    },
    # 10 Context Fill cases (vertical & horizontal)
    {
        "mode": "fill",
        "fill_mode": "vertical",
        "genre": "lofi",
        "key": "A minor",
        "bpm": 90,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "add laid-back drums and sub bass under existing chords",
    },
    {
        "mode": "fill",
        "fill_mode": "vertical",
        "genre": "synthwave",
        "key": "A minor",
        "bpm": 120,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["arp", "bass"],
        "prompt": "shimmering 16th arp and octave bassline",
    },
    {
        "mode": "fill",
        "fill_mode": "horizontal",
        "genre": "hiphop",
        "key": "A minor",
        "bpm": 96,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "chords"],
        "prompt": "2-bar bridge transition into chorus with snare fill",
    },
    {
        "mode": "fill",
        "fill_mode": "vertical",
        "genre": "house",
        "key": "C major",
        "bpm": 124,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "lead"],
        "prompt": "uplifting house drums and catchy synth hook",
    },
    {
        "mode": "fill",
        "fill_mode": "horizontal",
        "genre": "trap",
        "key": "A minor",
        "bpm": 140,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "drop turnaround bars with double-time hats",
    },
    {
        "mode": "fill",
        "fill_mode": "vertical",
        "genre": "pop",
        "key": "A minor",
        "bpm": 115,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["pad", "lead"],
        "prompt": "warm atmospheric pad and top-line melody",
    },
    {
        "mode": "fill",
        "fill_mode": "horizontal",
        "genre": "lofi",
        "key": "A minor",
        "bpm": 86,
        "bars": 4,
        "time_signature": "4/4",
        "roles": ["chords", "bass"],
        "prompt": "gentle 4-bar outro resolving back to tonic",
    },
    {
        "mode": "fill",
        "fill_mode": "vertical",
        "genre": "afrobeats",
        "key": "A minor",
        "bpm": 108,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass"],
        "prompt": "groovy percussion and warm log-drum bass",
    },
    {
        "mode": "fill",
        "fill_mode": "vertical",
        "genre": "dnb",
        "key": "A minor",
        "bpm": 170,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "arp"],
        "prompt": "fast liquid breakbeat and rolling reese bass",
    },
    {
        "mode": "fill",
        "fill_mode": "horizontal",
        "genre": "jazz",
        "key": "A minor",
        "bpm": 100,
        "bars": 2,
        "time_signature": "4/4",
        "roles": ["chords", "lead"],
        "prompt": "2-bar intro vamp setting up the chord progression",
    },
]


def run_eval() -> dict[str, Any]:
    cfg = get_settings()
    provider = select_beat_fill_provider(cfg)
    service = BeatFillService(provider)
    analyzer = ProjectContextAnalyzer()

    valid_count = 0
    latencies_ms: list[int] = []
    attempts_list: list[int] = []
    failures: list[dict[str, str]] = []

    for idx, case in enumerate(EVAL_CASES, start=1):
        ctx = analyzer.analyze(
            key=case["key"],
            bpm=case["bpm"],
            time_signature=case["time_signature"],
            channels=SAMPLE_CHORD_PROJECT["channels"] if case["mode"] == "fill" else [],
            patterns=SAMPLE_CHORD_PROJECT["patterns"] if case["mode"] == "fill" else [],
            playlist_lanes=SAMPLE_CHORD_PROJECT["playlist_lanes"] if case["mode"] == "fill" else [],
            bar_start=0,
            bar_end=case["bars"],
        )
        req = BeatFillRequest(
            mode=case["mode"],
            prompt=case["prompt"],
            genre=case["genre"],
            key=case["key"],
            bpm=case["bpm"],
            bars=case["bars"],
            time_signature=case["time_signature"],
            scale_lock=True,
            target_roles=case["roles"],
            fill_mode=case.get("fill_mode", "vertical"),
            context=ctx,
        )
        try:
            res = service.generate(req)
            valid_count += 1
            latencies_ms.append(res.latency_ms)
            attempts_list.append(res.attempts)
        except Exception as exc:
            failures.append({"case": str(idx), "prompt": case["prompt"], "error": str(exc)})

    total = len(EVAL_CASES)
    validity_rate = round((valid_count / total) * 100.0, 2)
    p50 = round(statistics.median(latencies_ms), 2) if latencies_ms else None
    p95 = (
        round(sorted(latencies_ms)[max(0, int(len(latencies_ms) * 0.95) - 1)], 2)
        if latencies_ms
        else None
    )
    return {
        "provider": provider.name,
        "total_prompts": total,
        "valid_prompts": valid_count,
        "schema_validity_rate_pct": validity_rate,
        "avg_attempts": round(statistics.mean(attempts_list), 2) if attempts_list else None,
        "latency_p50_ms": p50,
        "latency_p95_ms": p95,
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Musico AI Beat Maker & Context Fill.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args()
    summary = run_eval()
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"Musico AI Beat/Fill Eval ({summary['provider']}): "
            f"{summary['valid_prompts']}/{summary['total_prompts']} valid "
            f"({summary['schema_validity_rate_pct']}%), "
            f"avg attempts={summary['avg_attempts']}, "
            f"p50={summary['latency_p50_ms']}ms, p95={summary['latency_p95_ms']}ms"
        )
    return 0 if summary["schema_validity_rate_pct"] >= 95.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
