from fastapi.testclient import TestClient

from musico_api.main import app


def test_healthz_returns_200() -> None:
    client = TestClient(app)
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "musico-api"}
