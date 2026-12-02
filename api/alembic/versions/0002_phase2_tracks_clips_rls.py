"""Phase 2: tracks and clips tables with owner-only RLS policies.

Revision ID: 0002_phase2_timeline
Revises: 0001_phase1_rls
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_phase2_timeline"
down_revision: str | Sequence[str] | None = "0001_phase1_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tracks",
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
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("gain", sa.Float(), nullable=False, server_default=sa.text("1.0")),
        sa.Column("muted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("solo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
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
        sa.CheckConstraint("kind IN ('midi', 'audio')", name="ck_tracks_kind"),
        sa.CheckConstraint("gain >= 0.0 AND gain <= 2.0", name="ck_tracks_gain_range"),
    )
    op.create_index("ix_tracks_project_order", "tracks", ["project_id", "order"])

    op.create_table(
        "clips",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tracks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False, server_default=sa.text("'Clip'")),
        sa.Column("start_beat", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("length_beats", sa.Float(), nullable=False, server_default=sa.text("4.0")),
        sa.Column("midi_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
        sa.CheckConstraint("start_beat >= 0.0", name="ck_clips_start_non_negative"),
        sa.CheckConstraint("length_beats > 0.0", name="ck_clips_length_positive"),
    )
    op.create_index("ix_clips_track_start", "clips", ["track_id", "start_beat"])

    op.execute("ALTER TABLE tracks ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE tracks FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE clips ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE clips FORCE ROW LEVEL SECURITY;")

    op.execute(
        """
        CREATE POLICY tracks_owner_all
        ON tracks
        FOR ALL
        TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = tracks.project_id AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM projects p
                WHERE p.id = tracks.project_id AND p.owner_id = auth.uid()
            )
        );
        """
    )

    op.execute(
        """
        CREATE POLICY clips_owner_all
        ON clips
        FOR ALL
        TO authenticated
        USING (
            EXISTS (
                SELECT 1 FROM tracks t
                JOIN projects p ON p.id = t.project_id
                WHERE t.id = clips.track_id AND p.owner_id = auth.uid()
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM tracks t
                JOIN projects p ON p.id = t.project_id
                WHERE t.id = clips.track_id AND p.owner_id = auth.uid()
            )
        );
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE tracks, clips TO authenticated;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS clips_owner_all ON clips;")
    op.execute("DROP POLICY IF EXISTS tracks_owner_all ON tracks;")
    op.drop_index("ix_clips_track_start", table_name="clips")
    op.drop_table("clips")
    op.drop_index("ix_tracks_project_order", table_name="tracks")
    op.drop_table("tracks")
