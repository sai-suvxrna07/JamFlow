"""Add mixer_inserts table for DAW Phase 4 Mixer Console, FX Rack & Sends.

Revision ID: 0008_daw_mixer_inserts
Revises: 0007_daw_playlist
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_daw_mixer_inserts"
down_revision: str | None = "0007_daw_playlist"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mixer_inserts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("insert_index", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column(
            "color",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'#2dd4bf'"),
        ),
        sa.Column("volume", sa.Float(), nullable=False, server_default=sa.text("0.85")),
        sa.Column("pan", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("stereo_width", sa.Float(), nullable=False, server_default=sa.text("1.0")),
        sa.Column("muted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("solo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "effects_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "sends_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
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
        sa.CheckConstraint(
            "insert_index >= 0 AND insert_index <= 16",
            name="ck_mixer_inserts_index_range",
        ),
        sa.CheckConstraint(
            "volume >= 0.0 AND volume <= 2.0",
            name="ck_mixer_inserts_volume_range",
        ),
        sa.CheckConstraint(
            "pan >= -1.0 AND pan <= 1.0",
            name="ck_mixer_inserts_pan_range",
        ),
        sa.CheckConstraint(
            "stereo_width >= 0.0 AND stereo_width <= 2.0",
            name="ck_mixer_inserts_width_range",
        ),
        sa.UniqueConstraint(
            "project_id",
            "insert_index",
            name="uq_mixer_inserts_project_index",
        ),
    )
    op.create_index("ix_mixer_inserts_project_id", "mixer_inserts", ["project_id"])

    op.execute("ALTER TABLE mixer_inserts ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE mixer_inserts FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY mixer_inserts_owner_all ON mixer_inserts
        FOR ALL TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = mixer_inserts.project_id
                AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = mixer_inserts.project_id
                AND p.owner_id = auth.uid()
            )
        );
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON mixer_inserts TO authenticated;")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS mixer_inserts_owner_all ON mixer_inserts;")
    op.drop_index("ix_mixer_inserts_project_id", table_name="mixer_inserts")
    op.drop_table("mixer_inserts")
