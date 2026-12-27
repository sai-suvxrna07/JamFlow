from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config

from musico_api import models  # noqa: F401
from musico_api.config import Settings
from musico_api.db import Base, get_engine

logger = logging.getLogger(__name__)

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def ensure_schema(settings: Settings) -> None:
    """Create or migrate the application schema for Postgres or SQLite fallback."""
    if not settings.database_url:
        return
    engine = get_engine(settings)
    if settings.is_sqlite:
        Base.metadata.create_all(engine)
        logger.info("SQLite schema ensured at %s", settings.database_url)
        return
    if not _ALEMBIC_INI.is_file():
        Base.metadata.create_all(engine)
        logger.warning("alembic.ini missing; created schema from SQLAlchemy metadata.")
        return
    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_database_url)
    command.upgrade(cfg, "head")
    logger.info("Alembic migrations applied to head.")
