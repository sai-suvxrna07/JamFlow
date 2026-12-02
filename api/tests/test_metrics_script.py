import importlib.util
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
METRICS_SCRIPT = REPO_ROOT / "scripts" / "metrics.py"


def _load_metrics_module():
    spec = importlib.util.spec_from_file_location("musico_metrics_script", METRICS_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _psycopg_url(db_url: str) -> str:
    return db_url.replace("postgresql+psycopg://", "postgresql://", 1)


def _clean_tables(db_url: str) -> None:
    with psycopg.connect(_psycopg_url(db_url)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "TRUNCATE TABLE ai_generations, jobs, assets, usage_quota, clips, tracks, "
                "projects, profiles RESTART IDENTITY CASCADE"
            )
        conn.commit()


def test_metrics_script_handles_empty_database(
    test_database_url: str,
    clean_db: None,
) -> None:
    _clean_tables(test_database_url)
    metrics_mod = _load_metrics_module()

    result = metrics_mod.collect_metrics(test_database_url, days=30)

    assert result["users"] == {"registered": 0, "active_7d": 0, "active_in_window": 0}
    assert result["projects"] == {
        "total": 0,
        "created_in_window": 0,
        "tracks_total": 0,
        "clips_total": 0,
    }
    assert result["generations"]["total_by_type"] == {
        "melody": 0,
        "beat": 0,
        "fill": 0,
        "stem_separation": 0,
        "text_to_audio": 0,
        "audio_to_midi": 0,
    }
    assert result["jobs"]["total"] == 0
    assert result["jobs"]["success_rate_pct"] is None
    assert result["jobs"]["latency_p50_ms"] is None
    assert result["jobs"]["latency_p95_ms"] is None
    assert result["cost_usd"] == {"month_to_date": 0.0, "in_window": 0.0, "all_time": 0.0}

    report = metrics_mod.format_report(result)
    assert "Job success rate           : N/A" in report
    assert "Job latency p50 / p95      : N/A / N/A" in report


def test_metrics_script_computes_exact_counts_percentiles_and_costs(
    test_database_url: str,
    clean_db: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clean_tables(test_database_url)
    metrics_mod = _load_metrics_module()

    now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    two_days_ago = now - timedelta(days=2)
    ten_days_ago = now - timedelta(days=10)
    forty_five_days_ago = now - timedelta(days=45)

    user_recent = uuid.uuid4()
    user_10d = uuid.uuid4()
    user_old = uuid.uuid4()
    proj_recent = uuid.uuid4()
    proj_old = uuid.uuid4()
    track_id = uuid.uuid4()

    with psycopg.connect(_psycopg_url(test_database_url)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO profiles (id, email, display_name, created_at, updated_at)
                VALUES (%s, 'recent@example.com', 'Recent', %s, %s),
                       (%s, 'mid@example.com', 'Mid', %s, %s),
                       (%s, 'old@example.com', 'Old', %s, %s)
                """,
                (
                    user_recent,
                    two_days_ago,
                    two_days_ago,
                    user_10d,
                    ten_days_ago,
                    ten_days_ago,
                    user_old,
                    forty_five_days_ago,
                    forty_five_days_ago,
                ),
            )
            cur.execute(
                """
                INSERT INTO projects (
                    id, owner_id, title, bpm, key, time_signature, created_at, updated_at
                )
                VALUES (%s, %s, 'Recent Beat', 120, 'C major', '4/4', %s, %s),
                       (%s, %s, 'Archive Song', 98, 'A minor', '4/4', %s, %s)
                """,
                (
                    proj_recent,
                    user_recent,
                    two_days_ago,
                    two_days_ago,
                    proj_old,
                    user_old,
                    forty_five_days_ago,
                    forty_five_days_ago,
                ),
            )
            cur.execute(
                """
                INSERT INTO tracks (
                    id, project_id, kind, name, gain, muted, solo, "order", created_at, updated_at
                )
                VALUES (%s, %s, 'midi', 'Lead', 1.0, false, false, 0, %s, %s)
                """,
                (track_id, proj_recent, two_days_ago, two_days_ago),
            )
            cur.execute(
                """
                INSERT INTO clips (
                    id, track_id, name, start_beat, length_beats, midi_json, created_at, updated_at
                )
                VALUES (%s, %s, 'Clip 1', 0.0, 4.0, '[]'::jsonb, %s, %s)
                """,
                (uuid.uuid4(), track_id, two_days_ago, two_days_ago),
            )
            cur.execute(
                """
                INSERT INTO usage_quota (owner_id, date, generations_used, updated_at)
                VALUES (%s, %s, 4, %s),
                       (%s, %s, 3, %s),
                       (%s, %s, 2, %s)
                """,
                (
                    user_recent,
                    two_days_ago.date(),
                    two_days_ago,
                    user_10d,
                    ten_days_ago.date(),
                    ten_days_ago,
                    user_old,
                    forty_five_days_ago.date(),
                    forty_five_days_ago,
                ),
            )

            # Seed 6 jobs: 4 succeeded, 1 failed (100..500ms latencies), 1 queued (no latency)
            jobs_rows = [
                (
                    uuid.uuid4(),
                    user_recent,
                    proj_recent,
                    "stem_separation",
                    "succeeded",
                    100,
                    0.02,
                    two_days_ago,
                ),
                (
                    uuid.uuid4(),
                    user_recent,
                    proj_recent,
                    "stem_separation",
                    "succeeded",
                    200,
                    0.03,
                    two_days_ago,
                ),
                (
                    uuid.uuid4(),
                    user_10d,
                    None,
                    "stem_separation",
                    "succeeded",
                    300,
                    0.05,
                    ten_days_ago,
                ),
                (
                    uuid.uuid4(),
                    user_10d,
                    None,
                    "text_to_audio",
                    "succeeded",
                    400,
                    0.10,
                    ten_days_ago,
                ),
                (
                    uuid.uuid4(),
                    user_old,
                    proj_old,
                    "stem_separation",
                    "failed",
                    500,
                    0.04,
                    forty_five_days_ago,
                ),
                (
                    uuid.uuid4(),
                    user_recent,
                    proj_recent,
                    "stem_separation",
                    "queued",
                    None,
                    None,
                    two_days_ago,
                ),
            ]
            for job_id, owner_id, proj_id, jtype, status, latency_ms, cost, created_at in jobs_rows:
                cur.execute(
                    """
                    INSERT INTO jobs (
                        id, owner_id, project_id, type, status, input,
                        latency_ms, cost_estimate, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, %s, %s, %s)
                    """,
                    (job_id, owner_id, proj_id, jtype, status, latency_ms, cost, created_at),
                )
        conn.commit()

    result = metrics_mod.collect_metrics(test_database_url, days=30, now=now)

    assert result["users"] == {
        "registered": 3,
        "active_7d": 1,
        "active_in_window": 2,
    }
    assert result["projects"] == {
        "total": 2,
        "created_in_window": 1,
        "tracks_total": 1,
        "clips_total": 1,
    }
    assert result["generations"]["total_by_type"] == {
        "melody": 9,
        "beat": 0,
        "fill": 0,
        "stem_separation": 5,
        "text_to_audio": 1,
        "audio_to_midi": 0,
    }
    assert result["generations"]["in_window_by_type"] == {
        "melody": 7,
        "beat": 0,
        "fill": 0,
        "stem_separation": 4,
        "text_to_audio": 1,
        "audio_to_midi": 0,
    }
    assert result["jobs"]["total"] == 6
    assert result["jobs"]["queued"] == 1
    assert result["jobs"]["succeeded"] == 4
    assert result["jobs"]["failed"] == 1
    assert result["jobs"]["success_rate_pct"] == 80.0
    # Latencies [100, 200, 300, 400, 500] -> p50 = 300.0, p95 = 480.0
    assert result["jobs"]["latency_p50_ms"] == 300.0
    assert result["jobs"]["latency_p95_ms"] == 480.0
    # Dec 2026 MTD jobs: 0.02 + 0.03 + 0.05 + 0.10 = 0.20; all-time = 0.24
    assert result["cost_usd"]["month_to_date"] == 0.2
    assert result["cost_usd"]["in_window"] == 0.2
    assert result["cost_usd"]["all_time"] == 0.24

    # Verify CLI --json execution
    exit_code = metrics_mod.main(["--database-url", test_database_url, "--days", "30", "--json"])
    assert exit_code == 0
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["users"]["registered"] == 3
    assert cli_payload["jobs"]["success_rate_pct"] == 80.0
