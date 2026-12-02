"""Add automation_clips table and playlist_items FK for DAW Phase 6.

Revision ID: 0010_daw_automation_clips
Revises: 0009_daw_ai_jobs_assets
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_daw_automation_clips"
down_revision: str | None = "0009_daw_ai_jobs_assets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automation_clips",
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
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("target_type", sa.String(length=24), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("param_path", sa.String(length=64), nullable=False),
        sa.Column("min_val", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("max_val", sa.Float(), nullable=False, server_default=sa.text("1.0")),
        sa.Column(
            "color",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'#fb7185'"),
        ),
        sa.Column(
            "points_json",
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
            "target_type IN ('mixer_insert', 'fx_slot', 'channel', 'master')",
            name="ck_automation_clips_target_type",
        ),
        sa.CheckConstraint(
            "max_val > min_val",
            name="ck_automation_clips_value_bounds",
        ),
    )
    op.create_index("ix_automation_clips_project_id", "automation_clips", ["project_id"])

    op.create_foreign_key(
        "fk_playlist_items_automation_clip_id",
        "playlist_items",
        "automation_clips",
        ["automation_clip_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.execute("ALTER TABLE automation_clips ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE automation_clips FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY automation_clips_owner_all ON automation_clips
        FOR ALL TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = automation_clips.project_id
                AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = automation_clips.project_id
                AND p.owner_id = auth.uid()
            )
        );
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON automation_clips TO authenticated;")


def downgrade() -> None:
    op.drop_constraint(
        "fk_playlist_items_automation_clip_id",
        "playlist_items",
        type_="foreignkey",
    )
    op.drop_index("ix_automation_clips_project_id", table_name="automation_clips")
    op.drop_table("automation_clips")
