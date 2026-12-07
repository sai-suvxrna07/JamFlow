import io
import uuid
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from musico_api.config import Settings
from musico_api.db import reset_engine
from musico_api.main import create_app
from musico_api.providers.music_audio import MusicAudioRequest, build_lyria_music_prompt
from musico_api.providers.transcription import TranscriptionResult
from musico_api.storage import sniff_audio_mime, validate_uploaded_audio


def _tiny_wav(seconds: float = 0.25, rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    frames = int(seconds * rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


def test_sniff_supports_webm_mediarecorder_header() -> None:
    webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 32
    assert sniff_audio_mime(webm) == "audio/webm"
    validated = validate_uploaded_audio(webm, declared_duration_s=3.5)
    assert validated.mime_type == "audio/webm"
    assert validated.extension == ".webm"
    assert validated.duration_s == 3.5


def test_lyria_prompt_includes_custom_lyrics_when_not_instrumental() -> None:
    req = MusicAudioRequest(
        prompt="late night R&B",
        genre="rnb",
        key="A minor",
        bpm=84,
        bars=4,
        song_bars=32,
        instrumental=False,
        lyrics="Stay up with me until the morning light",
    )
    prompt = build_lyria_music_prompt(req)
    assert "Stay up with me until the morning light" in prompt
    assert "Instrumental only" not in prompt


def test_project_lyrics_roundtrip_and_vocal_upload(
    test_database_url: str,
    clean_db,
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
        openai_api_key=None,
        rate_limit_enabled=False,
    )
    app = create_app(settings=settings)
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='vocals@example.com')}"}

    with TestClient(app) as client:
        created = client.post(
            "/api/projects",
            headers=headers,
            json={"title": "Vocals Demo", "bpm": 110, "key": "C major", "time_signature": "4/4"},
        )
        assert created.status_code == 201
        project_id = created.json()["id"]

        patched = client.patch(
            f"/api/projects/{project_id}",
            headers=headers,
            json={"lyrics": "  verse one forever  "},
        )
        assert patched.status_code == 200
        assert patched.json()["lyrics"] == "verse one forever"

        timeline = client.put(
            f"/api/projects/{project_id}/timeline",
            headers=headers,
            json={"lyrics": "chorus lines", "tracks": []},
        )
        assert timeline.status_code == 200
        assert timeline.json()["project"]["lyrics"] == "chorus lines"

        upload = client.post(
            "/api/assets/upload",
            headers=headers,
            data={"project_id": project_id, "source": "vocal", "duration_s": "1.0"},
            files={"file": ("take.wav", _tiny_wav(), "audio/wav")},
        )
        assert upload.status_code == 201, upload.text
        body = upload.json()
        assert body["source"] == "vocal"
        assert "/vocals/" in body["storage_path"]
        assert body["metadata_json"]["kind"] == "vocal_take"

        unavailable = client.post(
            "/api/ai/transcribe",
            headers=headers,
            json={"asset_id": body["id"], "project_id": project_id},
        )
        assert unavailable.status_code == 503
        assert "OPENAI_API_KEY" in unavailable.json()["detail"]

    reset_engine()


def test_transcribe_uses_provider_when_configured(
    test_database_url: str,
    clean_db,
    jwt_factory,
    tmp_path: Path,
    monkeypatch,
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
        openai_api_key="sk-test-transcription-key",
        daily_generation_limit=5,
        rate_limit_enabled=False,
    )
    app = create_app(settings=settings)
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='tx@example.com')}"}

    class StubProvider:
        name = "openai-whisper"

        def transcribe(self, **kwargs):
            del kwargs
            return TranscriptionResult(
                text="hello from the booth",
                language="en",
                provider=self.name,
                model="whisper-1",
                latency_ms=12,
                cost_estimate=0.001,
                duration_s=1.0,
            )

    monkeypatch.setattr(
        "musico_api.routers.ai.select_transcription_provider",
        lambda _cfg: StubProvider(),
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/projects",
            headers=headers,
            json={"title": "TX", "bpm": 120, "key": "C major", "time_signature": "4/4"},
        )
        project_id = created.json()["id"]
        upload = client.post(
            "/api/assets/upload",
            headers=headers,
            data={"project_id": project_id, "source": "vocal", "duration_s": "1.0"},
            files={"file": ("take.wav", _tiny_wav(), "audio/wav")},
        )
        assert upload.status_code == 201
        asset_id = upload.json()["id"]

        tx = client.post(
            "/api/ai/transcribe",
            headers=headers,
            json={"asset_id": asset_id, "project_id": project_id},
        )
        assert tx.status_code == 200, tx.text
        payload = tx.json()
        assert payload["text"] == "hello from the booth"
        assert payload["provider"] == "openai-whisper"
        assert payload["quota"]["used"] == 1

    reset_engine()


def test_beat_request_with_lyrics_sets_non_instrumental() -> None:
    from musico_api.schemas import BeatGenerateRequest

    req = BeatGenerateRequest(
        prompt="dreamy chorus",
        lyrics="sing this line",
        instrumental=True,
    )
    assert req.instrumental is False
    assert req.lyrics == "sing this line"


def test_transcription_helpers_without_key() -> None:
    from musico_api.config import Settings
    from musico_api.providers.transcription import (
        describe_transcription_error,
        select_transcription_provider,
    )

    assert select_transcription_provider(Settings(openai_api_key=None)) is None
    assert "timed out" in describe_transcription_error(
        __import__("httpx").TimeoutException("boom")
    )
