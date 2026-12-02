"""Generate clean, deterministic CC0-1.0 starter one-shot WAV samples for Musico.

All sounds are synthesized mathematically from scratch (no third-party copyrighted audio)
and dedicated to the public domain under CC0 1.0 Universal (see web/public/samples/LICENSE.txt).
"""

from __future__ import annotations

import json
import math
import random
import struct
import wave
from pathlib import Path

SAMPLE_RATE = 44100
SAMPLES_DIR = Path(__file__).resolve().parents[1] / "web" / "public" / "samples"


def _write_wav(path: Path, samples: list[float]) -> int:
    peak = max((abs(s) for s in samples), default=1.0)
    scale = 0.92 / peak if peak > 1e-6 else 1.0
    pcm = bytearray()
    for sample in samples:
        clamped = max(-1.0, min(1.0, sample * scale))
        pcm.extend(struct.pack("<h", int(clamped * 32767)))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(pcm))
    return int(round(len(samples) / SAMPLE_RATE * 1000))


def _synth_kick_punch() -> list[float]:
    n = int(SAMPLE_RATE * 0.32)
    phase = 0.0
    out: list[float] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        freq = 52.0 + 135.0 * math.exp(-t * 36.0)
        phase += 2.0 * math.pi * freq / SAMPLE_RATE
        env = math.exp(-t * 11.5)
        click = math.sin(2.0 * math.pi * 1650.0 * t) * math.exp(-t * 190.0) * 0.35
        body = math.tanh(math.sin(phase) * 1.4) * env
        out.append(body + click)
    return out


def _synth_kick_808() -> list[float]:
    n = int(SAMPLE_RATE * 0.65)
    phase = 0.0
    out: list[float] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        freq = 44.0 + 95.0 * math.exp(-t * 28.0)
        phase += 2.0 * math.pi * freq / SAMPLE_RATE
        env = math.exp(-t * 4.2) * (1.0 - math.exp(-t * 320.0))
        out.append(math.tanh(math.sin(phase) * 1.25) * env)
    return out


def _synth_snare_crisp() -> list[float]:
    rng = random.Random(101)
    n = int(SAMPLE_RATE * 0.24)
    out: list[float] = []
    prev = 0.0
    for i in range(n):
        t = i / SAMPLE_RATE
        body_freq = 185.0 + 45.0 * math.exp(-t * 45.0)
        body = math.sin(2.0 * math.pi * body_freq * t) * math.exp(-t * 24.0) * 0.65
        white = rng.uniform(-1.0, 1.0)
        hp = white - 0.65 * prev
        prev = white
        snap = hp * math.exp(-t * 18.0) * 0.85
        out.append(body + snap)
    return out


def _synth_clap_tight() -> list[float]:
    rng = random.Random(202)
    n = int(SAMPLE_RATE * 0.22)
    out: list[float] = []
    prev1 = 0.0
    prev2 = 0.0
    bursts = (0.0, 0.011, 0.022, 0.032)
    for i in range(n):
        t = i / SAMPLE_RATE
        env = 0.0
        for b in bursts:
            if t >= b:
                dt = t - b
                decay = 32.0 if b == bursts[-1] else 110.0
                env += math.exp(-dt * decay)
        white = rng.uniform(-1.0, 1.0)
        bp = (white - prev1) * 0.65 + prev2 * 0.25
        prev2 = prev1
        prev1 = white
        out.append(bp * env)
    return out


def _synth_hat(duration_s: float, decay_rate: float, seed: int) -> list[float]:
    rng = random.Random(seed)
    n = int(SAMPLE_RATE * duration_s)
    out: list[float] = []
    ratios = (1.0, 1.342, 1.618, 2.093, 2.651, 3.112)
    prev = 0.0
    for i in range(n):
        t = i / SAMPLE_RATE
        metallic = sum(
            1.0 if math.sin(2.0 * math.pi * 2450.0 * r * t) >= 0 else -1.0 for r in ratios
        ) / len(ratios)
        noise = rng.uniform(-1.0, 1.0)
        raw = 0.45 * metallic + 0.55 * noise
        hp = raw - 0.82 * prev
        prev = raw
        out.append(hp * math.exp(-t * decay_rate))
    return out


def _synth_perc_rim() -> list[float]:
    n = int(SAMPLE_RATE * 0.14)
    out: list[float] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        tone1 = math.sin(2.0 * math.pi * 820.0 * t)
        tone2 = math.sin(2.0 * math.pi * 1680.0 * t) * 0.55
        out.append((tone1 + tone2) * math.exp(-t * 48.0))
    return out


def _synth_tom_low() -> list[float]:
    n = int(SAMPLE_RATE * 0.34)
    phase = 0.0
    out: list[float] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        freq = 92.0 + 70.0 * math.exp(-t * 24.0)
        phase += 2.0 * math.pi * freq / SAMPLE_RATE
        out.append(math.sin(phase) * math.exp(-t * 10.5))
    return out


def _synth_bass_808_c2() -> list[float]:
    # Tuned to C2 (65.406 Hz)
    n = int(SAMPLE_RATE * 0.85)
    freq = 65.406391
    out: list[float] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-t * 2.8) * (1.0 - math.exp(-t * 220.0))
        sig = math.sin(2.0 * math.pi * freq * t) + 0.22 * math.sin(4.0 * math.pi * freq * t)
        out.append(math.tanh(sig * 1.15) * env)
    return out


def _synth_pluck_c4() -> list[float]:
    # Tuned to C4 (261.626 Hz)
    n = int(SAMPLE_RATE * 0.55)
    freq = 261.625565
    out: list[float] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-t * 6.5) * (1.0 - math.exp(-t * 400.0))
        harm = (
            math.sin(2.0 * math.pi * freq * t)
            + 0.45 * math.sin(4.0 * math.pi * freq * t) * math.exp(-t * 10.0)
            + 0.2 * math.sin(6.0 * math.pi * freq * t) * math.exp(-t * 18.0)
        )
        out.append(harm * env)
    return out


def main() -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        ("kick-punch", "Kick Punch", "drums", 60, _synth_kick_punch),
        ("kick-808", "Kick 808", "drums", 60, _synth_kick_808),
        ("snare-crisp", "Snare Crisp", "drums", 60, _synth_snare_crisp),
        ("clap-tight", "Clap Tight", "drums", 60, _synth_clap_tight),
        ("hat-closed", "Closed Hat", "drums", 60, lambda: _synth_hat(0.09, 52.0, 303)),
        ("hat-open", "Open Hat", "drums", 60, lambda: _synth_hat(0.38, 10.5, 404)),
        ("perc-rim", "Rim Perc", "drums", 60, _synth_perc_rim),
        ("tom-low", "Low Tom", "drums", 60, _synth_tom_low),
        ("bass-808-c2", "Sub 808 (C2)", "bass", 36, _synth_bass_808_c2),
        ("pluck-c4", "Warm Pluck (C4)", "melodic", 60, _synth_pluck_c4),
    ]

    manifest_items = []
    for sample_id, name, category, root_note, synth_fn in specs:
        filename = f"{sample_id}.wav"
        duration_ms = _write_wav(SAMPLES_DIR / filename, synth_fn())
        manifest_items.append(
            {
                "id": sample_id,
                "name": name,
                "category": category,
                "url": f"/samples/{filename}",
                "rootNote": root_note,
                "durationMs": duration_ms,
                "license": "CC0-1.0",
            }
        )

    manifest = {
        "pack": "Musico Core Starter Kit",
        "license": "CC0-1.0",
        "licenseFile": "/samples/LICENSE.txt",
        "samples": manifest_items,
    }
    (SAMPLES_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Wrote {len(manifest_items)} CC0 samples to {SAMPLES_DIR}")


if __name__ == "__main__":
    main()
