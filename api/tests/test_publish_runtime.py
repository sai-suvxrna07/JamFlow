from pathlib import Path

from fastapi.testclient import TestClient

from musico_api.config import Settings, apply_runtime_defaults, default_sqlite_url
from musico_api.db import reset_engine
from musico_api.main import create_app
from musico_api.starter_tracks import STARTER_TRACKS


def test_sqlite_fallback_url_creates_parent(tmp_path: Path) -> None:
    url = default_sqlite_url(str(tmp_path / "nested" / "musicly.sqlite"))
    assert url.startswith("sqlite:///")
    assert (tmp_path / "nested").is_dir()


def test_runtime_defaults_use_sqlite_when_database_url_missing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    settings = apply_runtime_defaults(
        Settings(_env_file=None, database_url=None, sqlite_path=str(tmp_path / "fallback.sqlite"))
    )
    assert settings.is_sqlite
    assert settings.database_url is not None
    assert settings.database_url.startswith("sqlite:///")
    assert settings.guest_jwt_secret


def test_guest_session_can_seed_starters_export_and_serve_frontend(tmp_path: Path) -> None:
    reset_engine()
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>Musicly</title>", encoding="utf-8")
    db_path = tmp_path / "musicly.sqlite"
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{db_path}",
        db_rls_role=None,
        guest_jwt_secret="musicly-test-guest-secret-32bytes!",
        frontend_dist_dir=str(dist),
        audit_db_enabled=False,
        cors_origins="http://localhost:5173",
        rate_limit_enabled=False,
    )
    with TestClient(create_app(settings)) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["db"] == "ok"

        home = client.get("/")
        assert home.status_code == 200
        assert "Musicly" in home.text
        assert "default-src 'self'" in home.headers["content-security-policy"]
        missing_api = client.get("/api/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.json()["detail"]

        session = client.post("/api/session/guest")
        assert session.status_code == 200
        token = session.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        starters = client.get("/api/studio/starters")
        assert starters.status_code == 200
        assert len(starters.json()) == len(STARTER_TRACKS)
        assert {item["id"] for item in starters.json()} == {item["id"] for item in STARTER_TRACKS}

        seeded = client.post("/api/studio/seed", headers=headers)
        assert seeded.status_code == 200
        projects = seeded.json()
        assert len(projects) == len(STARTER_TRACKS)

        project_id = projects[0]["id"]
        daw = client.get(f"/api/projects/{project_id}/daw", headers=headers)
        assert daw.status_code == 200
        body = daw.json()
        assert len(body["channels"]) >= 4
        assert len(body["patterns"]) >= 1
        for channel in body["channels"]:
            waveform = (channel.get("instrument_json") or {}).get("waveform")
            if waveform is not None:
                assert waveform in {"sine", "triangle"}

        chords = client.post(
            "/api/ai/chords",
            headers=headers,
            json={"key": "C major", "mood": "uplifting", "bars": 4},
        )
        assert chords.status_code == 200
        assert chords.json()["provider"].startswith("music21")

        exported = client.post(
            "/api/studio/export/musicxml",
            headers=headers,
            json={
                "title": "Midnight Lo-Fi",
                "bpm": 84,
                "key": "A minor",
                "time_signature": "4/4",
                "notes": [
                    {"pitch": 69, "start": 0, "duration": 1, "velocity": 0.8},
                    {"pitch": 72, "start": 0, "duration": 0.45, "velocity": 0.7},
                    {"pitch": 76, "start": 1.1, "duration": 0.45, "velocity": 0.75},
                ],
            },
        )
        assert exported.status_code == 200
        assert "<score-partwise" in exported.json()["musicxml"]
        home_csp = client.get("/").headers["content-security-policy"]
        assert "connect-src 'self' blob: data:" in home_csp

        other = client.post("/api/session/guest").json()["access_token"]
        stolen = client.get(
            f"/api/projects/{project_id}",
            headers={"Authorization": f"Bearer {other}"},
        )
        assert stolen.status_code == 404
    reset_engine()


def test_cursor_publish_mode_rejects_guest_sessions(tmp_path: Path) -> None:
    reset_engine()
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{tmp_path / 'cursor.sqlite'}",
        db_rls_role=None,
        guest_jwt_secret="musicly-test-guest-secret-32bytes!",
        cursor_app_id="app_test_musicly",
        cursor_app_identity_issuer="https://identity.example.test",
        audit_db_enabled=False,
        cors_origins="http://localhost:5173",
        rate_limit_enabled=False,
    )
    with TestClient(create_app(settings)) as client:
        session = client.get("/api/session")
        assert session.status_code == 200
        assert session.json()["mode"] == "cursor"
        assert session.json()["authenticated"] is False

        guest = client.post("/api/session/guest")
        assert guest.status_code == 401

        forged = client.get(
            "/api/projects",
            headers={"Authorization": "Bearer guest-token"},
        )
        assert forged.status_code == 401
    reset_engine()
