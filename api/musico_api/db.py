import json
import re
import uuid
from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from musico_api.config import Settings, get_settings

_SAFE_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]*$")

_engine: Engine | None = None
_engine_url: str | None = None
_session_factory: sessionmaker[Session] | None = None


class Base(DeclarativeBase):
    pass


def _sqlite_connect_args(url: str) -> dict[str, object]:
    if url.startswith("sqlite:"):
        return {"check_same_thread": False}
    return {}


def get_engine(settings: Settings | None = None) -> Engine:
    global _engine, _engine_url, _session_factory
    cfg = settings or get_settings()
    url = cfg.sqlalchemy_database_url
    if _engine is None or _engine_url != url:
        if _engine is not None:
            _engine.dispose()
        kwargs: dict[str, object] = {"pool_pre_ping": True, "hide_parameters": True}
        connect_args = _sqlite_connect_args(url)
        if connect_args:
            kwargs["connect_args"] = connect_args
            if url in {"sqlite://", "sqlite:///:memory:"}:
                kwargs["poolclass"] = StaticPool
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite:"):

            @event.listens_for(_engine, "connect")
            def _enable_sqlite_fk(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        _engine_url = url
        _session_factory = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _engine


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    get_engine(settings)
    assert _session_factory is not None
    return _session_factory


def reset_engine() -> None:
    global _engine, _engine_url, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _engine_url = None
    _session_factory = None


def apply_rls_context(
    session: Session,
    user_id: uuid.UUID,
    role: str | None = "authenticated",
    statement_timeout_ms: int | None = None,
) -> None:
    """Bind the current transaction to the authenticated user's JWT subject and RLS role.

    ``musico.via_api`` marks the transaction as API-originated. Restrictive RLS policies
    (migration 0011) require it, so Supabase Data API (PostgREST) clients holding the public
    anon key plus a user JWT cannot read or write app tables directly and bypass API checks.
    SQLite fallback skips Postgres session GUCs and relies on owner_id filters.
    """
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        return

    sub = str(user_id)
    claims = json.dumps({"sub": sub, "role": role or "authenticated"})
    session.execute(
        text(
            "SELECT set_config('request.jwt.claim.sub', :sub, true), "
            "set_config('request.jwt.claims', :claims, true), "
            "set_config('musico.via_api', 'on', true)"
        ),
        {"sub": sub, "claims": claims},
    )
    if statement_timeout_ms and statement_timeout_ms > 0:
        session.execute(
            text("SELECT set_config('statement_timeout', :ms, true)"),
            {"ms": str(int(statement_timeout_ms))},
        )
    if role:
        if not _SAFE_ROLE_RE.match(role):
            raise ValueError(f"Invalid Postgres role identifier: {role!r}")
        try:
            with session.begin_nested():
                session.execute(text(f"SET LOCAL ROLE {role}"))
        except Exception:
            # Managed Postgres hosts may not provision the Supabase `authenticated` role.
            pass


def open_rls_session(
    user_id: uuid.UUID,
    settings: Settings | None = None,
) -> Generator[Session, None, None]:
    cfg = settings or get_settings()
    factory = get_session_factory(cfg)
    with factory() as session:
        with session.begin():
            apply_rls_context(
                session,
                user_id=user_id,
                role=None if cfg.is_sqlite else cfg.db_rls_role,
                statement_timeout_ms=None if cfg.is_sqlite else cfg.db_statement_timeout_ms,
            )
            yield session


def check_database(settings: Settings, timeout_ms: int = 3000) -> bool:
    """Return True when ``SELECT 1`` succeeds within ``timeout_ms``."""
    factory = get_session_factory(settings)
    with factory() as session, session.begin():
        if not settings.is_sqlite:
            session.execute(
                text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(timeout_ms)}
            )
        return session.execute(text("SELECT 1")).scalar() == 1
