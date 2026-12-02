from __future__ import annotations

import json
import logging
import signal
import threading
import time
import uuid
from typing import Any

import psycopg
from psycopg.rows import dict_row

from musico_worker.config import WorkerSettings, get_worker_settings
from musico_worker.providers import (
    AudioToMidiProvider,
    StemSeparationProvider,
    WorkerStorage,
    select_audio_to_midi_provider,
    select_stem_provider,
    synthesize_sine_wav,
)

logger = logging.getLogger("musico_worker")

CLAIM_JOB_SQL = """
WITH next_job AS (
    SELECT id
    FROM public.jobs
    WHERE status = 'queued'
    ORDER BY created_at ASC
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
UPDATE public.jobs AS j
SET status = 'running',
    started_at = now(),
    error = NULL
FROM next_job
WHERE j.id = next_job.id
RETURNING j.id, j.owner_id, j.project_id, j.type, j.input
"""

MONTHLY_SPEND_SQL = """
SELECT COALESCE(SUM(cost_estimate), 0.0) AS total
FROM public.jobs
WHERE created_at >= date_trunc('month', now())
"""


def _normalize_psycopg_url(url: str) -> str:
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url[len("postgresql+psycopg://") :]
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def _process_claimed_job(
    conn: psycopg.Connection[dict[str, Any]],
    job: dict[str, Any],
    settings: WorkerSettings,
    *,
    stem_provider_override: StemSeparationProvider | None = None,
    audio_to_midi_provider_override: AudioToMidiProvider | None = None,
) -> None:
    job_id = job["id"]
    owner_id = job["owner_id"]
    project_id = job["project_id"]
    job_type = str(job["type"])
    job_input: dict[str, Any] = job["input"] or {}

    storage = WorkerStorage(settings)
    start_ns = time.monotonic_ns()
    provider_name = "unknown"
    cost_estimate = 0.0

    try:
        spend_row = conn.execute(MONTHLY_SPEND_SQL).fetchone()
        month_spend = float(spend_row["total"]) if spend_row else 0.0

        if job_type == "stem_separation":
            storage_path = str(job_input["storage_path"])
            duration_s = float(job_input.get("duration_s") or 4.0)
            model = str(job_input.get("model") or "htdemucs")

            provider = stem_provider_override or select_stem_provider(
                settings,
                month_spend_usd=month_spend,
            )
            provider_name = provider.name
            source_bytes = storage.read_bytes(storage_path)
            result = provider.separate(
                source_audio=source_bytes,
                duration_s=duration_s,
                model=model,
            )
            provider_name = result.provider
            cost_estimate = result.cost_estimate

            stem_outputs: list[dict[str, Any]] = []
            for stem in result.stems:
                stem_asset_id = uuid.uuid4()
                stem_path = f"{owner_id}/stems/{job_id}/{stem.name}.wav"
                storage.write_bytes(stem_path, stem.data, stem.mime_type)
                conn.execute(
                    """
                    INSERT INTO public.assets (
                        id, owner_id, project_id, storage_path,
                        type, size_bytes, duration_s, source
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'stem')
                    """,
                    (
                        stem_asset_id,
                        owner_id,
                        project_id,
                        stem_path,
                        stem.mime_type,
                        len(stem.data),
                        stem.duration_s,
                    ),
                )
                stem_outputs.append(
                    {
                        "name": stem.name,
                        "asset_id": str(stem_asset_id),
                        "storage_path": stem_path,
                        "duration_s": stem.duration_s,
                        "download_url": f"/api/assets/{stem_asset_id}/download",
                    }
                )

            output_payload: dict[str, Any] = {"stems": stem_outputs}

        elif job_type == "text_to_audio":
            if settings.enable_paid_gpu and settings.replicate_api_token:
                raise RuntimeError(
                    "Live MusicGen GPU runs require Replicate webhook/URL storage setup."
                )
            provider_name = "mock-musicgen"
            duration_s = float(job_input.get("duration_s") or 8.0)
            wav_bytes = synthesize_sine_wav(duration_s, frequency_hz=261.63)
            gen_asset_id = uuid.uuid4()
            gen_path = f"{owner_id}/generated/{job_id}.wav"
            storage.write_bytes(gen_path, wav_bytes, "audio/wav")
            conn.execute(
                """
                INSERT INTO public.assets
                    (id, owner_id, project_id, storage_path, type, size_bytes, duration_s, source)
                VALUES (%s, %s, %s, %s, 'audio/wav', %s, %s, 'generated')
                """,
                (gen_asset_id, owner_id, project_id, gen_path, len(wav_bytes), duration_s),
            )
            output_payload = {
                "asset_id": str(gen_asset_id),
                "storage_path": gen_path,
                "duration_s": duration_s,
                "download_url": f"/api/assets/{gen_asset_id}/download",
                "license": "CC-BY-NC-4.0 (non-commercial only)",
            }
        elif job_type == "audio_to_midi":
            storage_path = str(job_input["storage_path"])
            duration_s = float(job_input.get("duration_s") or 4.0)
            bpm = int(job_input.get("bpm") or 120)

            a2m_provider = audio_to_midi_provider_override or select_audio_to_midi_provider(
                settings
            )
            provider_name = a2m_provider.name
            source_bytes = storage.read_bytes(storage_path)
            a2m_result = a2m_provider.transcribe(
                source_audio=source_bytes,
                duration_s=duration_s,
                bpm=bpm,
            )
            provider_name = a2m_result.provider
            cost_estimate = a2m_result.cost_estimate
            output_payload = {
                "notes": a2m_result.notes,
                "estimated_key": a2m_result.estimated_key,
                "bpm": a2m_result.bpm,
                "note_count": len(a2m_result.notes),
                "provider": a2m_result.provider,
            }
        else:
            raise ValueError(f"Unsupported job type: {job_type}")

        latency_ms = max(1, (time.monotonic_ns() - start_ns) // 1_000_000)
        conn.execute(
            """
            UPDATE public.jobs
            SET status = 'succeeded',
                output = %s::jsonb,
                error = NULL,
                provider = %s,
                cost_estimate = %s,
                latency_ms = %s,
                finished_at = now()
            WHERE id = %s
            """,
            (json.dumps(output_payload), provider_name, cost_estimate, latency_ms, job_id),
        )
        conn.commit()
        logger.info(
            "Job %s (%s) succeeded via %s in %dms (est $%.4f).",
            job_id,
            job_type,
            provider_name,
            latency_ms,
            cost_estimate,
        )
    except Exception as exc:
        conn.rollback()
        latency_ms = max(1, (time.monotonic_ns() - start_ns) // 1_000_000)
        conn.execute(
            """
            UPDATE public.jobs
            SET status = 'failed',
                error = %s,
                provider = %s,
                cost_estimate = %s,
                latency_ms = %s,
                finished_at = now()
            WHERE id = %s
            """,
            (str(exc), provider_name, cost_estimate, latency_ms, job_id),
        )
        conn.commit()
        logger.warning("Job %s (%s) failed after %dms: %s", job_id, job_type, latency_ms, exc)


def poll_once(
    settings: WorkerSettings | None = None,
    *,
    stem_provider_override: StemSeparationProvider | None = None,
    audio_to_midi_provider_override: AudioToMidiProvider | None = None,
) -> bool:
    """Claim and process a single queued job via SELECT ... FOR UPDATE SKIP LOCKED.

    Returns True if a job was claimed and processed, False when idle or DB not configured.
    """
    cfg = settings or get_worker_settings()
    if not cfg.database_url:
        return False

    dsn = _normalize_psycopg_url(cfg.database_url)
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        job = conn.execute(CLAIM_JOB_SQL).fetchone()
        if job is None:
            conn.commit()
            return False
        conn.commit()
        _process_claimed_job(
            conn,
            job,
            cfg,
            stem_provider_override=stem_provider_override,
            audio_to_midi_provider_override=audio_to_midi_provider_override,
        )
        return True


def run_worker(settings: WorkerSettings | None = None) -> None:
    cfg = settings or get_worker_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.worker_log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %s; shutting down worker.", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info(
        "Musico worker started (poll_interval=%.1fs, stem_provider=%s, paid_gpu=%s).",
        cfg.worker_poll_interval_seconds,
        cfg.stem_provider,
        cfg.enable_paid_gpu,
    )
    while not stop_event.is_set():
        try:
            did_work = poll_once(cfg)
        except Exception:
            logger.exception("Worker poll iteration failed; retrying after interval.")
            did_work = False
        if not did_work:
            stop_event.wait(cfg.worker_poll_interval_seconds)

    logger.info("Musico worker stopped.")


if __name__ == "__main__":
    run_worker()
