#!/usr/bin/env python3
"""Collect real product, performance, and AI cost metrics from the Musico Postgres DB.

Usage:
    DATABASE_URL=postgresql://... python scripts/metrics.py
    python scripts/metrics.py --days 30 --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg


def _normalize_psycopg_url(url: str) -> str:
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url.removeprefix("postgresql+psycopg://")
    return url


def _round_or_none(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def collect_metrics(
    database_url: str,
    *,
    days: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Query Postgres directly for real Musico metrics. Never fabricates data."""
    if days < 1:
        raise ValueError("days must be >= 1")

    ref_now = (now or datetime.now(UTC)).astimezone(UTC)
    window_start = ref_now - timedelta(days=days)
    window_7d_start = ref_now - timedelta(days=7)
    month_start = ref_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    conn_url = _normalize_psycopg_url(database_url)
    with psycopg.connect(conn_url) as conn:
        with conn.cursor() as cur:
            # 1. Registered & active users
            cur.execute("SELECT COUNT(*) FROM profiles")
            registered_users = int(cur.fetchone()[0])

            active_user_sql = """
                SELECT COUNT(DISTINCT owner_id)
                FROM (
                    SELECT owner_id FROM projects WHERE updated_at >= %(since)s
                    UNION
                    SELECT owner_id FROM jobs WHERE created_at >= %(since)s
                    UNION
                    SELECT owner_id FROM usage_quota WHERE updated_at >= %(since)s
                    UNION
                    SELECT owner_id FROM assets WHERE created_at >= %(since)s
                ) AS active_owners
            """
            cur.execute(active_user_sql, {"since": window_7d_start})
            active_users_7d = int(cur.fetchone()[0])

            cur.execute(active_user_sql, {"since": window_start})
            active_users_window = int(cur.fetchone()[0])

            # 2. Projects, tracks, clips
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_projects,
                    COUNT(*) FILTER (WHERE created_at >= %(since)s) AS window_projects
                FROM projects
                """,
                {"since": window_start},
            )
            proj_row = cur.fetchone()
            projects_total = int(proj_row[0])
            projects_in_window = int(proj_row[1])

            cur.execute("SELECT COUNT(*) FROM tracks")
            tracks_total = int(cur.fetchone()[0])

            cur.execute("SELECT COUNT(*) FROM clips")
            clips_total = int(cur.fetchone()[0])

            # 3. AI generations by type (melody quota + async jobs)
            cur.execute(
                """
                SELECT
                    COALESCE(SUM(generations_used), 0) AS total_used,
                    COALESCE(SUM(generations_used) FILTER (WHERE date >= %(since_date)s), 0)
                        AS window_used
                FROM usage_quota
                """,
                {"since_date": window_start.date()},
            )
            quota_row = cur.fetchone()
            melody_total = int(quota_row[0])
            melody_in_window = int(quota_row[1])

            cur.execute(
                """
                SELECT
                    type,
                    COUNT(*) AS total_count,
                    COUNT(*) FILTER (WHERE created_at >= %(since)s) AS window_count,
                    COUNT(*) FILTER (WHERE status = 'succeeded') AS succeeded_count,
                    COUNT(*) FILTER (WHERE status = 'failed') AS failed_count,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL) AS p50_ms,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL) AS p95_ms
                FROM jobs
                GROUP BY type
                ORDER BY type
                """,
                {"since": window_start},
            )
            job_type_rows = cur.fetchall()

            generations_by_type_total: dict[str, int] = {
                "melody": melody_total,
                "beat": 0,
                "fill": 0,
                "stem_separation": 0,
                "text_to_audio": 0,
                "audio_to_midi": 0,
            }
            generations_by_type_window: dict[str, int] = {
                "melody": melody_in_window,
                "beat": 0,
                "fill": 0,
                "stem_separation": 0,
                "text_to_audio": 0,
                "audio_to_midi": 0,
            }
            jobs_by_type: dict[str, dict[str, Any]] = {}
            for row in job_type_rows:
                job_type = str(row[0])
                total_c = int(row[1])
                win_c = int(row[2])
                succ_c = int(row[3])
                fail_c = int(row[4])
                terminal = succ_c + fail_c
                generations_by_type_total[job_type] = total_c
                generations_by_type_window[job_type] = win_c
                jobs_by_type[job_type] = {
                    "total": total_c,
                    "in_window": win_c,
                    "succeeded": succ_c,
                    "failed": fail_c,
                    "success_rate_pct": (
                        round((succ_c / terminal) * 100.0, 2) if terminal > 0 else None
                    ),
                    "latency_p50_ms": _round_or_none(row[5], 1),
                    "latency_p95_ms": _round_or_none(row[6], 1),
                }

            # 4. Overall job latency & success rate
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_jobs,
                    COUNT(*) FILTER (WHERE status = 'queued') AS queued_jobs,
                    COUNT(*) FILTER (WHERE status = 'running') AS running_jobs,
                    COUNT(*) FILTER (WHERE status = 'succeeded') AS succeeded_jobs,
                    COUNT(*) FILTER (WHERE status = 'failed') AS failed_jobs,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL) AS p50_ms,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL) AS p95_ms
                FROM jobs
                """
            )
            jobs_row = cur.fetchone()
            total_jobs = int(jobs_row[0])
            queued_jobs = int(jobs_row[1])
            running_jobs = int(jobs_row[2])
            succeeded_jobs = int(jobs_row[3])
            failed_jobs = int(jobs_row[4])
            terminal_jobs = succeeded_jobs + failed_jobs
            job_success_rate_pct = (
                round((succeeded_jobs / terminal_jobs) * 100.0, 2) if terminal_jobs > 0 else None
            )

            # 4b. AI Studio synchronous generations telemetry (ai_generations table)
            cur.execute(
                """
                SELECT
                    kind,
                    COUNT(*) AS total_count,
                    COUNT(*) FILTER (WHERE created_at >= %(since)s) AS window_count,
                    COUNT(*) FILTER (WHERE valid IS TRUE) AS valid_count,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms,
                    COALESCE(SUM(cost_estimate), 0.0) AS total_cost_usd
                FROM ai_generations
                GROUP BY kind
                ORDER BY kind
                """,
                {"since": window_start},
            )
            ai_gen_by_kind: dict[str, dict[str, Any]] = {}
            ai_gen_cost_total = 0.0
            for row in cur.fetchall():
                kind = str(row[0])
                total_c = int(row[1])
                win_c = int(row[2])
                valid_c = int(row[3])
                cost_c = float(row[6])
                ai_gen_cost_total += cost_c
                if kind in ("beat", "fill"):
                    generations_by_type_total[kind] = total_c
                    generations_by_type_window[kind] = win_c
                ai_gen_by_kind[kind] = {
                    "total": total_c,
                    "in_window": win_c,
                    "valid": valid_c,
                    "validity_rate_pct": round((valid_c / total_c) * 100.0, 2)
                    if total_c > 0
                    else None,
                    "latency_p50_ms": _round_or_none(row[4], 1),
                    "latency_p95_ms": _round_or_none(row[5], 1),
                    "cost_usd": round(cost_c, 6),
                }

            # 5. Monthly & windowed AI/GPU cost
            cur.execute(
                """
                SELECT
                    COALESCE(SUM(cost_estimate), 0.0) AS total_cost_usd,
                    COALESCE(SUM(cost_estimate) FILTER (WHERE created_at >= %(month_start)s), 0.0)
                        AS mtd_cost_usd,
                    COALESCE(SUM(cost_estimate) FILTER (WHERE created_at >= %(window_start)s), 0.0)
                        AS window_cost_usd
                FROM jobs
                """,
                {"month_start": month_start, "window_start": window_start},
            )
            cost_row = cur.fetchone()

    return {
        "generated_at": ref_now.isoformat(),
        "window_days": days,
        "window_start": window_start.isoformat(),
        "month_start": month_start.isoformat(),
        "users": {
            "registered": registered_users,
            "active_7d": active_users_7d,
            "active_in_window": active_users_window,
        },
        "projects": {
            "total": projects_total,
            "created_in_window": projects_in_window,
            "tracks_total": tracks_total,
            "clips_total": clips_total,
        },
        "generations": {
            "total_by_type": generations_by_type_total,
            "in_window_by_type": generations_by_type_window,
            "ai_studio_by_kind": ai_gen_by_kind,
            "ai_studio_cost_usd": round(ai_gen_cost_total, 6),
        },
        "jobs": {
            "total": total_jobs,
            "queued": queued_jobs,
            "running": running_jobs,
            "succeeded": succeeded_jobs,
            "failed": failed_jobs,
            "success_rate_pct": job_success_rate_pct,
            "latency_p50_ms": _round_or_none(jobs_row[5], 1),
            "latency_p95_ms": _round_or_none(jobs_row[6], 1),
            "by_type": jobs_by_type,
        },
        "cost_usd": {
            "month_to_date": round(float(cost_row[1]), 4),
            "in_window": round(float(cost_row[2]), 4),
            "all_time": round(float(cost_row[0]), 4),
        },
    }


def _fmt_opt(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "N/A"
    return f"{value}{suffix}"


def format_report(metrics: dict[str, Any]) -> str:
    """Format collected metrics as a human-readable plain-text report."""
    days = metrics["window_days"]
    users = metrics["users"]
    projects = metrics["projects"]
    gen_total = metrics["generations"]["total_by_type"]
    gen_win = metrics["generations"]["in_window_by_type"]
    jobs = metrics["jobs"]
    cost = metrics["cost_usd"]

    lines = [
        f"Musico Metrics Report (generated {metrics['generated_at']}, window={days}d)",
        "=" * 72,
        "Users:",
        f"  Registered users        : {users['registered']}",
        f"  Active users (7d)       : {users['active_7d']}",
        f"  Active users ({days}d)     : {users['active_in_window']}",
        "",
        "Projects & Timeline:",
        f"  Projects total          : {projects['total']}",
        f"  Projects created ({days}d) : {projects['created_in_window']}",
        f"  Tracks / Clips total    : {projects['tracks_total']} / {projects['clips_total']}",
        "",
        "AI Generations by Type (total / in window):",
    ]
    for gen_type in sorted(gen_total.keys()):
        lines.append(f"  {gen_type:<23} : {gen_total[gen_type]} / {gen_win.get(gen_type, 0)}")

    lines.extend(
        [
            "",
            "Background Jobs:",
            f"  Total / Succeeded / Failed : "
            f"{jobs['total']} / {jobs['succeeded']} / {jobs['failed']}"
            f" (queued={jobs['queued']}, running={jobs['running']})",
            f"  Job success rate           : {_fmt_opt(jobs['success_rate_pct'], '%')}",
            f"  Job latency p50 / p95      : {_fmt_opt(jobs['latency_p50_ms'], ' ms')} / "
            f"{_fmt_opt(jobs['latency_p95_ms'], ' ms')}",
            "",
            "Estimated AI / GPU Cost (USD):",
            f"  Month-to-date (UTC)        : ${cost['month_to_date']:.4f}",
            f"  Last {days}d                  : ${cost['in_window']:.4f}",
            f"  All-time                   : ${cost['all_time']:.4f}",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Query Musico Postgres for real user, project, AI job, and cost metrics.",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="Postgres connection URL (defaults to DATABASE_URL env var).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Trailing reporting window in days (default: 30).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output machine-readable JSON instead of plain text.",
    )
    args = parser.parse_args(argv)

    if not args.database_url:
        print(
            "Error: DATABASE_URL environment variable or --database-url is required.",
            file=sys.stderr,
        )
        return 2

    metrics = collect_metrics(args.database_url, days=args.days)
    if args.as_json:
        print(json.dumps(metrics, indent=2))
    else:
        print(format_report(metrics))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
