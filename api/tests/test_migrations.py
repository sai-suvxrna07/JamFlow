from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine

EXPECTED_TABLES = (
    "ai_generations",
    "assets",
    "automation_clips",
    "channels",
    "clips",
    "jobs",
    "mixer_inserts",
    "patterns",
    "playlist_items",
    "playlist_lanes",
    "profiles",
    "projects",
    "tracks",
    "usage_quota",
)


def test_migrations_apply_cleanly_from_zero_and_roundtrip(
    db_engine: Engine,
    alembic_config: Config,
) -> None:
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "DROP TABLE IF EXISTS automation_clips, ai_generations, mixer_inserts, "
                "playlist_items, playlist_lanes, patterns, channels, jobs, assets, "
                "usage_quota, clips, tracks, projects, profiles, security_events, "
                "alembic_version CASCADE"
            )
        )
        conn.execute(text("DROP SCHEMA IF EXISTS auth CASCADE"))

    command.upgrade(alembic_config, "head")

    table_in = ", ".join(f"'{name}'" for name in EXPECTED_TABLES)
    with db_engine.connect() as conn:
        tables = set(
            conn.scalars(
                text(
                    "SELECT tablename FROM pg_tables "
                    f"WHERE schemaname = 'public' AND tablename IN ({table_in})"
                )
            ).all()
        )
        assert tables == set(EXPECTED_TABLES)

        rls_flags = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity "
                f"FROM pg_class WHERE relname IN ({table_in}) "
                "ORDER BY relname"
            )
        ).all()
        assert rls_flags == [(name, True, True) for name in EXPECTED_TABLES]

        policies = set(
            conn.scalars(
                text(
                    "SELECT policyname FROM pg_policies "
                    f"WHERE schemaname = 'public' AND tablename IN ({table_in})"
                )
            ).all()
        )
        assert {f"{name}_owner_all" for name in EXPECTED_TABLES}.issubset(policies)

    command.downgrade(alembic_config, "base")

    with db_engine.connect() as conn:
        remaining = conn.scalars(
            text(
                "SELECT tablename FROM pg_tables "
                f"WHERE schemaname = 'public' AND tablename IN ({table_in})"
            )
        ).all()
        assert remaining == []

    command.upgrade(alembic_config, "head")
