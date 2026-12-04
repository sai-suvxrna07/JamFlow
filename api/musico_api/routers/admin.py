from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_app_settings, require_admin
from musico_api.config import Settings
from musico_api.db import get_session_factory

router = APIRouter(prefix="/admin", tags=["admin"])


class DailyUsage(BaseModel):
    date: date
    new_users: int = 0
    active_users: int = 0
    projects_created: int = 0
    ai_generations: int = 0
    ai_failures: int = 0
    jobs_created: int = 0
    jobs_failed: int = 0
    quota_generations: int = 0
    quota_exhausted: int = 0
    auth_failures: int = 0
    forbidden: int = 0
    rate_limited: int = 0
    oversized_requests: int = 0


class UsageTotals(BaseModel):
    users: int
    projects: int
    assets: int
    storage_bytes: int
    jobs: int
    ai_generations: int


class TopUser(BaseModel):
    user_id: uuid.UUID
    email: str | None
    generations: int
    jobs: int
    failed_jobs: int


class SecurityEventRead(BaseModel):
    created_at: datetime
    event_type: str
    severity: str
    user_id: uuid.UUID | None
    ip_hash: str | None
    method: str | None
    path: str | None
    status_code: int | None


class AdminUsageRead(BaseModel):
    generated_at: datetime
    window_days: int
    totals: UsageTotals
    jobs_by_status: dict[str, int]
    daily: list[DailyUsage]
    top_users: list[TopUser]
    recent_security_events: list[SecurityEventRead]


_EVENT_COLUMNS = {
    "auth.failure": "auth_failures",
    "authz.forbidden": "forbidden",
    "rate_limit.hit": "rate_limited",
    "quota.exhausted": "quota_exhausted",
    "request.too_large": "oversized_requests",
}


def _per_day(db: Session, sql: str, params: dict[str, Any]) -> dict[date, int]:
    return {row[0]: int(row[1] or 0) for row in db.execute(text(sql), params).all()}


def _security_events_available(db: Session) -> bool:
    return bool(db.execute(text("SELECT to_regclass('public.security_events')")).scalar())


@router.get("/usage", response_model=AdminUsageRead)
def admin_usage(
    _admin: Annotated[AuthenticatedUser, Depends(require_admin)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> AdminUsageRead:
    """Aggregate usage and security metrics. Never returns project, prompt, or audio content."""
    today = datetime.now(UTC).date()
    since_date = today - timedelta(days=days - 1)
    since = datetime.combine(since_date, datetime.min.time(), tzinfo=UTC)
    params = {"since": since, "since_date": since_date}

    # Cross-user aggregates need the service connection (no per-user RLS role), same as the
    # worker and scripts/metrics.py. Only counts and IDs leave this function.
    factory = get_session_factory(settings)
    with factory() as db, db.begin():
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SELECT set_config('statement_timeout', '10000', true)"))
        has_events = _security_events_available(db)

        day_utc = "(created_at AT TIME ZONE 'UTC')::date"
        new_users = _per_day(
            db,
            f"SELECT {day_utc}, count(*) FROM profiles WHERE created_at >= :since GROUP BY 1",
            params,
        )
        projects = _per_day(
            db,
            f"SELECT {day_utc}, count(*) FROM projects WHERE created_at >= :since GROUP BY 1",
            params,
        )
        ai_rows = db.execute(
            text(
                f"SELECT {day_utc}, count(*), count(*) FILTER (WHERE NOT valid) "
                "FROM ai_generations WHERE created_at >= :since GROUP BY 1"
            ),
            params,
        ).all()
        job_rows = db.execute(
            text(
                f"SELECT {day_utc}, count(*), count(*) FILTER (WHERE status = 'failed') "
                "FROM jobs WHERE created_at >= :since GROUP BY 1"
            ),
            params,
        ).all()
        quota = _per_day(
            db,
            "SELECT date, sum(generations_used) FROM usage_quota "
            "WHERE date >= :since_date GROUP BY 1",
            params,
        )
        active_sql = (
            "SELECT d, count(DISTINCT uid) FROM ("
            "  SELECT date AS d, owner_id AS uid FROM usage_quota WHERE date >= :since_date"
            "  UNION ALL"
            "  SELECT (updated_at AT TIME ZONE 'UTC')::date, owner_id FROM projects"
            "  WHERE updated_at >= :since"
        )
        if has_events:
            active_sql += (
                f"  UNION ALL SELECT {day_utc}, user_id FROM security_events"
                "  WHERE event_type = 'auth.user_seen' AND created_at >= :since"
                "  AND user_id IS NOT NULL"
            )
        active_sql += ") t GROUP BY d"
        active = _per_day(db, active_sql, params)

        events_by_day: dict[date, dict[str, int]] = defaultdict(dict)
        recent: list[SecurityEventRead] = []
        if has_events:
            for d, event_type, count in db.execute(
                text(
                    f"SELECT {day_utc}, event_type, count(*) FROM security_events "
                    "WHERE created_at >= :since GROUP BY 1, 2"
                ),
                params,
            ).all():
                events_by_day[d][event_type] = int(count)
            recent = [
                SecurityEventRead.model_validate(dict(row._mapping))
                for row in db.execute(
                    text(
                        "SELECT created_at, event_type, severity, user_id, ip_hash, method, "
                        "path, status_code FROM security_events "
                        "WHERE event_type <> 'auth.user_seen' "
                        "ORDER BY created_at DESC LIMIT 50"
                    )
                ).all()
            ]

        totals_row = db.execute(
            text(
                "SELECT (SELECT count(*) FROM profiles), (SELECT count(*) FROM projects), "
                "(SELECT count(*) FROM assets), (SELECT coalesce(sum(size_bytes), 0) FROM assets), "
                "(SELECT count(*) FROM jobs), (SELECT count(*) FROM ai_generations)"
            )
        ).one()
        jobs_by_status = {
            str(status): int(count)
            for status, count in db.execute(
                text("SELECT status, count(*) FROM jobs GROUP BY status")
            ).all()
        }
        top_rows = db.execute(
            text(
                """
                WITH gen AS (
                    SELECT owner_id, sum(generations_used) AS generations
                    FROM usage_quota WHERE date >= :since_date GROUP BY owner_id
                ), jb AS (
                    SELECT owner_id, count(*) AS jobs,
                           count(*) FILTER (WHERE status = 'failed') AS failed_jobs
                    FROM jobs WHERE created_at >= :since GROUP BY owner_id
                )
                SELECT coalesce(gen.owner_id, jb.owner_id) AS user_id, p.email,
                       coalesce(gen.generations, 0) AS generations,
                       coalesce(jb.jobs, 0) AS jobs, coalesce(jb.failed_jobs, 0) AS failed_jobs
                FROM gen FULL OUTER JOIN jb ON jb.owner_id = gen.owner_id
                LEFT JOIN profiles p ON p.id = coalesce(gen.owner_id, jb.owner_id)
                ORDER BY generations DESC, jobs DESC
                LIMIT 10
                """
            ),
            params,
        ).all()

    ai_by_day = {row[0]: (int(row[1]), int(row[2])) for row in ai_rows}
    jobs_by_day = {row[0]: (int(row[1]), int(row[2])) for row in job_rows}
    daily: list[DailyUsage] = []
    for offset in range(days):
        d = since_date + timedelta(days=offset)
        item = DailyUsage(
            date=d,
            new_users=new_users.get(d, 0),
            active_users=active.get(d, 0),
            projects_created=projects.get(d, 0),
            ai_generations=ai_by_day.get(d, (0, 0))[0],
            ai_failures=ai_by_day.get(d, (0, 0))[1],
            jobs_created=jobs_by_day.get(d, (0, 0))[0],
            jobs_failed=jobs_by_day.get(d, (0, 0))[1],
            quota_generations=quota.get(d, 0),
        )
        for event_type, column in _EVENT_COLUMNS.items():
            setattr(item, column, events_by_day.get(d, {}).get(event_type, 0))
        daily.append(item)

    return AdminUsageRead(
        generated_at=datetime.now(UTC),
        window_days=days,
        totals=UsageTotals(
            users=int(totals_row[0]),
            projects=int(totals_row[1]),
            assets=int(totals_row[2]),
            storage_bytes=int(totals_row[3]),
            jobs=int(totals_row[4]),
            ai_generations=int(totals_row[5]),
        ),
        jobs_by_status=jobs_by_status,
        daily=daily,
        top_users=[TopUser.model_validate(dict(row._mapping)) for row in top_rows],
        recent_security_events=recent,
    )
