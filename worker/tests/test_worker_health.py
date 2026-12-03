from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from musico_worker.config import WorkerSettings
from musico_worker.main import run_worker


def test_healthz_returns_200_while_worker_polls(monkeypatch) -> None:
    """GET /healthz is 200 while this process is the worker and still polling."""
    calls = {"n": 0}

    def fake_poll(settings: WorkerSettings | None = None, **kwargs: object) -> bool:
        calls["n"] += 1
        return False

    monkeypatch.setattr("musico_worker.main.poll_once", fake_poll)

    heard: dict[str, int] = {}
    ready = threading.Event()

    def on_listening(_host: str, port: int) -> None:
        heard["port"] = port
        ready.set()

    stop = threading.Event()
    worker = threading.Thread(
        target=run_worker,
        kwargs={
            "settings": WorkerSettings(
                database_url=None,
                worker_poll_interval_seconds=0.05,
            ),
            "host": "127.0.0.1",
            "port": 0,
            "stop_event": stop,
            "on_listening": on_listening,
        },
        daemon=True,
    )
    worker.start()
    try:
        assert ready.wait(2), "worker health server did not bind"
        port = heard["port"]
        payload = _get_healthz(port)
        assert payload == {"status": "ok", "service": "musico-worker", "db": "not_configured"}
        assert worker.is_alive()

        seen = calls["n"]
        deadline = time.monotonic() + 2
        while calls["n"] <= seen and time.monotonic() < deadline:
            time.sleep(0.02)
        assert calls["n"] > seen, "SKIP LOCKED poll loop stopped while /healthz was being served"
    finally:
        stop.set()
        worker.join(timeout=2)
        assert not worker.is_alive()


def _get_healthz(port: int) -> dict[str, str]:
    url = f"http://127.0.0.1:{port}/healthz"
    deadline = time.monotonic() + 2
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                assert response.status == 200
                assert response.headers["Content-Type"] == "application/json"
                body = json.loads(response.read().decode())
                assert isinstance(body, dict)
                return body
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            last_error = exc
            time.sleep(0.02)
    raise AssertionError(f"GET /healthz failed: {last_error}")
