"""Add project lyrics and vocal asset source for mic recordings.

Revision ID: 0012_project_lyrics_vocals
Revises: 0011_security_hardening
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_project_lyrics_vocals"
down_revision: str | None = "0011_security_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_LYRICS_CHARS = 10_000


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("lyrics", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "ck_projects_lyrics_length",
        "projects",
        f"lyrics IS NULL OR char_length(lyrics) <= {MAX_LYRICS_CHARS}",
    )

    op.drop_constraint("ck_assets_source", "assets", type_="check")
    op.create_check_constraint(
        "ck_assets_source",
        "assets",
        "source IN ('upload', 'generated', 'stem', 'render', 'vocal')",
    )

    op.drop_constraint("ck_ai_generations_kind", "ai_generations", type_="check")
    op.create_check_constraint(
        "ck_ai_generations_kind",
        "ai_generations",
        "kind IN ('melody', 'chords', 'beat', 'fill', 'transcribe')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_ai_generations_kind", "ai_generations", type_="check")
    op.create_check_constraint(
        "ck_ai_generations_kind",
        "ai_generations",
        "kind IN ('melody', 'chords', 'beat', 'fill')",
    )

    op.drop_constraint("ck_assets_source", "assets", type_="check")
    op.create_check_constraint(
        "ck_assets_source",
        "assets",
        "source IN ('upload', 'generated', 'stem', 'render')",
    )

    op.drop_constraint("ck_projects_lyrics_length", "projects", type_="check")
    op.drop_column("projects", "lyrics")
