import io
import uuid
import wave
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from musico_api.config import Settings
from musico_api.db import reset_engine
from musico_api.main import create_app
from musico_worker.config import WorkerSettings
from musico_worker.main import poll_once
from musico_worker.providers import StemSeparationResult, synthesize_sine_wav


class FailingStemProvider:
    name = "mock-failing-demucs"

    def separate(
        self,
        *,
        source_audio: bytes,
        duration_s: float,
        model: str,
    ) -> StemSeparationResult:
        del source_audio, duration_s, model
        raise RuntimeError("Simulated GPU provider timeout")


def test_upload_validation_enforces_mime_size_and_duration(
    test_database_url: str,
    clean_db: Engine,
    jwt_factory,
    tmp_path: Path,
) -> None:
    del clean_db
    reset_engine()
    settings = Settings(
        app_env="test",
        database_url=test_database_url,
        db_rls_role="authenticated",
        supabase_jwt_secret="musico-phase1-test-jwt-secret-32bytes!",
        supabase_jwt_audience="authenticated",
        local_storage_dir=str(tmp_path / "storage"),
    )
    app = create_app(settings=settings)
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='u@example.com')}"}

    with TestClient(app) as client:
        # 1. Fake WAV (actually plain text) -> rejected with 415.
        bad_mime = client.post(
            "/api/assets/upload",
            files={"file": ("spoofed.wav", b"not actually a wav file!", "audio/wav")},
            headers=headers,
        )
        assert bad_mime.status_code == 415

        # 2. Exceeding 5-minute duration -> rejected with 400.
        # Build tiny WAV header claiming 305s at 100 Hz sample rate (30,500 samples = 61 KB).
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(100)
            wf.writeframes(b"\x00\x00" * 30500)
        too_long = client.post(
            "/api/assets/upload",
            files={"file": ("long.wav", buf.getvalue(), "audio/wav")},
            headers=headers,
        )
        assert too_long.status_code == 400
        assert "exceeds maximum allowed" in too_long.json()["detail"]

        # 3. MusicGen endpoint disabled by default -> 503.
        disabled = client.post(
            "/api/jobs/text-to-audio",
            json={"prompt": "lofi beat", "duration_s": 10},
            headers=headers,
        )
        assert disabled.status_code == 503
        assert "CC-BY-NC 4.0" in disabled.json()["detail"]

    reset_engine()


def test_30s_clip_separates_into_4_stems_and_handles_failure_retry_and_rls(
    test_database_url: str,
    clean_db: Engine,
    jwt_factory,
    tmp_path: Path,
) -> None:
    reset_engine()
    storage_dir = str(tmp_path / "storage")
    api_settings = Settings(
        app_env="test",
        database_url=test_database_url,
        db_rls_role="authenticated",
        supabase_jwt_secret="musico-phase1-test-jwt-secret-32bytes!",
        supabase_jwt_audience="authenticated",
        local_storage_dir=storage_dir,
        daily_generation_limit=10,
    )
    worker_settings = WorkerSettings(
        database_url=test_database_url,
        local_storage_dir=storage_dir,
        stem_provider="mock",
        enable_paid_gpu=False,
    )
    app = create_app(settings=api_settings)

    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='a@example.com')}"}
    headers_b = {"Authorization": f"Bearer {jwt_factory(user_b, email='b@example.com')}"}

    with TestClient(app) as client:
        # Create project for User A.
        proj = client.post(
            "/api/projects",
            json={"title": "30s Stem Test", "bpm": 120, "key": "A minor", "time_signature": "4/4"},
            headers=headers_a,
        ).json()

        # Upload real 30.0-second WAV clip.
        wav_30s = synthesize_sine_wav(30.0, frequency_hz=220.0, sample_rate=8000)
        up = client.post(
            "/api/assets/upload",
            files={"file": ("clip30s.wav", wav_30s, "audio/wav")},
            data={"project_id": proj["id"]},
            headers=headers_a,
        )
        assert up.status_code == 201
        asset = up.json()
        assert asset["type"] == "audio/wav"
        assert asset["duration_s"] == 30.0

        # Enqueue stem separation job.
        job_resp = client.post(
            "/api/jobs/stems",
            json={"asset_id": asset["id"], "project_id": proj["id"]},
            headers=headers_a,
        )
        assert job_resp.status_code == 202
        job_id = job_resp.json()["id"]
        assert job_resp.json()["status"] == "queued"

        # First worker run simulates a failure -> verifies error, latency_ms, cost_estimate logged.
        did_work = poll_once(worker_settings, stem_provider_override=FailingStemProvider())
        assert did_work is True

        failed = client.get(f"/api/jobs/{job_id}", headers=headers_a).json()
        assert failed["status"] == "failed"
        assert "Simulated GPU provider timeout" in failed["error"]
        assert isinstance(failed["latency_ms"], int) and failed["latency_ms"] >= 1
        assert failed["cost_estimate"] == 0.0

        # User B cannot view or retry User A's job or download User A's asset.
        assert client.get(f"/api/jobs/{job_id}", headers=headers_b).status_code == 404
        assert client.post(f"/api/jobs/{job_id}/retry", headers=headers_b).status_code == 404
        assert (
            client.get(f"/api/assets/{asset['id']}/download", headers=headers_b).status_code == 404
        )

        # User A retries the failed job -> status returns to queued.
        retried = client.post(f"/api/jobs/{job_id}/retry", headers=headers_a)
        assert retried.status_code == 200
        assert retried.json()["status"] == "queued"
        assert retried.json()["error"] is None

        # Second worker run uses MockDemucsProvider -> produces 4 playable 30s stems.
        did_work_retry = poll_once(worker_settings)
        assert did_work_retry is True

        # Queue is now empty.
        assert poll_once(worker_settings) is False

        done = client.get(f"/api/jobs/{job_id}", headers=headers_a).json()
        assert done["status"] == "succeeded"
        assert done["provider"] == "mock-demucs"
        assert isinstance(done["latency_ms"], int) and done["latency_ms"] >= 1
        assert done["cost_estimate"] == 0.0
        stems = done["output"]["stems"]
        assert [s["name"] for s in stems] == ["vocals", "drums", "bass", "other"]

        # Verify each stem downloads as a valid 30s WAV file.
        for stem in stems:
            dl = client.get(stem["download_url"], headers=headers_a)
            assert dl.status_code == 200
            assert dl.content[:4] == b"RIFF" and dl.content[8:12] == b"WAVE"
            with wave.open(io.BytesIO(dl.content), "rb") as wf:
                assert round(wf.getnframes() / float(wf.getframerate()), 1) == 30.0

    # Verify DB-level RLS isolates assets and jobs for User B (sees 0 rows).
    with clean_db.begin() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true)"),
            {"uid": str(user_b)},
        )
        assert conn.scalar(text("SELECT COUNT(*) FROM assets")) == 0
        assert conn.scalar(text("SELECT COUNT(*) FROM jobs")) == 0

    reset_engine()
