import json
import re
import uuid
from collections.abc import Generator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from musico_api.config import Settings, get_settings

_SAFE_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]*$")

_engine: Engine | None = None
_engine_url: str | None = None
_session_factory: sessionmaker[Session] | None = None


class Base(DeclarativeBase):
    pass


def get_engine(settings: Settings | None = None) -> Engine:
    global _engine, _engine_url, _session_factory
    cfg = settings or get_settings()
    url = cfg.sqlalchemy_database_url
    if _engine is None or _engine_url != url:
        if _engine is not None:
            _engine.dispose()
        _engine = create_engine(url, pool_pre_ping=True)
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
) -> None:
    """Bind the current transaction to the authenticated user's JWT subject and RLS role."""
    sub = str(user_id)
    claims = json.dumps({"sub": sub, "role": role or "authenticated"})
    session.execute(
        text(
            "SELECT set_config('request.jwt.claim.sub', :sub, true), "
            "set_config('request.jwt.claims', :claims, true)"
        ),
        {"sub": sub, "claims": claims},
    )
    if role:
        if not _SAFE_ROLE_RE.match(role):
            raise ValueError(f"Invalid Postgres role identifier: {role!r}")
        session.execute(text(f"SET LOCAL ROLE {role}"))


def open_rls_session(
    user_id: uuid.UUID,
    settings: Settings | None = None,
) -> Generator[Session, None, None]:
    cfg = settings or get_settings()
    factory = get_session_factory(cfg)
    with factory() as session:
        with session.begin():
            apply_rls_context(session, user_id=user_id, role=cfg.db_rls_role)
            yield session
