"""Security hardening: API-only RLS, least-privilege grants, and a security_events audit table.

* Every app table gets a RESTRICTIVE policy requiring ``musico.via_api = 'on'``, which only the
  API sets (``musico_api.db.apply_rls_context``). Supabase Data API (PostgREST/GraphQL/Realtime)
  clients holding the public anon key and a user JWT therefore cannot read or write app tables
  directly, e.g. to reset ``usage_quota``, enqueue ``jobs`` without quota, or forge ``assets``.
* ``anon`` loses all table privileges; ``authenticated`` loses TRUNCATE/REFERENCES/TRIGGER.
* ``alembic_version`` gets RLS and no anon/authenticated grants (it was writable via the Data API).
* ``assets.storage_path`` must start with the owner's id (NOT VALID: enforced for new rows only).
* Future tables created by the migration role no longer inherit anon/authenticated grants.

Revision ID: 0011_security_hardening
Revises: 0010_daw_automation_clips
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_security_hardening"
down_revision: str | None = "0010_daw_automation_clips"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_TABLES = (
    "profiles",
    "projects",
    "tracks",
    "clips",
    "usage_quota",
    "assets",
    "jobs",
    "channels",
    "patterns",
    "playlist_lanes",
    "playlist_items",
    "mixer_inserts",
    "automation_clips",
    "ai_generations",
)

API_GUARD = "coalesce(current_setting('musico.via_api', true), '') = 'on'"


def _if_role(role: str, statement: str) -> str:
    escaped = statement.replace("'", "''")
    return f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                EXECUTE '{escaped}';
            END IF;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE WARNING 'Skipped (insufficient privilege): {escaped}';
        END
        $$;
        """


def upgrade() -> None:
    # Local/CI parity with Supabase, which always has an `anon` role.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                CREATE ROLE anon NOLOGIN;
            END IF;
        EXCEPTION
            WHEN insufficient_privilege THEN NULL;
        END
        $$;
        """
    )

    for table in APP_TABLES:
        op.execute(f"REVOKE ALL ON TABLE public.{table} FROM PUBLIC")
        op.execute(_if_role("anon", f"REVOKE ALL ON TABLE public.{table} FROM anon"))
        op.execute(
            _if_role(
                "authenticated",
                f"REVOKE TRUNCATE, REFERENCES, TRIGGER ON TABLE public.{table} FROM authenticated",
            )
        )
        op.execute(f"DROP POLICY IF EXISTS {table}_api_only ON public.{table}")
        op.execute(
            f"""
            CREATE POLICY {table}_api_only ON public.{table}
            AS RESTRICTIVE
            FOR ALL TO authenticated
            USING ({API_GUARD})
            WITH CHECK ({API_GUARD})
            """
        )

    op.execute("ALTER TABLE public.alembic_version ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON TABLE public.alembic_version FROM PUBLIC")
    for role in ("anon", "authenticated"):
        op.execute(_if_role(role, f"REVOKE ALL ON TABLE public.alembic_version FROM {role}"))

    op.execute(
        "ALTER TABLE public.assets ADD CONSTRAINT ck_assets_storage_path_owner "
        "CHECK (split_part(storage_path, '/', 1) = owner_id::text "
        "AND position('..' in storage_path) = 0) NOT VALID"
    )

    op.create_table(
        "security_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="info"),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ip_hash", sa.String(length=32), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("method", sa.String(length=8), nullable=True),
        sa.Column("path", sa.String(length=256), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_index("ix_security_events_created", "security_events", ["created_at"])
    op.create_index(
        "ix_security_events_type_created", "security_events", ["event_type", "created_at"]
    )
    op.create_index("ix_security_events_user_created", "security_events", ["user_id", "created_at"])
    # RLS on with no policies: only the owning service connection (API audit writer, admin
    # aggregates) can touch it. Not FORCEd, so the owner is unaffected.
    op.execute("ALTER TABLE public.security_events ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON TABLE public.security_events FROM PUBLIC")
    op.execute("REVOKE ALL ON SEQUENCE public.security_events_id_seq FROM PUBLIC")
    for role in ("anon", "authenticated"):
        op.execute(_if_role(role, f"REVOKE ALL ON TABLE public.security_events FROM {role}"))
        op.execute(
            _if_role(role, f"REVOKE ALL ON SEQUENCE public.security_events_id_seq FROM {role}")
        )

    for role in ("anon", "authenticated"):
        op.execute(
            _if_role(
                role, f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {role}"
            )
        )
        op.execute(
            _if_role(
                role,
                f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {role}",
            )
        )
    op.execute(
        _if_role(
            "anon", "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM anon"
        )
    )


def downgrade() -> None:
    op.drop_index("ix_security_events_user_created", table_name="security_events")
    op.drop_index("ix_security_events_type_created", table_name="security_events")
    op.drop_index("ix_security_events_created", table_name="security_events")
    op.drop_table("security_events")
    op.execute("ALTER TABLE public.assets DROP CONSTRAINT IF EXISTS ck_assets_storage_path_owner")
    for table in APP_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_api_only ON public.{table}")
