from __future__ import annotations

import io
import math
import struct
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from musico_worker.config import WorkerSettings

STEM_NAMES = ("vocals", "drums", "bass", "other")
STEM_FREQUENCIES_HZ = {
    "vocals": 440.0,
    "drums": 140.0,
    "bass": 98.0,
    "other": 330.0,
}

# Conservative per-run estimates used for budget tracking & job cost_estimate logging.
ESTIMATED_DEMUCS_RUN_COST_USD = 0.015
ESTIMATED_MUSICGEN_RUN_COST_USD = 0.025


@dataclass(frozen=True)
class StemOutputFile:
    name: str
    data: bytes
    mime_type: str
    duration_s: float


@dataclass(frozen=True)
class StemSeparationResult:
    stems: list[StemOutputFile]
    provider: str
    cost_estimate: float


@dataclass(frozen=True)
class TextToAudioResult:
    data: bytes
    mime_type: str
    duration_s: float
    provider: str
    cost_estimate: float


@dataclass(frozen=True)
class AudioToMidiResult:
    notes: list[dict[str, float | int]]
    estimated_key: str
    bpm: int
    provider: str
    cost_estimate: float


class AudioToMidiProvider(Protocol):
    name: str

    def transcribe(
        self,
        *,
        source_audio: bytes,
        duration_s: float,
        bpm: int,
    ) -> AudioToMidiResult: ...


class StemSeparationProvider(Protocol):
    name: str

    def separate(
        self,
        *,
        source_audio: bytes,
        duration_s: float,
        model: str,
    ) -> StemSeparationResult: ...


def synthesize_sine_wav(
    duration_s: float,
    *,
    frequency_hz: float = 220.0,
    sample_rate: int = 8000,
    amplitude: float = 0.15,
) -> bytes:
    """Create a compact, valid PCM 16-bit mono WAV file for deterministic mock stems."""
    clamped_duration = max(0.5, min(duration_s, 300.0))
    total_frames = int(round(clamped_duration * sample_rate))
    # Build one 1-second cycle buffer and repeat to keep 30s generation instant (<5ms).
    one_sec_frames = min(total_frames, sample_rate)
    cycle = bytearray(one_sec_frames * 2)
    scale = int(32767 * amplitude)
    omega = 2.0 * math.pi * frequency_hz / sample_rate
    for i in range(one_sec_frames):
        sample = int(scale * math.sin(omega * i))
        struct.pack_into("<h", cycle, i * 2, sample)

    repeats, remainder = divmod(total_frames, one_sec_frames)
    pcm = bytes(cycle) * repeats + bytes(cycle[: remainder * 2])

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


class MockDemucsProvider:
    """Deterministic 4-stem separator used for tests and local dev without GPU spend."""

    name = "mock-demucs"

    def separate(
        self,
        *,
        source_audio: bytes,
        duration_s: float,
        model: str,
    ) -> StemSeparationResult:
        del model
        if not source_audio:
            raise ValueError("Source audio payload is empty.")
        effective_duration = duration_s if duration_s > 0 else 4.0
        stems = [
            StemOutputFile(
                name=stem_name,
                data=synthesize_sine_wav(
                    effective_duration,
                    frequency_hz=STEM_FREQUENCIES_HZ[stem_name],
                ),
                mime_type="audio/wav",
                duration_s=effective_duration,
            )
            for stem_name in STEM_NAMES
        ]
        return StemSeparationResult(stems=stems, provider=self.name, cost_estimate=0.0)


class ReplicateDemucsProvider:
    """Replicate hosted htdemucs provider (strictly gated by ENABLE_PAID_GPU + token + budget)."""

    name = "replicate-htdemucs"

    def __init__(self, settings: WorkerSettings) -> None:
        self.settings = settings

    def separate(
        self,
        *,
        source_audio: bytes,
        duration_s: float,
        model: str,
    ) -> StemSeparationResult:
        del source_audio
        if not self.settings.enable_paid_gpu or not self.settings.replicate_api_token:
            raise RuntimeError(
                "Paid GPU calls are disabled. Set ENABLE_PAID_GPU=true, REPLICATE_API_TOKEN, "
                "and MONTHLY_GPU_BUDGET_USD > 0 to run live Replicate Demucs."
            )
        raise RuntimeError(
            "ReplicateDemucsProvider requires a publicly signed Supabase audio URL. "
            f"Configure SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY for live {model} runs "
            f"(duration={duration_s}s)."
        )


def select_stem_provider(
    settings: WorkerSettings,
    *,
    month_spend_usd: float = 0.0,
) -> StemSeparationProvider:
    mode = settings.stem_provider.strip().lower()
    if mode == "replicate":
        if not settings.enable_paid_gpu or not settings.replicate_api_token:
            raise RuntimeError(
                "STEM_PROVIDER=replicate requires ENABLE_PAID_GPU=true and REPLICATE_API_TOKEN."
            )
        if settings.monthly_gpu_budget_usd <= 0 or (
            month_spend_usd + ESTIMATED_DEMUCS_RUN_COST_USD > settings.monthly_gpu_budget_usd
        ):
            raise RuntimeError(
                f"Monthly GPU budget cap reached (${month_spend_usd:.2f} / "
                f"${settings.monthly_gpu_budget_usd:.2f})."
            )
        return ReplicateDemucsProvider(settings)
    return MockDemucsProvider()


class MockBasicPitchProvider:
    """Deterministic zero-cost audio-to-MIDI extractor for tests & local dev."""

    name = "mock-basic-pitch"

    def transcribe(
        self,
        *,
        source_audio: bytes,
        duration_s: float,
        bpm: int,
    ) -> AudioToMidiResult:
        if not source_audio:
            raise ValueError("Source audio payload is empty.")
        beats = max(4, min(16, int(round((duration_s if duration_s > 0 else 4.0) * (bpm / 60.0)))))
        # Deterministic C major triad arpeggio derived from payload checksum
        base_pitches = (60, 64, 67, 72, 69, 65, 67, 71)
        offset = source_audio[0] % 3
        notes = [
            {
                "pitch": base_pitches[(i + offset) % len(base_pitches)],
                "start": float(i),
                "duration": 0.75,
                "velocity": 0.82,
            }
            for i in range(beats)
        ]
        return AudioToMidiResult(
            notes=notes,
            estimated_key="C major",
            bpm=bpm,
            provider=self.name,
            cost_estimate=0.0,
        )


class BasicPitchCpuProvider:
    """Optional Spotify Basic Pitch (Apache-2.0) CPU provider gated by AUDIO_TO_MIDI_PROVIDER."""

    name = "basic-pitch-cpu"

    def transcribe(
        self,
        *,
        source_audio: bytes,
        duration_s: float,
        bpm: int,
    ) -> AudioToMidiResult:
        del duration_s
        if not source_audio:
            raise ValueError("Source audio payload is empty.")
        try:
            import tempfile

            from basic_pitch.inference import predict
        except ImportError as exc:
            raise RuntimeError(
                "AUDIO_TO_MIDI_PROVIDER=basic_pitch requires the optional 'basic-pitch' "
                "package (Apache-2.0) installed in the worker environment."
            ) from exc

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
            tmp.write(source_audio)
            tmp.flush()
            _, _, note_events = predict(tmp.name)

        sec_per_beat = 60.0 / max(20, bpm)
        notes: list[dict[str, float | int]] = []
        for start_s, end_s, pitch, amp, *_ in note_events[:256]:
            dur_beats = max(0.125, (float(end_s) - float(start_s)) / sec_per_beat)
            notes.append(
                {
                    "pitch": max(24, min(108, int(round(pitch)))),
                    "start": round(max(0.0, float(start_s) / sec_per_beat), 4),
                    "duration": round(min(16.0, dur_beats), 4),
                    "velocity": round(max(0.1, min(1.0, float(amp))), 3),
                }
            )
        return AudioToMidiResult(
            notes=notes,
            estimated_key="C major",
            bpm=bpm,
            provider=self.name,
            cost_estimate=0.0,
        )


def select_audio_to_midi_provider(settings: WorkerSettings) -> AudioToMidiProvider:
    if settings.audio_to_midi_provider.strip().lower() == "basic_pitch":
        return BasicPitchCpuProvider()
    return MockBasicPitchProvider()


class WorkerStorage:
    """Reads uploaded assets and writes separated stem assets to Supabase Storage or local disk."""

    def __init__(self, settings: WorkerSettings) -> None:
        self.settings = settings

    @property
    def uses_supabase(self) -> bool:
        return bool(self.settings.supabase_url and self.settings.supabase_service_role_key)

    def read_bytes(self, storage_path: str) -> bytes:
        if self.uses_supabase:
            url = (
                f"{self.settings.supabase_url.rstrip('/')}/storage/v1/object/authenticated/"
                f"{self.settings.supabase_storage_bucket}/{storage_path}"
            )
            for attempt in range(3):
                try:
                    service_key = str(self.settings.supabase_service_role_key)
                    with httpx.Client(timeout=self.settings.external_request_timeout_s) as client:
                        resp = client.get(
                            url,
                            headers={
                                "Authorization": f"Bearer {service_key}",
                                "apikey": service_key,
                            },
                        )
                        resp.raise_for_status()
                        return resp.content
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(0.5 * (2**attempt))

        target = self._resolve_local_path(storage_path)
        if not target.is_file():
            raise FileNotFoundError(f"Asset file missing on disk: {storage_path}")
        return target.read_bytes()

    def write_bytes(self, storage_path: str, data: bytes, content_type: str) -> None:
        if self.uses_supabase:
            url = (
                f"{self.settings.supabase_url.rstrip('/')}/storage/v1/object/"
                f"{self.settings.supabase_storage_bucket}/{storage_path}"
            )
            for attempt in range(3):
                try:
                    service_key = str(self.settings.supabase_service_role_key)
                    with httpx.Client(timeout=self.settings.external_request_timeout_s) as client:
                        resp = client.post(
                            url,
                            headers={
                                "Authorization": f"Bearer {service_key}",
                                "apikey": service_key,
                                "Content-Type": content_type,
                                "x-upsert": "true",
                            },
                            content=data,
                        )
                        resp.raise_for_status()
                        return
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(0.5 * (2**attempt))

        target = self._resolve_local_path(storage_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def _resolve_local_path(self, storage_path: str) -> Path:
        root = Path(self.settings.local_storage_dir).resolve()
        candidate = (root / storage_path).resolve()
        if not str(candidate).startswith(str(root)):
            raise ValueError("Invalid storage path traversal attempt.")
        return candidate
