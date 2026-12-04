import os
import time
import uuid
from collections.abc import Generator
from pathlib import Path

import jwt
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from musico_api.config import Settings
from musico_api.db import reset_engine
from musico_api.main import create_app

TEST_JWT_SECRET = "musico-phase1-test-jwt-secret-32bytes!"
DEFAULT_TEST_DB_URL = "postgresql+psycopg://musico:musico@localhost:5432/musico_test"
ALEMBIC_INI_PATH = Path(__file__).resolve().parents[1] / "alembic.ini"


def normalize_pg_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def build_alembic_config(database_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", normalize_pg_url(database_url))
    return cfg


def make_jwt(
    user_id: uuid.UUID | str,
    *,
    email: str | None = None,
    secret: str = TEST_JWT_SECRET,
    aud: str | None = "authenticated",
    exp_offset_seconds: int = 3600,
    alg: str = "HS256",
) -> str:
    now = int(time.time())
    payload: dict[str, object] = {
        "sub": str(user_id),
        "role": "authenticated",
        "iat": now,
        "exp": now + exp_offset_seconds,
    }
    if email is not None:
        payload["email"] = email
    if aud is not None:
        payload["aud"] = aud
    return jwt.encode(payload, secret, algorithm=alg)


@pytest.fixture(scope="session")
def test_database_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    return normalize_pg_url(raw or DEFAULT_TEST_DB_URL)


@pytest.fixture(scope="session")
def alembic_config(test_database_url: str) -> Config:
    return build_alembic_config(test_database_url)


@pytest.fixture
def jwt_factory():
    return make_jwt


@pytest.fixture(scope="session")
def db_engine(test_database_url: str) -> Generator[Engine, None, None]:
    engine = create_engine(test_database_url, pool_pre_ping=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                "DROP TABLE IF EXISTS automation_clips, ai_generations, mixer_inserts, "
                "playlist_items, playlist_lanes, patterns, channels, jobs, assets, "
                "usage_quota, clips, tracks, projects, profiles, security_events, "
                "alembic_version CASCADE"
            )
        )
    command.upgrade(build_alembic_config(test_database_url), "head")
    yield engine
    reset_engine()
    engine.dispose()


@pytest.fixture
def clean_db(db_engine: Engine) -> Generator[Engine, None, None]:
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE automation_clips, ai_generations, mixer_inserts, "
                "playlist_items, playlist_lanes, patterns, channels, jobs, assets, "
                "usage_quota, clips, tracks, projects, profiles, security_events "
                "RESTART IDENTITY CASCADE"
            )
        )
    yield db_engine
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE automation_clips, ai_generations, mixer_inserts, "
                "playlist_items, playlist_lanes, patterns, channels, jobs, assets, "
                "usage_quota, clips, tracks, projects, profiles, security_events "
                "RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture
def api_client(
    test_database_url: str,
    clean_db: Engine,
) -> Generator[TestClient, None, None]:
    del clean_db
    reset_engine()
    settings = Settings(
        app_env="test",
        database_url=test_database_url,
        db_rls_role="authenticated",
        supabase_jwt_secret=TEST_JWT_SECRET,
        supabase_jwt_audience="authenticated",
        cors_origins="http://localhost:5173",
        audit_db_enabled=False,
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        yield client
    reset_engine()
