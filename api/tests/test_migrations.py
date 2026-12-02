from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine

EXPECTED_TABLES = ("assets", "clips", "jobs", "profiles", "projects", "tracks", "usage_quota")


def test_migrations_apply_cleanly_from_zero_and_roundtrip(
    db_engine: Engine,
    alembic_config: Config,
) -> None:
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "DROP TABLE IF EXISTS jobs, assets, usage_quota, clips, tracks, projects, "
                "profiles, alembic_version CASCADE"
            )
        )
        conn.execute(text("DROP SCHEMA IF EXISTS auth CASCADE"))

    command.upgrade(alembic_config, "head")

    with db_engine.connect() as conn:
        tables = set(
            conn.scalars(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' "
                    "AND tablename IN "
                    "('profiles', 'projects', 'tracks', 'clips', 'usage_quota', 'assets', 'jobs')"
                )
            ).all()
        )
        assert tables == set(EXPECTED_TABLES)

        rls_flags = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity "
                "FROM pg_class WHERE relname IN "
                "('profiles', 'projects', 'tracks', 'clips', 'usage_quota', 'assets', 'jobs') "
                "ORDER BY relname"
            )
        ).all()
        assert rls_flags == [(name, True, True) for name in EXPECTED_TABLES]

        policies = set(
            conn.scalars(
                text(
                    "SELECT policyname FROM pg_policies "
                    "WHERE schemaname = 'public' "
                    "AND tablename IN "
                    "('profiles', 'projects', 'tracks', 'clips', 'usage_quota', 'assets', 'jobs')"
                )
            ).all()
        )
        assert {
            "profiles_owner_all",
            "projects_owner_all",
            "tracks_owner_all",
            "clips_owner_all",
            "usage_quota_owner_all",
            "assets_owner_all",
            "jobs_owner_all",
        }.issubset(policies)

    command.downgrade(alembic_config, "base")

    with db_engine.connect() as conn:
        remaining = conn.scalars(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' "
                "AND tablename IN "
                "('profiles', 'projects', 'tracks', 'clips', 'usage_quota', 'assets', 'jobs')"
            )
        ).all()
        assert remaining == []

    command.upgrade(alembic_config, "head")
