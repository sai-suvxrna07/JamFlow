"""DAW Phase 2: channels and patterns tables with owner-only RLS policies.

Revision ID: 0006_daw_channels_patterns
Revises: 0005_daw_workspace
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_daw_channels_patterns"
down_revision: str | Sequence[str] | None = "0005_daw_workspace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "channels",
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
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column(
            "color",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'#38bdf8'"),
        ),
        sa.Column(
            "instrument_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("volume", sa.Float(), nullable=False, server_default=sa.text("0.85")),
        sa.Column("pan", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("muted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("solo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "mixer_insert_index",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("order", sa.Integer(), nullable=False, server_default=sa.text("0")),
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
            "kind IN ('synth', 'fm_synth', 'drum_kit', 'sampler')",
            name="ck_channels_kind",
        ),
        sa.CheckConstraint(
            "volume >= 0.0 AND volume <= 2.0",
            name="ck_channels_volume_range",
        ),
        sa.CheckConstraint(
            "pan >= -1.0 AND pan <= 1.0",
            name="ck_channels_pan_range",
        ),
        sa.CheckConstraint(
            "mixer_insert_index >= 0 AND mixer_insert_index <= 32",
            name="ck_channels_mixer_insert_range",
        ),
    )
    op.create_index("ix_channels_project_order", "channels", ["project_id", "order"])

    op.create_table(
        "patterns",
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
        sa.Column(
            "color",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'#2dd4bf'"),
        ),
        sa.Column("length_beats", sa.Float(), nullable=False, server_default=sa.text("4.0")),
        sa.Column("step_count", sa.Integer(), nullable=False, server_default=sa.text("16")),
        sa.Column("swing", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column(
            "channel_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("order", sa.Integer(), nullable=False, server_default=sa.text("0")),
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
        sa.CheckConstraint("length_beats > 0.0", name="ck_patterns_length_positive"),
        sa.CheckConstraint("step_count IN (16, 32, 64)", name="ck_patterns_step_count"),
        sa.CheckConstraint("swing >= 0.0 AND swing <= 1.0", name="ck_patterns_swing_range"),
    )
    op.create_index("ix_patterns_project_order", "patterns", ["project_id", "order"])

    op.execute("ALTER TABLE channels ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE channels FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE patterns ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE patterns FORCE ROW LEVEL SECURITY;")

    op.execute(
        """
        CREATE POLICY channels_owner_all
        ON channels
        FOR ALL
        TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = channels.project_id AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = channels.project_id AND p.owner_id = auth.uid()
            )
        );
        """
    )

    op.execute(
        """
        CREATE POLICY patterns_owner_all
        ON patterns
        FOR ALL
        TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = patterns.project_id AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = patterns.project_id AND p.owner_id = auth.uid()
            )
        );
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE channels, patterns TO authenticated;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS patterns_owner_all ON patterns;")
    op.execute("DROP POLICY IF EXISTS channels_owner_all ON channels;")
    op.drop_index("ix_patterns_project_order", table_name="patterns")
    op.drop_table("patterns")
    op.drop_index("ix_channels_project_order", table_name="channels")
    op.drop_table("channels")
