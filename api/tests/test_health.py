from fastapi.testclient import TestClient

from musico_api.config import Settings
from musico_api.main import create_app


def test_healthz_returns_200_without_database() -> None:
    client = TestClient(create_app(Settings(_env_file=None, database_url=None)))
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "musico-api", "db": "not_configured"}
    assert client.get("/readyz").status_code == 503


def test_healthz_reports_database_connectivity(test_database_url: str, db_engine) -> None:
    del db_engine
    client = TestClient(create_app(Settings(_env_file=None, database_url=test_database_url)))
    assert client.get("/healthz").json()["db"] == "ok"
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "db": "ok"}


def test_healthz_reports_degraded_when_database_unreachable() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql://nobody:nothing@127.0.0.1:1/none?connect_timeout=1",
    )
    client = TestClient(create_app(settings))
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["db"] == "error"
    assert client.get("/readyz").status_code == 503
