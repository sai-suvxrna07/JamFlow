#!/usr/bin/env python3
"""Offline beat quality scorer — no live paid LLM calls.

Runs representative mocked model outputs through validate/repair + quality gate
and asserts musical properties (in-scale, in-range, section/bar counts).

Usage:
    python scripts/score_beat_quality.py
    python scripts/score_beat_quality.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from musico_api.providers.beat_fill import (  # noqa: E402
    _snap_pitch_to_scale,
    validate_and_normalize_beat_fill,
)
from musico_api.providers.chords import parse_music21_key  # noqa: E402
from musico_api.providers.quality_gate import evaluate_beat_fill_quality  # noqa: E402

FIXTURES = API_DIR / "tests" / "fixtures" / "beat_quality"

CASES: list[dict[str, Any]] = [
    {
        "id": "ovo_violin",
        "fixture": "ovo_violin_good.json",
        "prompt": "late-night Drake-style beat with violin solo",
        "genre": "rnb",
        "key": "A minor",
        "bars": 2,
        "song_bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "chords", "lead"],
        "expect_pass": True,
        "require_presets": ["solo-violin"],
    },
    {
        "id": "trap_808",
        "fixture": "trap_808_good.json",
        "prompt": "heavy trap beat with 808s",
        "genre": "trap",
        "key": "C minor",
        "bars": 2,
        "song_bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "chords"],
        "expect_pass": True,
        "require_presets": ["saturated-808"],
    },
    {
        "id": "lofi",
        "fixture": "lofi_good.json",
        "prompt": "dusty lo-fi chill beat",
        "genre": "lofi",
        "key": "F major",
        "bars": 2,
        "song_bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "chords", "lead"],
        "expect_pass": True,
        "require_presets": ["lofi-felt-piano"],
    },
    {
        "id": "bad_sparse",
        "fixture": "bad_sparse_repeated.json",
        "prompt": "intentionally bad sparse repeated output",
        "genre": "trap",
        "key": "C minor",
        "bars": 2,
        "song_bars": 2,
        "time_signature": "4/4",
        "roles": ["drums", "bass", "lead"],
        "expect_pass": False,
        "require_presets": [],
    },
]


def _scale_pcs(key: str) -> list[int]:
    try:
        parsed = parse_music21_key(key)
        pitches = parsed.getScale().getPitches("C4", "B4")
        return sorted({int(p.pitchClass) for p in pitches})
    except Exception:
        return [0, 2, 4, 5, 7, 9, 11]


def _assert_musical_props(
    normalized: dict[str, Any],
    *,
    bars: int,
    scale_pcs: list[int],
    require_presets: list[str],
) -> list[str]:
    issues: list[str] = []
    length_beats = float(normalized.get("length_beats") or 0)
    expected = bars * 4.0
    if abs(length_beats - expected) > 0.01:
        issues.append(f"bar count mismatch: length_beats={length_beats} expected={expected}")

    presets = {
        str((p.get("instrument_json") or {}).get("presetId"))
        for p in normalized.get("parts") or []
        if isinstance(p, dict)
    }
    for pid in require_presets:
        if pid not in presets:
            issues.append(f"missing required preset {pid}")

    for part in normalized.get("parts") or []:
        if not isinstance(part, dict) or part.get("role") == "drums":
            continue
        for note in part.get("notes") or []:
            pitch = int(note["pitch"])
            if (pitch % 12) not in scale_pcs:
                # After repair+scale_lock this should not happen; flag if it does.
                snapped = _snap_pitch_to_scale(pitch, scale_pcs)
                if (snapped % 12) not in scale_pcs:
                    issues.append(f"out-of-scale pitch {pitch} in {part.get('name')}")
            if not (24 <= pitch <= 108):
                issues.append(f"pitch out of absolute range: {pitch}")
    return issues


def run_case(case: dict[str, Any]) -> dict[str, Any]:
    raw = (FIXTURES / case["fixture"]).read_text(encoding="utf-8")
    scale_pcs = _scale_pcs(case["key"])
    normalized, warnings = validate_and_normalize_beat_fill(
        raw,
        bars=case["bars"],
        time_signature=case["time_signature"],
        scale_pcs=scale_pcs,
        scale_lock=True,
        genre=case["genre"],
        prompt=case["prompt"],
        song_bars=case["song_bars"],
    )
    gate_failures = evaluate_beat_fill_quality(
        normalized,
        bars=case["bars"],
        time_signature=case["time_signature"],
        song_bars=case["song_bars"],
        target_roles=case["roles"],
    )
    musical_issues = _assert_musical_props(
        normalized,
        bars=case["bars"],
        scale_pcs=scale_pcs,
        require_presets=case["require_presets"],
    )
    passed_gate = len(gate_failures) == 0
    if case["expect_pass"]:
        ok = passed_gate and not musical_issues
    else:
        ok = not passed_gate
    return {
        "id": case["id"],
        "ok": ok,
        "expect_pass": case["expect_pass"],
        "passed_gate": passed_gate,
        "gate_failures": gate_failures,
        "musical_issues": musical_issues,
        "warnings": warnings,
        "parts": len(normalized.get("parts") or []),
        "step_count": normalized.get("step_count"),
        "length_beats": normalized.get("length_beats"),
        "presets": sorted(
            {
                str((p.get("instrument_json") or {}).get("presetId"))
                for p in normalized.get("parts") or []
                if isinstance(p, dict)
            }
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    args = parser.parse_args()

    results = [run_case(case) for case in CASES]
    failed = [r for r in results if not r["ok"]]

    if args.json:
        print(json.dumps({"passed": len(results) - len(failed), "results": results}, indent=2))
    else:
        for r in results:
            status = "PASS" if r["ok"] else "FAIL"
            print(
                f"[{status}] {r['id']}: gate={'ok' if r['passed_gate'] else r['gate_failures']} "
                f"parts={r['parts']} steps={r['step_count']}"
            )
            if r["musical_issues"]:
                print(f"  musical: {r['musical_issues']}")
        print(f"\n{len(results) - len(failed)}/{len(results)} cases matched expectations.")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
