from __future__ import annotations

import json
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from musico_api.providers.beat_fill import BeatFillRequest, BeatFillService
from musico_api.providers.context import ProjectContextAnalyzer
from musico_worker.config import WorkerSettings
from musico_worker.main import poll_once
from musico_worker.providers import synthesize_sine_wav


def test_project_context_analyzer_extracts_key_chords_density_and_roles() -> None:
    analyzer = ProjectContextAnalyzer()
    ctx = analyzer.analyze(
        key="A minor",
        bpm=120,
        time_signature="4/4",
        channels=[
            {
                "id": "ch-chords",
                "name": "Rhodes Chords",
                "kind": "fm_synth",
                "instrument_json": {"rootNote": 60},
            }
        ],
        patterns=[
            {
                "id": "pat-1",
                "name": "Chords",
                "length_beats": 8.0,
                "step_count": 32,
                "channel_data": {
                    "ch-chords": {
                        "steps": [],
                        "notes": [
                            {"pitch": 57, "start": 0.0, "duration": 3.5, "velocity": 0.8},
                            {"pitch": 60, "start": 0.0, "duration": 3.5, "velocity": 0.8},
                            {"pitch": 64, "start": 0.0, "duration": 3.5, "velocity": 0.8},
                            {"pitch": 53, "start": 4.0, "duration": 3.5, "velocity": 0.8},
                            {"pitch": 57, "start": 4.0, "duration": 3.5, "velocity": 0.8},
                            {"pitch": 60, "start": 4.0, "duration": 3.5, "velocity": 0.8},
                        ],
                    }
                },
            }
        ],
        bar_start=0,
        bar_end=2,
    )
    assert ctx.key == "A minor"
    assert len(ctx.bar_chords) == 2
    assert ctx.bar_chords[0].symbol.startswith("A")
    assert ctx.bar_chords[1].symbol.startswith("F")
    assert "chords" in ctx.existing_roles
    assert ctx.total_notes_analyzed == 6
    assert ctx.rhythmic_density in ("sparse", "medium", "dense")


def test_beat_fill_service_retries_on_malformed_json_and_locks_scale() -> None:
    class FlakyProvider:
        name = "flaky-llm"

        def __init__(self) -> None:
            self.calls = 0

        def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
            del req
            self.calls += 1
            if self.calls == 1:
                assert retry_feedback is None
                return "{not valid json"
            assert retry_feedback is not None
            return json.dumps(
                {
                    "pattern_name": "Recovered Beat",
                    "swing": 0.1,
                    "parts": [
                        {
                            "role": "bass",
                            "name": "Sub 808",
                            "kind": "synth",
                            "color": "#a78bfa",
                            "instrument_json": {"waveform": "triangle"},
                            "mixer_insert_index": 5,
                            "steps": [],
                            "notes": [
                                # Pitch 61 (C#) should snap to C major scale when scale_lock=True
                                {"pitch": 61, "start": 0.0, "duration": 1.0, "velocity": 0.9},
                                {"pitch": 64, "start": 2.0, "duration": 1.5, "velocity": 0.85},
                            ],
                        }
                    ],
                }
            )

    analyzer = ProjectContextAnalyzer()
    ctx = analyzer.analyze(key="C major", bpm=120, bar_start=0, bar_end=1)
    provider = FlakyProvider()
    service = BeatFillService(provider, max_attempts=3)

    res = service.generate(
        BeatFillRequest(
            mode="beat",
            prompt="punchy bass",
            genre="trap",
            key="C major",
            bpm=120,
            bars=1,
            time_signature="4/4",
            scale_lock=True,
            target_roles=["bass"],
            context=ctx,
        )
    )
    assert res.attempts == 2
    assert res.provider == "flaky-llm"
    assert res.cost_estimate > 0.0
    pitches = [n["pitch"] for n in res.parts[0]["notes"]]
    for p in pitches:
        assert (p % 12) in ctx.scale_pitch_classes


def test_beat_and_fill_endpoints_log_telemetry_and_enforce_quota(
    api_client: TestClient,
    db_engine: Engine,
    jwt_factory,
) -> None:
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='producer@musico.dev')}"}

    proj_resp = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "AI Studio Project", "bpm": 124, "key": "A minor", "time_signature": "4/4"},
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    # 1. Beat Maker endpoint
    beat_resp = api_client.post(
        "/api/ai/beat",
        headers=headers,
        json={
            "project_id": project_id,
            "prompt": "deep house groove with punchy bass",
            "genre": "house",
            "key": "A minor",
            "bpm": 124,
            "bars": 2,
            "time_signature": "4/4",
            "include_bass": True,
            "include_melody": True,
            "scale_lock": True,
        },
    )
    assert beat_resp.status_code == 200
    beat_data = beat_resp.json()
    assert beat_data["provider"] == "rule-based-fallback"
    assert beat_data["used_fallback"] is True
    assert beat_data["step_count"] == 32
    assert len(beat_data["parts"]) >= 4
    roles = {p["role"] for p in beat_data["parts"]}
    assert {"drums", "bass", "chords", "lead"}.issubset(roles)
    assert beat_data["quota"]["used"] == 1

    # 2. Context Fill endpoint (vertical)
    fill_resp = api_client.post(
        "/api/ai/fill",
        headers=headers,
        json={
            "project_id": project_id,
            "prompt": "add tight drums and warm bass under my chords",
            "genre": "lofi",
            "key": "A minor",
            "bpm": 124,
            "time_signature": "4/4",
            "fill_mode": "vertical",
            "bar_start": 0,
            "bar_end": 2,
            "target_roles": ["drums", "bass"],
            "scale_lock": True,
            "channels": [
                {"id": "c1", "name": "Piano Chords", "kind": "fm_synth", "instrument_json": {}}
            ],
            "patterns": [
                {
                    "id": "p1",
                    "name": "Chords",
                    "length_beats": 8.0,
                    "step_count": 32,
                    "channel_data": {
                        "c1": {
                            "steps": [],
                            "notes": [
                                {"pitch": 57, "start": 0.0, "duration": 4.0, "velocity": 0.8},
                                {"pitch": 60, "start": 0.0, "duration": 4.0, "velocity": 0.8},
                                {"pitch": 64, "start": 0.0, "duration": 4.0, "velocity": 0.8},
                            ],
                        }
                    },
                }
            ],
        },
    )
    assert fill_resp.status_code == 200
    fill_data = fill_resp.json()
    assert fill_data["fill_mode"] == "vertical"
    assert "chords" in fill_data["context"]["existing_roles"]
    assert fill_data["quota"]["used"] == 2

    # Verify telemetry rows exist in ai_generations
    with db_engine.connect() as conn:
        rows = conn.execute(
            text("SELECT kind, provider, valid FROM ai_generations ORDER BY created_at ASC")
        ).all()
    assert rows == [
        ("beat", "rule-based-fallback", True),
        ("fill", "rule-based-fallback", True),
    ]

    # 3. Quota enforcement (exhaust daily_generation_limit -> 429)
    api_client.app.state.settings.daily_generation_limit = 2
    over_quota = api_client.post(
        "/api/ai/beat",
        headers=headers,
        json={
            "prompt": "another trap beat",
            "genre": "trap",
            "key": "A minor",
            "bpm": 140,
            "bars": 1,
        },
    )
    assert over_quota.status_code == 429


def test_ai_generations_rls_isolation_db_level(
    api_client: TestClient,
    db_engine: Engine,
    jwt_factory,
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='a@musico.dev')}"}
    headers_b = {"Authorization": f"Bearer {jwt_factory(user_b, email='b@musico.dev')}"}

    assert (
        api_client.post(
            "/api/ai/beat",
            headers=headers_a,
            json={"prompt": "user a beat", "genre": "trap", "key": "C minor", "bpm": 140},
        ).status_code
        == 200
    )
    assert (
        api_client.post(
            "/api/ai/beat",
            headers=headers_b,
            json={"prompt": "user b beat", "genre": "house", "key": "F minor", "bpm": 124},
        ).status_code
        == 200
    )

    with db_engine.connect() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true)"),
            {"uid": str(user_a)},
        )
        visible_owners = conn.scalars(text("SELECT owner_id FROM ai_generations")).all()
        assert visible_owners == [user_a]


def test_audio_to_midi_job_and_worker_roundtrip(
    api_client: TestClient,
    db_engine: Engine,
    test_database_url: str,
    jwt_factory,
    tmp_path,
) -> None:
    del db_engine
    api_client.app.state.settings.local_storage_dir = str(tmp_path)
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='a2m@musico.dev')}"}

    wav_bytes = synthesize_sine_wav(2.0, frequency_hz=440.0)
    upload = api_client.post(
        "/api/assets/upload",
        headers=headers,
        files={"file": ("melody.wav", wav_bytes, "audio/wav")},
    )
    assert upload.status_code == 201
    asset_id = upload.json()["id"]

    job_resp = api_client.post(
        "/api/jobs/audio-to-midi",
        headers=headers,
        json={"asset_id": asset_id, "bpm": 120},
    )
    assert job_resp.status_code == 202
    job_id = job_resp.json()["id"]
    assert job_resp.json()["type"] == "audio_to_midi"
    assert job_resp.json()["status"] == "queued"

    worker_cfg = WorkerSettings(
        database_url=test_database_url,
        local_storage_dir=str(tmp_path),
        audio_to_midi_provider="mock",
    )
    assert poll_once(worker_cfg) is True

    done_resp = api_client.get(f"/api/jobs/{job_id}", headers=headers)
    assert done_resp.status_code == 200
    job_data = done_resp.json()
    assert job_data["status"] == "succeeded"
    assert job_data["provider"] == "mock-basic-pitch"
    assert job_data["output"]["note_count"] >= 4
    assert len(job_data["output"]["notes"]) >= 4
