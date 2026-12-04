import json
import logging
import uuid
from collections.abc import Generator

import jwt
import pytest
from conftest import TEST_JWT_SECRET, make_jwt
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from musico_api.config import Settings
from musico_api.db import reset_engine
from musico_api.main import create_app
from musico_api.observability import redact
from musico_api.storage import StorageService, storage_path_belongs_to
from musico_worker.providers import synthesize_sine_wav

ORIGIN = "http://localhost:5173"


def _settings(database_url: str | None, **overrides: object) -> Settings:
    base: dict[str, object] = {
        "_env_file": None,
        "app_env": "test",
        "database_url": database_url,
        "db_rls_role": "authenticated",
        "supabase_jwt_secret": TEST_JWT_SECRET,
        "supabase_jwt_audience": "authenticated",
        "cors_origins": ORIGIN,
        "audit_db_enabled": False,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def make_client(test_database_url: str, clean_db: Engine) -> Generator[callable, None, None]:  # type: ignore[valid-type]
    del clean_db
    clients: list[TestClient] = []

    def factory(**overrides: object) -> TestClient:
        reset_engine()
        client = TestClient(create_app(_settings(test_database_url, **overrides)))
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.close()
    reset_engine()


def _auth(user_id: uuid.UUID, email: str | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_jwt(user_id, email=email)}"}


def test_security_headers_and_request_id() -> None:
    client = TestClient(create_app(_settings(None)))
    resp = client.get("/healthz", headers={"X-Request-ID": "trace-abc-12345"})
    assert resp.headers["x-request-id"] == "trace-abc-12345"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    assert "strict-transport-security" not in resp.headers

    bad = client.get("/healthz", headers={"X-Request-ID": "bad id\nwith newline"})
    assert bad.headers["x-request-id"] != "bad id\nwith newline"
    assert len(bad.headers["x-request-id"]) == 32

    api = client.get("/api/me")
    assert api.status_code == 401
    assert api.headers["cache-control"] == "no-store"


def test_production_enables_hsts_and_hides_docs() -> None:
    client = TestClient(create_app(_settings(None, app_env="production")))
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert "max-age" in client.get("/healthz").headers["strict-transport-security"]

    dev = TestClient(create_app(_settings(None)))
    assert dev.get("/openapi.json").status_code == 200


def test_cors_is_restricted_to_configured_origin() -> None:
    client = TestClient(create_app(_settings(None)))
    ok = client.options(
        "/api/projects",
        headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"},
    )
    assert ok.headers["access-control-allow-origin"] == ORIGIN
    assert "access-control-allow-credentials" not in ok.headers

    evil = client.options(
        "/api/projects",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in evil.headers


def test_request_body_size_limits() -> None:
    client = TestClient(create_app(_settings(None, max_request_body_bytes=1024)))
    declared = client.post(
        "/api/projects",
        content=b"x" * 2048,
        headers={"Content-Type": "application/json", "Origin": ORIGIN},
    )
    assert declared.status_code == 413
    assert declared.headers["access-control-allow-origin"] == ORIGIN

    def chunks() -> Generator[bytes, None, None]:
        for _ in range(4):
            yield b"x" * 512

    streamed = client.post(
        "/api/projects",
        content=chunks(),
        headers={"Content-Type": "application/json", **_auth(uuid.uuid4())},
    )
    assert streamed.status_code == 413


def test_per_ip_rate_limit_returns_429_with_retry_after(caplog) -> None:
    client = TestClient(create_app(_settings(None, rate_limit_ip_per_minute=3)))
    with caplog.at_level(logging.INFO, logger="musico.audit"):
        codes = [client.get("/healthz", headers={"Origin": ORIGIN}) for _ in range(4)]
    assert [r.status_code for r in codes[:3]] == [200, 200, 200]
    limited = codes[3]
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    assert limited.headers["access-control-allow-origin"] == ORIGIN
    assert any("rate_limit.hit" in r.getMessage() for r in caplog.records)

    # A spoofed left-most X-Forwarded-For entry must not reset the bucket.
    spoofed = client.get("/healthz", headers={"X-Forwarded-For": "1.2.3.4, testclient"})
    assert spoofed.status_code in {200, 429}
    forwarded = TestClient(create_app(_settings(None, rate_limit_ip_per_minute=1)))
    assert (
        forwarded.get("/healthz", headers={"X-Forwarded-For": "9.9.9.9, 5.5.5.5"}).status_code
        == 200
    )
    assert (
        forwarded.get("/healthz", headers={"X-Forwarded-For": "8.8.8.8, 5.5.5.5"}).status_code
        == 429
    )


def test_per_user_and_expensive_rate_limits(make_client) -> None:
    client = make_client(rate_limit_user_per_minute=100, rate_limit_expensive_per_minute=2)
    headers = _auth(uuid.uuid4())
    body = {"key": "C major", "mood": "uplifting", "bars": 4}
    codes = [
        client.post("/api/ai/chords", headers=headers, json=body).status_code for _ in range(3)
    ]
    assert codes == [200, 200, 429]
    # Another user has an independent budget.
    assert client.post("/api/ai/chords", headers=_auth(uuid.uuid4()), json=body).status_code == 200

    strict = make_client(rate_limit_user_per_minute=2)
    user_headers = _auth(uuid.uuid4())
    assert [strict.get("/api/projects", headers=user_headers).status_code for _ in range(3)] == [
        200,
        200,
        429,
    ]


def test_auth_failures_and_role_checks_are_audited(caplog) -> None:
    client = TestClient(create_app(_settings(None)))
    with caplog.at_level(logging.INFO, logger="musico.audit"):
        assert client.get("/api/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert any("auth.failure" in r.getMessage() for r in caplog.records)

    service_token = jwt.encode(
        {"sub": str(uuid.uuid4()), "role": "service_role", "aud": "authenticated", "exp": 2**31},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    resp = client.get("/api/me", headers={"Authorization": f"Bearer {service_token}"})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Token role is not allowed."


def test_issuer_is_enforced_when_configured(make_client) -> None:
    client = make_client(supabase_jwt_issuer="https://ref.supabase.co/auth/v1")
    user_id = uuid.uuid4()
    no_iss = make_jwt(user_id)
    assert client.get("/api/me", headers={"Authorization": f"Bearer {no_iss}"}).status_code == 401
    good = jwt.encode(
        {
            "sub": str(user_id),
            "role": "authenticated",
            "aud": "authenticated",
            "iss": "https://ref.supabase.co/auth/v1",
            "exp": 2**31,
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    assert client.get("/api/me", headers={"Authorization": f"Bearer {good}"}).status_code == 200


def test_security_events_are_persisted(make_client, clean_db: Engine) -> None:
    client = make_client(audit_db_enabled=True)
    user_id = uuid.uuid4()
    assert client.get("/api/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    assert client.get("/api/me", headers=_auth(user_id, "user@example.com")).status_code == 200
    client.app.state.security.audit.flush()
    with clean_db.connect() as conn:
        rows = conn.execute(
            text("SELECT event_type, user_id, path FROM security_events ORDER BY id")
        ).all()
    types = [r[0] for r in rows]
    assert "auth.failure" in types
    assert ("auth.user_seen", user_id, "/api/me") in [tuple(r) for r in rows]


def _postgrest_like(conn, user_id: uuid.UUID) -> None:
    """Mimic a Supabase Data API request: authenticated role + JWT claims, no API marker."""
    conn.execute(
        text(
            "SELECT set_config('request.jwt.claim.sub', :sub, true), "
            "set_config('request.jwt.claims', :claims, true)"
        ),
        {"sub": str(user_id), "claims": json.dumps({"sub": str(user_id), "role": "authenticated"})},
    )
    conn.execute(text("SET LOCAL ROLE authenticated"))


def test_data_api_cannot_bypass_the_api(make_client, clean_db: Engine) -> None:
    client = make_client()
    user_id = uuid.uuid4()
    headers = _auth(user_id)
    assert client.post("/api/projects", headers=headers, json={"title": "Mine"}).status_code == 201
    assert (
        client.post(
            "/api/ai/chords",
            headers=headers,
            json={"key": "C major", "mood": "dark", "bars": 4, "vary_with_llm": True},
        ).status_code
        == 200
    )

    with clean_db.begin() as conn:
        _postgrest_like(conn, user_id)
        assert conn.scalar(text("SELECT count(*) FROM projects")) == 0
        assert conn.execute(text("UPDATE usage_quota SET generations_used = 0")).rowcount == 0
        assert conn.execute(text("DELETE FROM usage_quota")).rowcount == 0

    for statement in (
        "INSERT INTO jobs (owner_id, type, status, input) "
        "VALUES (:uid, 'stem_separation', 'queued', '{}'::jsonb)",
        "INSERT INTO projects (owner_id, title) VALUES (:uid, 'direct')",
        "TRUNCATE usage_quota",
        "SELECT * FROM security_events",
    ):
        with pytest.raises(DBAPIError):
            with clean_db.begin() as conn:
                _postgrest_like(conn, user_id)
                conn.execute(text(statement), {"uid": user_id})

    with clean_db.connect() as conn:
        used = conn.scalar(text("SELECT generations_used FROM usage_quota"))
        assert used == 1
        privileges = conn.execute(
            text(
                "SELECT has_table_privilege('anon', 'public.projects', 'SELECT'), "
                "has_table_privilege('anon', 'public.alembic_version', 'UPDATE'), "
                "has_table_privilege('authenticated', 'public.alembic_version', 'SELECT'), "
                "has_table_privilege('authenticated', 'public.usage_quota', 'TRUNCATE'), "
                "has_table_privilege('authenticated', 'public.security_events', 'SELECT')"
            )
        ).one()
        assert tuple(privileges) == (False, False, False, False, False)
        assert conn.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE relname = 'alembic_version'")
        )


def test_assets_storage_path_must_belong_to_owner(clean_db: Engine) -> None:
    owner = uuid.uuid4()
    with pytest.raises(DBAPIError):
        with clean_db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO assets (owner_id, storage_path, type, size_bytes, source) "
                    "VALUES (:o, :p, 'audio/wav', 10, 'upload')"
                ),
                {"o": owner, "p": f"{uuid.uuid4()}/uploads/victim.wav"},
            )
    assert storage_path_belongs_to(f"{owner}/uploads/a.wav", owner)
    assert not storage_path_belongs_to(f"{owner}/../x/a.wav", owner)
    assert not storage_path_belongs_to(f"{uuid.uuid4()}/uploads/a.wav", owner)


def test_local_storage_rejects_sibling_prefix_traversal(tmp_path) -> None:
    root = tmp_path / "musico-storage"
    root.mkdir()
    service = StorageService(_settings(None, local_storage_dir=str(root)))
    with pytest.raises(ValueError):
        service._resolve_local_path("../musico-storage-evil/x.wav")
    with pytest.raises(ValueError):
        service._resolve_local_path("../../etc/passwd")


def test_storage_path_rejects_dangerous_schemes(make_client) -> None:
    client = make_client()
    headers = _auth(uuid.uuid4())
    project = client.post("/api/projects", headers=headers, json={"title": "T"}).json()
    resp = client.put(
        f"/api/projects/{project['id']}/timeline",
        headers=headers,
        json={
            "tracks": [
                {
                    "kind": "audio",
                    "name": "Audio",
                    "clips": [{"name": "c", "storage_path": "javascript:alert(1)"}],
                }
            ]
        },
    )
    assert resp.status_code == 422


def test_admin_usage_is_gated_and_content_free(make_client) -> None:
    admin_id = uuid.uuid4()
    user_id = uuid.uuid4()
    client = make_client(admin_emails="Sai@Example.com", audit_db_enabled=True)
    user_headers = _auth(user_id, "user@example.com")
    client.get("/api/me", headers=user_headers)
    client.post("/api/projects", headers=user_headers, json={"title": "Top Secret Song"})

    assert client.get("/api/admin/usage", headers=user_headers).status_code == 403
    assert client.get("/api/admin/usage").status_code == 401

    resp = client.get("/api/admin/usage?days=7", headers=_auth(admin_id, "sai@example.com"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["window_days"] == 7
    assert len(data["daily"]) == 7
    assert data["totals"]["projects"] == 1
    assert data["daily"][-1]["projects_created"] == 1
    assert data["daily"][-1]["forbidden"] >= 0
    assert "Top Secret Song" not in resp.text
    assert (
        client.get(
            "/api/admin/usage?days=365", headers=_auth(admin_id, "sai@example.com")
        ).status_code
        == 422
    )

    pinned = make_client(admin_emails="sai@example.com", admin_user_ids=str(uuid.uuid4()))
    assert (
        pinned.get("/api/admin/usage", headers=_auth(admin_id, "sai@example.com")).status_code
        == 403
    )

    nobody = make_client(admin_emails="")
    assert (
        nobody.get("/api/admin/usage", headers=_auth(admin_id, "sai@example.com")).status_code
        == 403
    )


def test_job_retries_consume_quota_and_are_capped(make_client, clean_db: Engine, tmp_path) -> None:
    client = make_client(max_job_retries=2, local_storage_dir=str(tmp_path))
    headers = _auth(uuid.uuid4())
    upload = client.post(
        "/api/assets/upload",
        headers=headers,
        files={"file": ("a.wav", synthesize_sine_wav(1.0), "audio/wav")},
    )
    assert upload.status_code == 201
    job = client.post("/api/jobs/stems", headers=headers, json={"asset_id": upload.json()["id"]})
    assert job.status_code == 202
    job_id = job.json()["id"]

    def fail_job() -> None:
        with clean_db.begin() as conn:
            conn.execute(text("UPDATE jobs SET status = 'failed' WHERE id = :id"), {"id": job_id})

    for expected_used in (2, 3):
        fail_job()
        assert client.post(f"/api/jobs/{job_id}/retry", headers=headers).status_code == 200
        assert client.get("/api/ai/quota", headers=headers).json()["used"] == expected_used
    fail_job()
    capped = client.post(f"/api/jobs/{job_id}/retry", headers=headers)
    assert capped.status_code == 409


def test_worker_refuses_forged_storage_paths_and_reaps_stale_jobs(
    clean_db: Engine, test_database_url: str, tmp_path
) -> None:
    from musico_worker.config import WorkerSettings
    from musico_worker.main import poll_once

    owner = uuid.uuid4()
    victim_path = f"{uuid.uuid4()}/uploads/secret.wav"
    with clean_db.begin() as conn:
        forged_id = conn.scalar(
            text(
                "INSERT INTO jobs (owner_id, type, status, input) "
                "VALUES (:o, 'stem_separation', 'queued', CAST(:i AS jsonb)) RETURNING id"
            ),
            {"o": owner, "i": json.dumps({"storage_path": victim_path, "duration_s": 1})},
        )
        stale_id = conn.scalar(
            text(
                "INSERT INTO jobs (owner_id, type, status, input, started_at) "
                "VALUES (:o, 'audio_to_midi', 'running', '{}'::jsonb, now() - interval '2 hours') "
                "RETURNING id"
            ),
            {"o": owner},
        )

    cfg = WorkerSettings(database_url=test_database_url, local_storage_dir=str(tmp_path))
    assert poll_once(cfg) is True

    with clean_db.connect() as conn:
        rows = dict(
            conn.execute(text("SELECT id, status || ':' || coalesce(error, '') FROM jobs")).all()
        )
    assert rows[forged_id].startswith("failed:PermissionError")
    assert rows[stale_id].startswith("failed:Job timed out")


def test_sentry_is_noop_without_dsn_and_scrubs_when_enabled(monkeypatch) -> None:
    import sentry_sdk

    from musico_api.observability import init_sentry

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    assert init_sentry(None, environment="test") is False
    assert init_sentry("  ", environment="test") is False
    assert calls == []

    assert init_sentry("https://pub@o0.ingest.sentry.io/1", environment="production") is True
    options = calls[0]
    assert options["send_default_pii"] is False
    scrub = options["before_send"]
    event = scrub(  # type: ignore[operator]
        {"request": {"headers": {"Authorization": "Bearer abc"}, "data": {"prompt": "secret"}}},
        {},
    )
    assert event["request"]["headers"]["Authorization"] == "[REDACTED]"
    assert event["request"]["data"] == "[REDACTED]"


def test_redaction_scrubs_secrets() -> None:
    sample = (
        "Authorization: Bearer abc.def.ghi.jkl token=xyz123 "
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig "
        "postgresql://postgres:hunter2@db.example.com:5432/postgres "
        "sk-proj-abcdefghijklmnopqrstuvwx https://x?key=" + "AIza" + "SyA1234567890abcdefghijk"
        # Built at runtime so secret scanners don't flag this fake key.
    )
    cleaned = redact(sample)
    for secret in ("abc.def.ghi", "xyz123", "eyJzdWIiOiIxMjMifQ", "hunter2", "abcdefghijklmnop"):
        assert secret not in cleaned
    assert "AIzaSy" not in cleaned
    assert redact("Missing bearer token.") == "Missing bearer token."
