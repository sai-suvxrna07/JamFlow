from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row

from musico_worker.config import WorkerSettings, get_worker_settings
from musico_worker.observability import configure_logging, init_sentry, public_job_error
from musico_worker.providers import (
    AudioToMidiProvider,
    StemSeparationProvider,
    WorkerStorage,
    select_audio_to_midi_provider,
    select_stem_provider,
    synthesize_sine_wav,
)

logger = logging.getLogger("musico_worker")

HEALTH_SERVICE_NAME = "musico-worker"
DEFAULT_LISTEN_HOST = "0.0.0.0"
DEFAULT_LISTEN_PORT = 10000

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

REAP_STALE_JOBS_SQL = """
UPDATE public.jobs
SET status = 'failed',
    error = 'Job timed out while running. Please retry.',
    finished_at = now()
WHERE status = 'running'
  AND started_at < now() - make_interval(mins => %s)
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


def _owned_storage_path(job_input: dict[str, Any], owner_id: Any) -> str:
    """Only read objects under the job owner's prefix, even if a job row was tampered with."""
    storage_path = str(job_input["storage_path"])
    parts = storage_path.split("/")
    if len(parts) < 2 or parts[0] != str(owner_id) or ".." in parts:
        raise PermissionError("Job input references storage outside the owner's prefix.")
    return storage_path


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
            storage_path = _owned_storage_path(job_input, owner_id)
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
            storage_path = _owned_storage_path(job_input, owner_id)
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
            (public_job_error(exc), provider_name, cost_estimate, latency_ms, job_id),
        )
        conn.commit()
        logger.warning(
            "Job %s (%s) failed after %dms: %s",
            job_id,
            job_type,
            latency_ms,
            public_job_error(exc),
            extra={"job_id": str(job_id), "job_type": job_type, "provider": provider_name},
        )


class _DbProbe:
    """Cached `SELECT 1` so health-check floods cannot hammer Postgres."""

    ttl_s = 10.0

    def __init__(self, database_url: str | None) -> None:
        self.database_url = database_url
        self._lock = threading.Lock()
        self._checked_at = 0.0
        self._status = "unknown"

    def status(self) -> str:
        if not self.database_url:
            return "not_configured"
        with self._lock:
            now = time.monotonic()
            if now - self._checked_at >= self.ttl_s:
                try:
                    dsn = _normalize_psycopg_url(self.database_url)
                    with psycopg.connect(dsn, connect_timeout=3) as conn:
                        conn.execute("SELECT 1")
                    self._status = "ok"
                except Exception as exc:
                    logger.warning("Worker DB health check failed: %s", type(exc).__name__)
                    self._status = "error"
                self._checked_at = now
            return self._status


class _HealthHandler(BaseHTTPRequestHandler):
    """GET /healthz for Render. This server does not serve files or other routes."""

    protocol_version = "HTTP/1.1"
    db_probe: _DbProbe = _DbProbe(None)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path in {"/healthz", "/healthz/"}:
            db_status = self.db_probe.status()
            self._send_json(
                200,
                {
                    "status": "ok" if db_status in {"ok", "not_configured"} else "degraded",
                    "service": HEALTH_SERVICE_NAME,
                    "db": db_status,
                },
            )
            return
        self._send_json(404, {"status": "not_found", "service": HEALTH_SERVICE_NAME})

    def log_message(self, fmt: str, *args: object) -> None:
        logger.debug("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: dict[str, str]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _port_from_env() -> int:
    raw = os.environ.get("PORT", "").strip()
    if not raw:
        return DEFAULT_LISTEN_PORT
    return int(raw)


def parse_listen_args(argv: list[str] | None = None) -> tuple[str, int | None]:
    parser = argparse.ArgumentParser(description="Musico Postgres job worker")
    parser.add_argument(
        "--host",
        default=DEFAULT_LISTEN_HOST,
        help="Address to bind the /healthz server (default 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Port to bind. Defaults to the PORT environment variable, then 10000.",
    )
    args = parser.parse_args(argv)
    return str(args.host), args.port


def start_health_server(
    host: str, port: int, database_url: str | None = None
) -> ThreadingHTTPServer:
    """Bind host:port and serve GET /healthz on a daemon thread.

    Returns only after /healthz has answered, so a later shutdown cannot race
    the accept loop.
    """
    handler = type("_BoundHealthHandler", (_HealthHandler,), {"db_probe": _DbProbe(database_url)})
    try:
        server = ThreadingHTTPServer((host, port), handler)
    except OSError:
        logger.exception("Failed to bind health server on %s:%s", host, port)
        raise
    server.daemon_threads = True

    def _serve() -> None:
        server.serve_forever(poll_interval=0.2)

    thread = threading.Thread(target=_serve, name="musico-worker-health", daemon=True)
    server.musico_health_thread = thread  # type: ignore[attr-defined]
    thread.start()
    bound_host, bound_port = server.server_address[:2]
    try:
        _wait_until_healthz(host, int(bound_port))
    except Exception:
        _stop_health_server(server)
        raise
    logger.info("Health server listening on http://%s:%s/healthz", bound_host, bound_port)
    return server


def _wait_until_healthz(host: str, port: int) -> None:
    connect_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    url = f"http://{connect_host}:{port}/healthz"
    deadline = time.monotonic() + 2
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_error = exc
            time.sleep(0.01)
    raise RuntimeError(f"GET /healthz did not return 200 on {host}:{port}") from last_error


def _stop_health_server(server: ThreadingHTTPServer) -> None:
    thread = getattr(server, "musico_health_thread", None)
    if not isinstance(thread, threading.Thread) or thread.is_alive():
        server.shutdown()
    server.server_close()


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
        reaped = conn.execute(REAP_STALE_JOBS_SQL, (cfg.stale_job_timeout_minutes,)).rowcount
        if reaped:
            logger.warning("Marked %d stale running job(s) as failed.", reaped)
        conn.commit()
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


def run_poll_loop(cfg: WorkerSettings, stop_event: threading.Event) -> None:
    """Keep claiming queued jobs with SELECT ... FOR UPDATE SKIP LOCKED."""
    while not stop_event.is_set():
        try:
            did_work = poll_once(cfg)
        except Exception:
            logger.exception("Worker poll iteration failed; retrying after interval.")
            did_work = False
        if not did_work:
            stop_event.wait(cfg.worker_poll_interval_seconds)


def run_worker(
    settings: WorkerSettings | None = None,
    *,
    host: str = DEFAULT_LISTEN_HOST,
    port: int | None = None,
    stop_event: threading.Event | None = None,
    on_listening: Callable[[str, int], None] | None = None,
) -> None:
    """Poll Postgres and serve GET /healthz on host:port in the same process.

    Render free plans have no background workers, so this process binds
    ``0.0.0.0:$PORT`` (or the given port) while the SKIP LOCKED loop runs.
    """
    cfg = settings or get_worker_settings()
    configure_logging(cfg.worker_log_level, cfg.log_format)
    init_sentry(
        cfg.sentry_dsn,
        environment=cfg.app_env,
        traces_sample_rate=cfg.sentry_traces_sample_rate,
    )

    stop = stop_event or threading.Event()
    listen_port = port if port is not None else _port_from_env()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %s; shutting down worker.", signum)
        stop.set()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

    server = start_health_server(host, listen_port, cfg.database_url)
    try:
        bound_port = int(server.server_address[1])
        logger.info(
            "Musico worker started (poll_interval=%.1fs, stem_provider=%s, paid_gpu=%s, "
            "listen=%s:%s).",
            cfg.worker_poll_interval_seconds,
            cfg.stem_provider,
            cfg.enable_paid_gpu,
            host,
            bound_port,
        )
        if on_listening is not None:
            on_listening(host, bound_port)
        run_poll_loop(cfg, stop)
    finally:
        _stop_health_server(server)
        logger.info("Musico worker stopped.")


def main(argv: list[str] | None = None) -> None:
    host, port = parse_listen_args(argv)
    run_worker(host=host, port=port)


if __name__ == "__main__":
    main()
