from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine

EXPECTED_TABLES = ("clips", "profiles", "projects", "tracks")


def test_migrations_apply_cleanly_from_zero_and_roundtrip(
    db_engine: Engine,
    alembic_config: Config,
) -> None:
    # Start from a completely empty schema (including dropping the local auth stub).
    with db_engine.begin() as conn:
        conn.execute(
            text("DROP TABLE IF EXISTS clips, tracks, projects, profiles, alembic_version CASCADE")
        )
        conn.execute(text("DROP SCHEMA IF EXISTS auth CASCADE"))

    # Upgrade from zero.
    command.upgrade(alembic_config, "head")

    with db_engine.connect() as conn:
        tables = set(
            conn.scalars(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' "
                    "AND tablename IN ('profiles', 'projects', 'tracks', 'clips')"
                )
            ).all()
        )
        assert tables == set(EXPECTED_TABLES)

        rls_flags = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity "
                "FROM pg_class WHERE relname IN ('profiles', 'projects', 'tracks', 'clips') "
                "ORDER BY relname"
            )
        ).all()
        assert rls_flags == [(name, True, True) for name in EXPECTED_TABLES]

        policies = set(
            conn.scalars(
                text(
                    "SELECT policyname FROM pg_policies "
                    "WHERE schemaname = 'public' "
                    "AND tablename IN ('profiles', 'projects', 'tracks', 'clips')"
                )
            ).all()
        )
        assert {
            "profiles_owner_all",
            "projects_owner_all",
            "tracks_owner_all",
            "clips_owner_all",
        }.issubset(policies)

    # Downgrade cleanly to base.
    command.downgrade(alembic_config, "base")

    with db_engine.connect() as conn:
        remaining = conn.scalars(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' "
                "AND tablename IN ('profiles', 'projects', 'tracks', 'clips')"
            )
        ).all()
        assert remaining == []

    # Re-apply from zero so subsequent tests have the full schema.
    command.upgrade(alembic_config, "head")
