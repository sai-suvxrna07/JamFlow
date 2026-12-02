from musico_worker.config import WorkerSettings
from musico_worker.main import poll_once


def test_worker_poll_once_idle() -> None:
    assert poll_once() is False


def test_worker_default_settings() -> None:
    settings = WorkerSettings()
    assert settings.worker_poll_interval_seconds > 0
