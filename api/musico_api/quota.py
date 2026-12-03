from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api import audit as audit_events
from musico_api.models import UsageQuota


@dataclass(frozen=True)
class QuotaStatus:
    date: date
    used: int
    limit: int

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)


def get_quota_status(
    db: Session,
    owner_id: uuid.UUID,
    *,
    daily_limit: int,
    today: date | None = None,
) -> QuotaStatus:
    day = today or datetime.now(UTC).date()
    row = db.scalar(
        select(UsageQuota).where(
            UsageQuota.owner_id == owner_id,
            UsageQuota.date == day,
        )
    )
    used = row.generations_used if row else 0
    return QuotaStatus(date=day, used=used, limit=daily_limit)


def _audit_exhausted(owner_id: uuid.UUID, used: int, limit: int) -> None:
    audit_events.audit(
        audit_events.QUOTA_EXHAUSTED,
        status_code=429,
        user_id=owner_id,
        detail={"used": used, "limit": limit},
    )


def consume_generation_quota(
    db: Session,
    owner_id: uuid.UUID,
    *,
    daily_limit: int,
    today: date | None = None,
) -> QuotaStatus:
    day = today or datetime.now(UTC).date()
    row = db.scalar(
        select(UsageQuota)
        .where(
            UsageQuota.owner_id == owner_id,
            UsageQuota.date == day,
        )
        .with_for_update()
    )
    if row is None:
        if daily_limit <= 0:
            _audit_exhausted(owner_id, 0, daily_limit)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Daily AI generation quota exceeded (0/0). Try again tomorrow.",
            )
        row = UsageQuota(owner_id=owner_id, date=day, generations_used=1)
        db.add(row)
        db.flush()
        return QuotaStatus(date=day, used=1, limit=daily_limit)

    if row.generations_used >= daily_limit:
        _audit_exhausted(owner_id, row.generations_used, daily_limit)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Daily AI generation quota exceeded ({row.generations_used}/{daily_limit}). "
                "Try again tomorrow."
            ),
        )

    row.generations_used += 1
    db.flush()
    return QuotaStatus(date=day, used=row.generations_used, limit=daily_limit)
