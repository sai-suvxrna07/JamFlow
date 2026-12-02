import logging
import signal
import threading

from musico_worker.config import WorkerSettings, get_worker_settings

logger = logging.getLogger("musico_worker")


def poll_once() -> bool:
    """Claim and process a single queued job.

    Phase 4 will wire this to Postgres using
    `SELECT ... FROM jobs WHERE status = 'queued' FOR UPDATE SKIP LOCKED`.
    Returns True if a job was processed, False when idle.
    """
    return False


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
        "Musico worker started (poll_interval=%.1fs).",
        cfg.worker_poll_interval_seconds,
    )
    while not stop_event.is_set():
        did_work = poll_once()
        if not did_work:
            stop_event.wait(cfg.worker_poll_interval_seconds)

    logger.info("Musico worker stopped.")


if __name__ == "__main__":
    run_worker()
