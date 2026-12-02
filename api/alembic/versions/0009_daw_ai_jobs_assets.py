"""DAW Phase 5: extend jobs/assets and add ai_generations table with RLS.

Revision ID: 0009_daw_ai_jobs_assets
Revises: 0008_daw_mixer_inserts
Create Date: 2026-12-02 03:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_daw_ai_jobs_assets"
down_revision: str | None = "0008_daw_mixer_inserts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Extend jobs.type check constraint to allow audio_to_midi
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint(
        "ck_jobs_type",
        "jobs",
        "type IN ('stem_separation', 'text_to_audio', 'audio_to_midi')",
    )

    # 2. Extend assets.source check constraint to allow render & add metadata_json
    op.drop_constraint("ck_assets_source", "assets", type_="check")
    op.create_check_constraint(
        "ck_assets_source",
        "assets",
        "source IN ('upload', 'generated', 'stem', 'render')",
    )
    op.add_column(
        "assets",
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    # 3. Create ai_generations telemetry table with owner-only RLS
    op.create_table(
        "ai_generations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("valid", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cost_estimate", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "kind IN ('melody', 'chords', 'beat', 'fill')",
            name="ck_ai_generations_kind",
        ),
        sa.CheckConstraint("attempts >= 1", name="ck_ai_generations_attempts"),
        sa.CheckConstraint("latency_ms >= 0", name="ck_ai_generations_latency"),
        sa.CheckConstraint("cost_estimate >= 0.0", name="ck_ai_generations_cost"),
    )
    op.create_index(
        "ix_ai_generations_owner_created",
        "ai_generations",
        ["owner_id", "created_at"],
    )
    op.create_index(
        "ix_ai_generations_kind_created",
        "ai_generations",
        ["kind", "created_at"],
    )

    op.execute("ALTER TABLE public.ai_generations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.ai_generations FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY ai_generations_owner_all ON public.ai_generations
        FOR ALL
        USING (owner_id = auth.uid())
        WITH CHECK (owner_id = auth.uid())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.ai_generations TO authenticated")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS ai_generations_owner_all ON public.ai_generations")
    op.drop_index("ix_ai_generations_kind_created", table_name="ai_generations")
    op.drop_index("ix_ai_generations_owner_created", table_name="ai_generations")
    op.drop_table("ai_generations")

    op.drop_column("assets", "metadata_json")
    op.drop_constraint("ck_assets_source", "assets", type_="check")
    op.create_check_constraint(
        "ck_assets_source",
        "assets",
        "source IN ('upload', 'generated', 'stem')",
    )

    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint(
        "ck_jobs_type",
        "jobs",
        "type IN ('stem_separation', 'text_to_audio')",
    )
