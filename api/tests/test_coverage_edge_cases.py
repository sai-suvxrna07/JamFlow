import json
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from musico_api.config import Settings
from musico_api.db import reset_engine
from musico_api.main import create_app
from musico_api.providers.base import ChordRequest, MelodyRequest
from musico_api.providers.chords import Music21ChordProvider
from musico_api.providers.melody import (
    GeminiMelodyProvider,
    OpenAIMelodyProvider,
    select_melody_provider,
)
from musico_api.providers.midi_utils import extract_json_payload
from musico_api.storage import (
    MAX_UPLOAD_BYTES,
    StorageService,
    sniff_audio_mime,
    validate_uploaded_audio,
)


def test_storage_mime_sniffing_limits_and_path_traversal(tmp_path: Path) -> None:
    assert sniff_audio_mime(b"ID3" + b"\x00" * 16) == "audio/mpeg"
    assert sniff_audio_mime(b"\xff\xfb" + b"\x00" * 16) == "audio/mpeg"
    assert sniff_audio_mime(b"OggS" + b"\x00" * 16) == "audio/ogg"
    assert sniff_audio_mime(b"fLaC" + b"\x00" * 16) == "audio/flac"
    assert sniff_audio_mime(b"\x00\x00\x00\x20ftypM4A " + b"\x00" * 8) == "audio/mp4"
    assert sniff_audio_mime(b"short") is None

    mp3 = validate_uploaded_audio(b"ID3" + b"\x00" * 32000, declared_duration_s=12.5)
    assert mp3.mime_type == "audio/mpeg"
    assert mp3.duration_s == 12.5

    mp3_fallback_dur = validate_uploaded_audio(b"ID3" + b"\x00" * 32000)
    assert mp3_fallback_dur.duration_s > 0

    with pytest.raises(HTTPException) as empty_exc:
        validate_uploaded_audio(b"")
    assert empty_exc.value.status_code == 400

    with pytest.raises(HTTPException) as big_exc:
        validate_uploaded_audio(b"ID3" + b"\x00" * MAX_UPLOAD_BYTES)
    assert big_exc.value.status_code == 413

    svc = StorageService(Settings(local_storage_dir=str(tmp_path)))
    with pytest.raises(ValueError, match="traversal"):
        svc._resolve_local_path("../../etc/passwd")


def test_openai_and_gemini_melody_and_chord_adapters_with_mocked_http() -> None:
    sample_notes = {
        "notes": [
            {"pitch": 60, "start": 0.0, "duration": 1.0, "velocity": 0.8},
            {"pitch": 64, "start": 1.0, "duration": 1.0, "velocity": 0.85},
        ]
    }
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": json.dumps(sample_notes)}}],
    }

    with patch("httpx.Client.post", return_value=mock_resp):
        oa_cfg = Settings(llm_provider="openai", openai_api_key="sk-test")
        oa_provider = select_melody_provider(oa_cfg)
        assert isinstance(oa_provider, OpenAIMelodyProvider)
        raw = oa_provider.generate_raw_json(MelodyRequest(prompt="synth lead"))
        assert extract_json_payload(f"```json\n{raw}\n```")["notes"][0]["pitch"] == 60

    gemini_resp = MagicMock()
    gemini_resp.raise_for_status.return_value = None
    gemini_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": json.dumps(sample_notes)}]}}],
    }
    with patch("httpx.Client.post", return_value=gemini_resp):
        gm_cfg = Settings(llm_provider="gemini", gemini_api_key="gm-test")
        gm_provider = select_melody_provider(gm_cfg)
        assert isinstance(gm_provider, GeminiMelodyProvider)
        raw_gm = gm_provider.generate_raw_json(MelodyRequest(prompt="piano hook"))
        assert json.loads(raw_gm)["notes"][1]["pitch"] == 64

    chord_resp = MagicMock()
    chord_resp.raise_for_status.return_value = None
    chord_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "numerals": ["I", "iii", "IV", "V"],
                            "explanation": "Smooth mediant step into subdominant.",
                        }
                    )
                }
            }
        ]
    }
    with patch("httpx.Client.post", return_value=chord_resp):
        chord_provider = Music21ChordProvider(
            settings=Settings(llm_provider="openai", openai_api_key="sk-test")
        )
        res = chord_provider.suggest_chords(
            ChordRequest(key="C major", mood="uplifting", bars=4, vary_with_llm=True)
        )
        assert res.llm_used is True
        assert res.provider == "music21+llm"
        assert res.variation_chords is not None and len(res.variation_chords) == 4


def test_jobs_list_conflict_and_enabled_musicgen_endpoint(
    test_database_url: str,
    clean_db: Engine,
    jwt_factory,
) -> None:
    del clean_db
    reset_engine()
    settings = Settings(
        app_env="test",
        database_url=test_database_url,
        db_rls_role="authenticated",
        supabase_jwt_secret="musico-phase1-test-jwt-secret-32bytes!",
        supabase_jwt_audience="authenticated",
        enable_musicgen=True,
        daily_generation_limit=5,
    )
    app = create_app(settings=settings)
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='mg@example.com')}"}

    with TestClient(app) as client:
        created = client.post(
            "/api/jobs/text-to-audio",
            json={"prompt": "ambient pad", "duration_s": 8},
            headers=headers,
        )
        assert created.status_code == 202
        job = created.json()
        assert job["type"] == "text_to_audio"
        assert job["input"]["license"] == "CC-BY-NC-4.0 (non-commercial only)"

        listed = client.get("/api/jobs", headers=headers)
        assert listed.status_code == 200
        assert len(listed.json()) == 1

        # Cannot retry a queued job -> 409 Conflict.
        conflict = client.post(f"/api/jobs/{job['id']}/retry", headers=headers)
        assert conflict.status_code == 409

    reset_engine()
