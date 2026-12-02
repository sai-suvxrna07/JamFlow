"""DAW Phase 1: add workspace_json, swing, and playback_mode to projects.

Revision ID: 0005_daw_workspace
Revises: 0004_phase4_jobs
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_daw_workspace"
down_revision: str | None = "0004_phase4_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("workspace_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "projects",
        sa.Column("swing", sa.Float(), nullable=False, server_default="0.0"),
    )
    op.add_column(
        "projects",
        sa.Column(
            "playback_mode",
            sa.String(length=8),
            nullable=False,
            server_default=sa.text("'song'"),
        ),
    )
    op.create_check_constraint(
        "ck_projects_swing_range",
        "projects",
        "swing >= 0.0 AND swing <= 1.0",
    )
    op.create_check_constraint(
        "ck_projects_playback_mode",
        "projects",
        "playback_mode IN ('pat', 'song')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_projects_playback_mode", "projects", type_="check")
    op.drop_constraint("ck_projects_swing_range", "projects", type_="check")
    op.drop_column("projects", "playback_mode")
    op.drop_column("projects", "swing")
    op.drop_column("projects", "workspace_json")
