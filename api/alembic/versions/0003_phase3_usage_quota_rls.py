"""Phase 3: usage_quota table with owner-only RLS policies.

Revision ID: 0003_phase3_quota
Revises: 0002_phase2_timeline
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_phase3_quota"
down_revision: str | None = "0002_phase2_timeline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "usage_quota",
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column(
            "generations_used",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("owner_id", "date", name="pk_usage_quota"),
        sa.CheckConstraint("generations_used >= 0", name="ck_usage_quota_non_negative"),
    )

    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.usage_quota TO authenticated")
    op.execute("ALTER TABLE public.usage_quota ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.usage_quota FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY usage_quota_owner_all ON public.usage_quota
        FOR ALL TO authenticated
        USING (owner_id = auth.uid())
        WITH CHECK (owner_id = auth.uid())
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS usage_quota_owner_all ON public.usage_quota")
    op.drop_table("usage_quota")
