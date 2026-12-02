"""DAW Phase 3: playlist_lanes and playlist_items tables with owner-only RLS policies.

Revision ID: 0007_daw_playlist
Revises: 0006_daw_channels_patterns
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_daw_playlist"
down_revision: str | Sequence[str] | None = "0006_daw_channels_patterns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "playlist_lanes",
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
        sa.Column("muted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("solo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("height_px", sa.Integer(), nullable=False, server_default=sa.text("64")),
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
            "height_px >= 32 AND height_px <= 240",
            name="ck_playlist_lanes_height_range",
        ),
    )
    op.create_index("ix_playlist_lanes_project_order", "playlist_lanes", ["project_id", "order"])

    op.create_table(
        "playlist_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "lane_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("playlist_lanes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "color",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'#2dd4bf'"),
        ),
        sa.Column("start_beat", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("length_beats", sa.Float(), nullable=False, server_default=sa.text("4.0")),
        sa.Column("offset_beats", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column(
            "pattern_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("patterns.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("automation_clip_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("storage_path", sa.Text(), nullable=True),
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
            "kind IN ('pattern', 'audio', 'automation')",
            name="ck_playlist_items_kind",
        ),
        sa.CheckConstraint("start_beat >= 0.0", name="ck_playlist_items_start_non_negative"),
        sa.CheckConstraint("length_beats > 0.0", name="ck_playlist_items_length_positive"),
        sa.CheckConstraint("offset_beats >= 0.0", name="ck_playlist_items_offset_non_negative"),
        sa.CheckConstraint(
            "(kind = 'pattern' AND pattern_id IS NOT NULL) "
            "OR kind = 'audio' OR kind = 'automation'",
            name="ck_playlist_items_kind_ref",
        ),
    )
    op.create_index("ix_playlist_items_lane_start", "playlist_items", ["lane_id", "start_beat"])

    op.execute("ALTER TABLE playlist_lanes ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE playlist_lanes FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE playlist_items ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE playlist_items FORCE ROW LEVEL SECURITY;")

    op.execute(
        """
        CREATE POLICY playlist_lanes_owner_all
        ON playlist_lanes
        FOR ALL
        TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = playlist_lanes.project_id AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = playlist_lanes.project_id AND p.owner_id = auth.uid()
            )
        );
        """
    )

    op.execute(
        """
        CREATE POLICY playlist_items_owner_all
        ON playlist_items
        FOR ALL
        TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM playlist_lanes l
                JOIN projects p ON p.id = l.project_id
                WHERE l.id = playlist_items.lane_id AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM playlist_lanes l
                JOIN projects p ON p.id = l.project_id
                WHERE l.id = playlist_items.lane_id AND p.owner_id = auth.uid()
            )
        );
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE
                ON TABLE playlist_lanes, playlist_items TO authenticated;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS playlist_items_owner_all ON playlist_items;")
    op.execute("DROP POLICY IF EXISTS playlist_lanes_owner_all ON playlist_lanes;")
    op.drop_index("ix_playlist_items_lane_start", table_name="playlist_items")
    op.drop_table("playlist_items")
    op.drop_index("ix_playlist_lanes_project_order", table_name="playlist_lanes")
    op.drop_table("playlist_lanes")
