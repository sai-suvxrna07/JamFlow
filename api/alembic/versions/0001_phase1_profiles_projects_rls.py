"""Phase 1: profiles and projects tables with Supabase-compatible RLS policies.

Revision ID: 0001_phase1_rls
Revises:
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_phase1_rls"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Provision Supabase-compatible `authenticated` role and `auth.uid()` stub only when
    # running against plain Postgres (local dev / CI). On Supabase both already exist.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                CREATE ROLE authenticated NOLOGIN;
            END IF;
        EXCEPTION
            WHEN insufficient_privilege THEN NULL;
        END
        $$;
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'auth' AND p.proname = 'uid'
            ) THEN
                CREATE SCHEMA IF NOT EXISTS auth;
                CREATE FUNCTION auth.uid() RETURNS uuid
                LANGUAGE sql
                STABLE
                AS $fn$
                    SELECT COALESCE(
                        NULLIF(current_setting('request.jwt.claim.sub', true), ''),
                        (NULLIF(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')
                    )::uuid
                $fn$;
                GRANT USAGE ON SCHEMA auth TO authenticated;
                GRANT EXECUTE ON FUNCTION auth.uid() TO authenticated;
            END IF;
        END
        $$;
        """
    )

    op.create_table(
        "profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.create_table(
        "projects",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("bpm", sa.Integer(), nullable=False, server_default=sa.text("120")),
        sa.Column("key", sa.String(length=32), nullable=False, server_default=sa.text("'C major'")),
        sa.Column(
            "time_signature",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'4/4'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("bpm >= 20 AND bpm <= 300", name="ck_projects_bpm_range"),
    )

    op.create_index(
        "ix_projects_owner_updated",
        "projects",
        ["owner_id", "updated_at"],
    )

    op.execute("ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE profiles FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE projects ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE projects FORCE ROW LEVEL SECURITY;")

    op.execute(
        """
        CREATE POLICY profiles_owner_all
        ON profiles
        FOR ALL
        TO authenticated
        USING (id = auth.uid())
        WITH CHECK (id = auth.uid());
        """
    )

    op.execute(
        """
        CREATE POLICY projects_owner_all
        ON projects
        FOR ALL
        TO authenticated
        USING (owner_id = auth.uid())
        WITH CHECK (owner_id = auth.uid());
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                GRANT USAGE ON SCHEMA public TO authenticated;
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE profiles, projects TO authenticated;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS projects_owner_all ON projects;")
    op.execute("DROP POLICY IF EXISTS profiles_owner_all ON profiles;")
    op.drop_index("ix_projects_owner_updated", table_name="projects")
    op.drop_table("projects")
    op.drop_table("profiles")
