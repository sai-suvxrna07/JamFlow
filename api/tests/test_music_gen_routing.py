from __future__ import annotations

import base64
import logging
import socket
import uuid
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.config import Settings
from musico_api.main import create_app
from musico_api.observability import _scrub_sentry_event, redact
from musico_api.providers import music_audio as music_audio_mod
from musico_api.providers import provider_status as provider_status_mod
from musico_api.providers.music_audio import (
    ElevenLabsMusicProvider,
    LyriaMusicProvider,
    MusicAudioRequest,
    MusicSectionCue,
    SunoMusicProvider,
    build_elevenlabs_payload,
    build_lyria_music_prompt,
    build_suno_generate_payload,
    select_music_audio_providers,
    validate_suno_audio_url,
)
from musico_api.providers.provider_status import (
    build_provider_timeout,
    read_bounded_bytes,
    sanitize_error_text,
)
from musico_api.quota import QuotaStatus
from musico_api.routers import ai as ai_router

FAKE_MP3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x10FAKE-STEREO-MP3-PAYLOAD"


def _fake_lyria_key(body: str) -> str:
    # Split provider prefix so static secret scanners ignore fixtures.
    return "AIza" + "Sy" + body


def _fake_elevenlabs_key(body: str) -> str:
    return "sk_" + body


class _StubDB:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        return None

    def scalar(self, *_args: Any, **_kwargs: Any) -> Any:
        return None


def _make_client(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    *,
    quota_limit: int = 20,
    initial_used: int = 0,
) -> tuple[TestClient, _StubDB, dict[str, int]]:
    user_id = uuid.uuid4()
    stub_db = _StubDB()
    quota_state = {"used": initial_used, "limit": quota_limit, "calls": 0}

    def fake_consume_quota(_db: Any, _uid: Any, cfg: Settings) -> QuotaStatus:
        from fastapi import HTTPException, status

        quota_state["calls"] += 1
        limit = quota_state["limit"]
        if quota_state["used"] >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Daily AI generation limit reached.",
            )
        quota_state["used"] += 1
        return QuotaStatus(
            date=date.today(),
            used=quota_state["used"],
            limit=limit,
        )

    monkeypatch.setattr(ai_router, "_consume_quota_durable", fake_consume_quota)

    app = create_app(settings=settings)
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id=user_id, email="producer@musico.app"
    )

    def fake_db():
        yield stub_db

    app.dependency_overrides[get_authed_db] = fake_db
    return TestClient(app), stub_db, quota_state


class _FakeOutboundClient:
    def __init__(
        self,
        *,
        on_post: Any = None,
        on_get: Any = None,
    ) -> None:
        self._on_post = on_post
        self._on_get = on_get

    def __enter__(self) -> _FakeOutboundClient:
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        if self._on_post is None:
            raise AssertionError(f"Unexpected outbound POST to {url}")
        return self._on_post(url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        if self._on_get is None:
            raise AssertionError(f"Unexpected outbound GET to {url}")
        return self._on_get(url, **kwargs)


def _patch_outbound(
    monkeypatch: pytest.MonkeyPatch,
    *,
    on_post: Any = None,
    on_get: Any = None,
) -> None:
    def _factory(*_args: Any, **_kwargs: Any) -> _FakeOutboundClient:
        return _FakeOutboundClient(on_post=on_post, on_get=on_get)

    monkeypatch.setattr(music_audio_mod, "build_provider_client", _factory)
    monkeypatch.setattr(provider_status_mod, "build_provider_client", _factory)


def _fake_lyria_response(
    audio_bytes: bytes = FAKE_MP3_BYTES, text: str = "[Intro]\nStereo groove"
) -> httpx.Response:
    req = httpx.Request(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/models/lyria-3.5:generateContent",
    )
    payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"text": text},
                        {
                            "inlineData": {
                                "mimeType": "audio/mp3",
                                "data": base64.b64encode(audio_bytes).decode("ascii"),
                            }
                        },
                    ]
                }
            }
        ]
    }
    return httpx.Response(200, json=payload, request=req)


def _fake_elevenlabs_response(
    audio_bytes: bytes = FAKE_MP3_BYTES,
    *,
    song_id: str = "el_song_999",
    content_type: str = "audio/mpeg",
) -> httpx.Response:
    req = httpx.Request("POST", "https://api.elevenlabs.io/v1/music?output_format=auto")
    return httpx.Response(
        200,
        content=audio_bytes,
        headers={"content-type": content_type, "song-id": song_id},
        request=req,
    )


def test_select_music_audio_providers_routing_matrix() -> None:
    # No keys/URLs -> empty list (routes to existing LLM / rule-based fallback)
    assert select_music_audio_providers(Settings(music_provider="auto")) == []

    lyria_fixture = _fake_lyria_key("FakeLyriaKey0123456789012345")
    elevenlabs_fixture = _fake_elevenlabs_key("fakeelevenlabskey0123456789012345")
    suno_base = "https://suno-api.example.com"

    # Auto with all three -> Suno primary, then Lyria, then ElevenLabs
    all_three = select_music_audio_providers(
        Settings(
            music_provider="auto",
            suno_api_base_url=suno_base,
            lyria_api_key=lyria_fixture,
            elevenlabs_api_key=elevenlabs_fixture,
        )
    )
    assert [p.name for p in all_three] == [
        "suno:chirp-v3-5",
        "lyria:lyria-3.5",
        "elevenlabs:music_v2_5",
    ]

    # Both legacy keys in auto mode (no Suno) -> Lyria primary, ElevenLabs secondary
    both = select_music_audio_providers(
        Settings(
            music_provider="auto",
            lyria_api_key=lyria_fixture,
            elevenlabs_api_key=elevenlabs_fixture,
        )
    )
    assert [p.name for p in both] == ["lyria:lyria-3.5", "elevenlabs:music_v2_5"]

    # ElevenLabs only
    el_only = select_music_audio_providers(
        Settings(
            music_provider="auto",
            elevenlabs_api_key=elevenlabs_fixture,
        )
    )
    assert [p.name for p in el_only] == ["elevenlabs:music_v2_5"]

    # Explicit disabled overrides configured keys/URLs
    disabled = select_music_audio_providers(
        Settings(
            music_provider="disabled",
            suno_api_base_url=suno_base,
            lyria_api_key=lyria_fixture,
            elevenlabs_api_key=elevenlabs_fixture,
        )
    )
    assert disabled == []

    # Explicit provider without key/URL -> empty (falls back cleanly)
    assert select_music_audio_providers(Settings(music_provider="suno")) == []
    assert select_music_audio_providers(Settings(music_provider="lyria")) == []
    assert select_music_audio_providers(Settings(music_provider="elevenlabs")) == []


def test_beat_routing_absent_keys_uses_existing_fallback_without_music_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called_urls: list[str] = []

    def fail_if_called(url: str, **kwargs: Any) -> httpx.Response:
        called_urls.append(str(url))
        raise AssertionError(f"Unexpected outbound call to {url}")

    _patch_outbound(monkeypatch, on_post=fail_if_called, on_get=fail_if_called)

    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        openai_api_key=None,
        gemini_api_key=None,
        lyria_api_key=None,
        elevenlabs_api_key=None,
    )
    client, _db, quota = _make_client(cfg, monkeypatch)

    resp = client.post(
        "/api/ai/beat",
        json={"prompt": "dark late night trap instrumental", "genre": "trap", "song_bars": 48},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert called_urls == []
    assert body["provider"] == "rule-based-fallback"
    assert body["used_fallback"] is True
    assert body["generated_audio"] is None
    assert len(body["parts"]) >= 3
    assert quota["used"] == 1


def test_beat_routing_lyria_full_song_and_clip_models(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_requests: list[dict[str, Any]] = []

    def fake_post(url: str, **kwargs: Any) -> httpx.Response:
        captured_requests.append(
            {
                "url": str(url),
                "headers": dict(kwargs.get("headers") or {}),
                "params": dict(kwargs.get("params") or {}),
                "json": kwargs.get("json"),
            }
        )
        return _fake_lyria_response()

    _patch_outbound(monkeypatch, on_post=fake_post)

    lyria_secret = _fake_lyria_key("SecretLyriaKey9876543210abcdef")
    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        lyria_api_key=lyria_secret,
        lyria_model="lyria-3.5",
        lyria_clip_model="lyria-3-clip-preview",
    )
    client, stub_db, quota = _make_client(cfg, monkeypatch)

    # 1) Full song structure (48 bars) -> lyria-3.5 ($0.08)
    full_resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "moody R&B instrumental with lush chords and beat switch",
            "genre": "rnb",
            "song_bars": 48,
        },
    )
    assert full_resp.status_code == 200
    full_body = full_resp.json()
    assert full_body["provider"] == "lyria:lyria-3.5"
    assert full_body["model"] == "lyria-3.5"
    assert full_body["used_fallback"] is False
    assert full_body["cost_estimate"] == pytest.approx(0.08)
    audio = full_body["generated_audio"]
    assert audio is not None
    assert base64.b64decode(audio["audio_base64"]) == FAKE_MP3_BYTES
    assert audio["mime_type"] == "audio/mpeg"
    assert audio["channels"] == 2
    assert audio["sample_rate_hz"] == 44100
    assert audio["structure_notes"] == "[Intro]\nStereo groove"
    assert len(full_body["arrangement_sections"]) >= 5
    assert len(full_body["parts"]) >= 3
    assert lyria_secret not in full_resp.text

    # Verify request sent key ONLY in x-goog-api-key header (never in URL params)
    req0 = captured_requests[0]
    assert req0["url"].endswith("/models/lyria-3.5:generateContent")
    assert "key=" not in req0["url"]
    assert req0["params"] == {}
    assert req0["headers"]["x-goog-api-key"] == lyria_secret
    assert req0["json"]["generationConfig"]["responseModalities"] == ["AUDIO", "TEXT"]
    prompt_text = req0["json"]["contents"][0]["parts"][0]["text"]
    assert "Instrumental only" in prompt_text
    assert "[Intro]" in prompt_text and "[Outro]" in prompt_text

    # 2) Short loop (4 bars) -> lyria-3-clip-preview ($0.04)
    loop_resp = client.post(
        "/api/ai/beat",
        json={"prompt": "bouncy boom bap drum loop", "genre": "boom_bap", "song_bars": 4},
    )
    assert loop_resp.status_code == 200
    loop_body = loop_resp.json()
    assert loop_body["provider"] == "lyria:lyria-3-clip-preview"
    assert loop_body["model"] == "lyria-3-clip-preview"
    assert loop_body["cost_estimate"] == pytest.approx(0.04)
    assert captured_requests[1]["url"].endswith("/models/lyria-3-clip-preview:generateContent")

    # Verify quota deducted once per generation & telemetry recorded
    assert quota["used"] == 2
    assert len(stub_db.added) == 2
    assert stub_db.added[0].provider == "lyria:lyria-3.5"
    assert stub_db.added[0].metadata_json["audio_generated"] is True


def test_beat_routing_elevenlabs_composition_plan_and_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_requests: list[dict[str, Any]] = []

    def fake_post(url: str, **kwargs: Any) -> httpx.Response:
        captured_requests.append(
            {
                "url": str(url),
                "headers": dict(kwargs.get("headers") or {}),
                "params": dict(kwargs.get("params") or {}),
                "json": kwargs.get("json"),
            }
        )
        return _fake_elevenlabs_response()

    _patch_outbound(monkeypatch, on_post=fake_post)

    el_secret = _fake_elevenlabs_key("secret_elevenlabs_key_1234567890abcdef")
    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        lyria_api_key=None,
        elevenlabs_api_key=el_secret,
        elevenlabs_music_model="music_v2_5",
    )
    client, _db, quota = _make_client(cfg, monkeypatch)

    # 1) Full song structure -> composition_plan.chunks[] (mutually exclusive with prompt)
    song_resp = client.post(
        "/api/ai/beat",
        json={"prompt": "deep house club instrumental", "genre": "house", "song_bars": 32},
    )
    assert song_resp.status_code == 200
    song_body = song_resp.json()
    assert song_body["provider"] == "elevenlabs:music_v2_5"
    assert song_body["model"] == "music_v2_5"
    assert song_body["used_fallback"] is False
    audio = song_body["generated_audio"]
    assert audio is not None
    assert base64.b64decode(audio["audio_base64"]) == FAKE_MP3_BYTES
    assert audio["sample_rate_hz"] == 48000
    assert audio["channels"] == 2
    assert audio["external_song_id"] == "el_song_999"
    assert el_secret not in song_resp.text

    req0 = captured_requests[0]
    assert req0["url"] == "https://api.elevenlabs.io/v1/music"
    assert req0["params"] == {"output_format": "auto"}
    assert req0["headers"]["xi-api-key"] == el_secret
    assert req0["json"]["model_id"] == "music_v2_5"
    assert "composition_plan" in req0["json"]
    assert "prompt" not in req0["json"]
    assert "force_instrumental" not in req0["json"]
    assert "music_length_ms" not in req0["json"]
    chunks = req0["json"]["composition_plan"]["chunks"]
    assert len(chunks) >= 5
    assert all(3_000 <= c["duration_ms"] <= 120_000 for c in chunks)

    # 2) Short loop (4 bars) -> prompt + music_length_ms + force_instrumental
    loop_resp = client.post(
        "/api/ai/beat",
        json={"prompt": "dusty lofi piano loop", "genre": "lofi", "song_bars": 4},
    )
    assert loop_resp.status_code == 200
    req1 = captured_requests[1]
    assert req1["json"]["model_id"] == "music_v2_5"
    assert "prompt" in req1["json"]
    assert req1["json"]["force_instrumental"] is True
    assert 3_000 <= req1["json"]["music_length_ms"] <= 600_000
    assert "composition_plan" not in req1["json"]
    assert quota["used"] == 2


def test_failover_lyria_to_elevenlabs_and_fallback_to_rule_based(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lyria_secret = _fake_lyria_key("LeakTestLyriaKey1111222233334444")
    el_secret = _fake_elevenlabs_key("leak_test_elevenlabs_key_555566667777")

    # Case A: Lyria fails with 429 -> ElevenLabs succeeds
    def lyria_429_then_elevenlabs_ok(url: str, **kwargs: Any) -> httpx.Response:
        if "generativelanguage.googleapis.com" in str(url):
            req = httpx.Request("POST", str(url))
            return httpx.Response(
                429,
                text=f"rate limit hit for x-goog-api-key: {lyria_secret}",
                request=req,
            )
        return _fake_elevenlabs_response()

    _patch_outbound(monkeypatch, on_post=lyria_429_then_elevenlabs_ok)

    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        lyria_api_key=lyria_secret,
        elevenlabs_api_key=el_secret,
    )
    client, _db, quota = _make_client(cfg, monkeypatch)

    resp = client.post(
        "/api/ai/beat",
        json={"prompt": "synthwave instrumental", "genre": "edm", "song_bars": 32},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "elevenlabs:music_v2_5"
    assert body["used_fallback"] is False
    assert body["generated_audio"] is not None
    assert any("Primary music provider failed" in w for w in body["warnings"])
    assert lyria_secret not in resp.text
    assert el_secret not in resp.text

    # Case B: Both Lyria and ElevenLabs fail -> falls back to rule-based-fallback cleanly
    def both_fail(url: str, **kwargs: Any) -> httpx.Response:
        req = httpx.Request("POST", str(url))
        if "generativelanguage.googleapis.com" in str(url):
            return httpx.Response(503, text=f"upstream err {lyria_secret}", request=req)
        return httpx.Response(401, text=f"unauthorized xi-api-key={el_secret}", request=req)

    _patch_outbound(monkeypatch, on_post=both_fail)

    resp2 = client.post(
        "/api/ai/beat",
        json={"prompt": "dark trap instrumental", "genre": "trap", "song_bars": 32},
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["provider"] == "rule-based-fallback"
    assert body2["used_fallback"] is True
    assert body2["generated_audio"] is None
    assert any("Music audio provider" in w for w in body2["warnings"])
    assert "lyria: HTTP 503" in (body2["fallback_reason"] or "")
    assert "elevenlabs: HTTP 401" in (body2["fallback_reason"] or "")
    assert lyria_secret not in resp2.text
    assert el_secret not in resp2.text
    # Each request consumed quota exactly once (never double-charged on fallback)
    assert quota["used"] == 2
    assert quota["calls"] == 2


def test_ai_status_and_zero_cost_test_endpoints_never_leak_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_calls: list[dict[str, Any]] = []
    post_calls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        get_calls.append({"url": str(url), "headers": dict(kwargs.get("headers") or {})})
        req = httpx.Request("GET", str(url))
        if "generativelanguage.googleapis.com" in str(url):
            return httpx.Response(200, json={"name": "models/lyria-3.5"}, request=req)
        if "api.elevenlabs.io/v1/user" in str(url):
            return httpx.Response(200, json={"subscription": {"tier": "starter"}}, request=req)
        if str(url).endswith("/api/get_limit"):
            return httpx.Response(
                200,
                json={
                    "credits_left": 42,
                    "period": "day",
                    "monthly_limit": 50,
                    "monthly_usage": 8,
                },
                request=req,
            )
        raise AssertionError(f"Unexpected GET {url}")

    def fail_post(url: str, **kwargs: Any) -> httpx.Response:
        post_calls.append(str(url))
        raise AssertionError(f"Paid POST must not be called by /api/ai/test: {url}")

    _patch_outbound(monkeypatch, on_post=fail_post, on_get=fake_get)

    lyria_secret = _fake_lyria_key("StatusSecretLyria0000111122223333")
    el_secret = _fake_elevenlabs_key("status_secret_elevenlabs_444455556666")
    suno_secret = "suno_shared_secret_status_test_001"
    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        openai_api_key=None,
        gemini_api_key=None,
        suno_api_base_url="https://suno-api.example.com",
        suno_api_key=suno_secret,
        lyria_api_key=lyria_secret,
        elevenlabs_api_key=el_secret,
    )
    client, _db, _quota = _make_client(cfg, monkeypatch)

    status_resp = client.get("/api/ai/status")
    assert status_resp.status_code == 200
    status_body = status_resp.json()
    assert status_body["music_provider"] == "auto"
    assert status_body["openai_configured"] is False
    assert status_body["gemini_configured"] is False
    assert status_body["suno_configured"] is True
    assert status_body["lyria_configured"] is True
    assert status_body["elevenlabs_configured"] is True
    assert lyria_secret not in status_resp.text
    assert el_secret not in status_resp.text
    assert suno_secret not in status_resp.text

    by_provider = {p["provider"]: p for p in status_body["providers"]}
    assert set(by_provider.keys()) == {
        "openai",
        "openai_beat",
        "gemini",
        "suno",
        "lyria",
        "elevenlabs",
    }
    assert by_provider["suno"]["model"] == "chirp-v3-5"
    assert by_provider["lyria"]["model"] == "lyria-3.5"
    assert by_provider["elevenlabs"]["model"] == "music_v2_5"

    # Test endpoint calls zero-cost GET checks for music providers and skips unconfigured LLMs
    test_resp = client.post("/api/ai/test", json={"provider": "all"})
    assert test_resp.status_code == 200
    assert post_calls == []
    assert len(get_calls) == 3
    assert lyria_secret not in test_resp.text
    assert el_secret not in test_resp.text
    assert suno_secret not in test_resp.text

    res_by_provider = {r["provider"]: r for r in test_resp.json()["results"]}
    assert res_by_provider["openai"]["configured"] is False
    assert res_by_provider["openai_beat"]["configured"] is False
    assert res_by_provider["gemini"]["configured"] is False
    assert res_by_provider["suno"]["ok"] is True
    assert "42 credits left" in (res_by_provider["suno"]["error"] or "")
    assert res_by_provider["lyria"]["ok"] is True
    assert res_by_provider["elevenlabs"]["ok"] is True
    suno_get = next(c for c in get_calls if c["url"].endswith("/api/get_limit"))
    assert suno_get["headers"].get("Authorization") == f"Bearer {suno_secret}"
    assert suno_get["headers"].get("X-API-Key") == suno_secret


def test_redaction_rules_cover_lyria_and_elevenlabs_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    lyria_key = _fake_lyria_key("TopSecretLyriaKey9999888877776666")
    el_key = _fake_elevenlabs_key("top_secret_elevenlabs_1122334455667788")

    raw = (
        f"Failed calling Lyria x-goog-api-key: {lyria_key} "
        f"and ElevenLabs xi-api-key: {el_key} "
        f"(raw={el_key}, query=?key={lyria_key})"
    )
    cleaned_status = sanitize_error_text(raw)
    assert lyria_key not in cleaned_status
    assert el_key not in cleaned_status

    cleaned_obs = redact(raw)
    assert lyria_key not in cleaned_obs
    assert el_key not in cleaned_obs

    # Sentry header scrubbing covers x-goog-api-key and xi-api-key
    event = {
        "request": {
            "headers": {
                "x-goog-api-key": lyria_key,
                "xi-api-key": el_key,
                "Content-Type": "application/json",
            }
        }
    }
    scrubbed = _scrub_sentry_event(event, {})
    assert scrubbed["request"]["headers"]["x-goog-api-key"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["xi-api-key"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["Content-Type"] == "application/json"

    # Logging never leaks raw keys when sanitized
    with caplog.at_level(logging.WARNING):
        logging.getLogger("test_music_gen_redaction").warning("%s", sanitize_error_text(raw))
    assert lyria_key not in caplog.text
    assert el_key not in caplog.text


def test_response_size_cap_and_timeout_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    # Timeout clamps properly for music generation (1s..90s, connect <= 5s)
    t = build_provider_timeout(999.0, max_timeout_s=90.0)
    assert t.read == 90.0
    assert t.connect == 5.0

    # read_bounded_bytes rejects oversized audio payload and oversized Content-Length
    req = httpx.Request("POST", "https://api.elevenlabs.io/v1/music")
    oversized_body = httpx.Response(200, content=b"x" * 2048, request=req)
    with pytest.raises(RuntimeError, match="exceeded size limit"):
        read_bounded_bytes(oversized_body, max_bytes=1024)

    oversized_cl = httpx.Response(
        200, content=b"ok", headers={"content-length": "99999999"}, request=req
    )
    with pytest.raises(RuntimeError, match="exceeded size limit"):
        read_bounded_bytes(oversized_cl, max_bytes=1024)

    # Oversized upstream response during /api/ai/beat triggers clean fallback instead of 500
    def oversized_elevenlabs(url: str, **kwargs: Any) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"ok",
            headers={"content-type": "audio/mpeg", "content-length": "999999999"},
            request=httpx.Request("POST", str(url)),
        )

    _patch_outbound(monkeypatch, on_post=oversized_elevenlabs)
    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        elevenlabs_api_key=_fake_elevenlabs_key("test_oversized_key_1234567890abcdef"),
    )
    client, _db, _quota = _make_client(cfg, monkeypatch)
    resp = client.post(
        "/api/ai/beat",
        json={"prompt": "house loop", "genre": "house", "song_bars": 4},
    )
    assert resp.status_code == 200
    assert resp.json()["used_fallback"] is True
    assert resp.json()["generated_audio"] is None


def test_quota_exhausted_blocks_before_calling_music_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outbound_calls = 0

    def fail_if_called(url: str, **kwargs: Any) -> httpx.Response:
        nonlocal outbound_calls
        outbound_calls += 1
        return _fake_lyria_response()

    _patch_outbound(monkeypatch, on_post=fail_if_called)

    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        lyria_api_key=_fake_lyria_key("QuotaTestKey12345678901234567890"),
        daily_generation_limit=2,
    )
    client, _db, quota = _make_client(cfg, monkeypatch, quota_limit=2, initial_used=2)

    resp = client.post(
        "/api/ai/beat",
        json={"prompt": "trap banger", "genre": "trap", "song_bars": 48},
    )
    assert resp.status_code == 429
    assert outbound_calls == 0
    assert quota["used"] == 2


def test_prompt_and_payload_builders_preserve_section_control() -> None:
    sections = (
        MusicSectionCue("Intro", "intro", 4, ("chords", "pad"), "filtered"),
        MusicSectionCue("Verse 1", "verse", 8, ("drums", "bass", "chords"), "sparse"),
        MusicSectionCue("Hook", "chorus", 8, ("drums", "bass", "chords", "lead"), "full"),
        MusicSectionCue("Outro", "outro", 4, ("chords", "pad"), "fade"),
    )
    req = MusicAudioRequest(
        prompt="late night atmospheric hip hop",
        genre="hiphop",
        key="D minor",
        bpm=96,
        bars=4,
        song_bars=24,
        sections=sections,
    )
    lyria_prompt = build_lyria_music_prompt(req)
    assert "high-fidelity stereo" in lyria_prompt.lower()
    assert "96 BPM" in lyria_prompt
    assert "D minor" in lyria_prompt
    assert "[Intro]" in lyria_prompt and "[Hook]" in lyria_prompt and "[Outro]" in lyria_prompt

    el_payload = build_elevenlabs_payload(req, model_id="music_v2_5")
    assert el_payload["model_id"] == "music_v2_5"
    assert len(el_payload["composition_plan"]["chunks"]) == 4
    assert el_payload["composition_plan"]["chunks"][0]["text"].startswith("[Intro]")
    assert "vocals" in el_payload["composition_plan"]["chunks"][0]["negative_styles"]

    # Ensure constructors enforce configured keys/URLs
    with pytest.raises(RuntimeError):
        SunoMusicProvider(Settings(suno_api_base_url=None))
    with pytest.raises(RuntimeError):
        LyriaMusicProvider(Settings(lyria_api_key=None))
    with pytest.raises(RuntimeError):
        ElevenLabsMusicProvider(Settings(elevenlabs_api_key=None))


def test_suno_generate_poll_fetch_and_ssrf_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(music_audio_mod.time, "sleep", lambda _s: None)

    def fake_getaddrinfo(host: str, *_args: Any, **_kwargs: Any) -> list[Any]:
        if host.endswith(".suno.ai") or host == "suno-api.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        if host in {"127.0.0.1", "localhost"} or host.startswith("10."):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        raise socket.gaierror("resolve failed")

    monkeypatch.setattr(music_audio_mod.socket, "getaddrinfo", fake_getaddrinfo)

    # SSRF: http / private / non-allowlisted rejected
    with pytest.raises(ValueError, match="https"):
        validate_suno_audio_url("http://cdn1.suno.ai/track.mp3")
    with pytest.raises(ValueError, match="allowlisted|blocked"):
        validate_suno_audio_url("https://evil.example.com/track.mp3")
    with pytest.raises(ValueError, match="blocked"):
        validate_suno_audio_url("https://127.0.0.1/track.mp3")
    ok_url = validate_suno_audio_url("https://cdn1.suno.ai/track.mp3")
    assert ok_url.startswith("https://cdn1.suno.ai/")

    poll_state = {"n": 0}
    captured_posts: list[dict[str, Any]] = []
    suno_shared = "suno_shared_secret_gen_test_abcdef"

    def on_post(url: str, **kwargs: Any) -> httpx.Response:
        captured_posts.append(
            {
                "url": str(url),
                "headers": dict(kwargs.get("headers") or {}),
                "json": kwargs.get("json"),
            }
        )
        req = httpx.Request("POST", str(url))
        assert str(url).endswith("/api/custom_generate")
        return httpx.Response(
            200,
            json=[
                {
                    "id": "clip_a",
                    "status": "submitted",
                    "audio_url": "",
                    "title": "Trap Loop",
                    "tags": "trap, instrumental",
                },
                {
                    "id": "clip_b",
                    "status": "submitted",
                    "audio_url": "",
                },
            ],
            request=req,
        )

    def on_get(url: str, **kwargs: Any) -> httpx.Response:
        req = httpx.Request("GET", str(url))
        url_s = str(url)
        if "/api/get" in url_s:
            poll_state["n"] += 1
            if poll_state["n"] < 2:
                return httpx.Response(
                    200,
                    json=[
                        {"id": "clip_a", "status": "queued", "audio_url": ""},
                        {"id": "clip_b", "status": "queued", "audio_url": ""},
                    ],
                    request=req,
                )
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "clip_a",
                        "status": "streaming",
                        "audio_url": "https://cdn1.suno.ai/clip_a.mp3",
                        "duration": "12.5",
                        "title": "Trap Loop",
                        "tags": "trap, instrumental",
                    },
                    {
                        "id": "clip_b",
                        "status": "streaming",
                        "audio_url": "https://cdn1.suno.ai/clip_b.mp3",
                    },
                ],
                request=req,
            )
        if url_s.startswith("https://cdn1.suno.ai/"):
            return httpx.Response(
                200,
                content=FAKE_MP3_BYTES,
                headers={"content-type": "audio/mpeg"},
                request=req,
            )
        raise AssertionError(f"Unexpected GET {url}")

    _patch_outbound(monkeypatch, on_post=on_post, on_get=on_get)

    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        suno_api_base_url="https://suno-api.example.com",
        suno_api_key=suno_shared,
        suno_model="chirp-v3-5",
        suno_poll_interval_s=1.0,
        lyria_api_key=None,
        elevenlabs_api_key=None,
    )
    client, stub_db, quota = _make_client(cfg, monkeypatch)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "dark late night trap instrumental",
            "genre": "trap",
            "song_bars": 16,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "suno:chirp-v3-5"
    assert body["model"] == "chirp-v3-5"
    assert body["used_fallback"] is False
    audio = body["generated_audio"]
    assert audio is not None
    assert base64.b64decode(audio["audio_base64"]) == FAKE_MP3_BYTES
    assert audio["mime_type"] == "audio/mpeg"
    assert audio["channels"] == 2
    assert audio["external_song_id"] == "clip_a"
    assert suno_shared not in resp.text
    assert "SUNO_COOKIE" not in resp.text
    assert poll_state["n"] >= 2
    assert quota["used"] == 1
    assert stub_db.added[0].provider == "suno:chirp-v3-5"

    assert len(captured_posts) == 1
    assert captured_posts[0]["headers"]["Authorization"] == f"Bearer {suno_shared}"
    payload = captured_posts[0]["json"]
    assert payload["make_instrumental"] is True
    assert payload["wait_audio"] is False
    assert payload["model"] == "chirp-v3-5"
    assert "BPM" in payload["prompt"]
    assert "instrumental" in payload["tags"].lower()
    assert isinstance(payload["tags"], str) and len(payload["tags"]) > 0


def test_suno_failover_to_lyria_and_unconfigured_degrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music_audio_mod.time, "sleep", lambda _s: None)
    lyria_secret = _fake_lyria_key("SunoFailLyriaKeyABCDEF1234567890")

    def suno_fail_then_lyria(url: str, **kwargs: Any) -> httpx.Response:
        req = httpx.Request("POST", str(url))
        if "suno-api.example.com" in str(url):
            return httpx.Response(503, text="suno wrapper down", request=req)
        return _fake_lyria_response()

    _patch_outbound(monkeypatch, on_post=suno_fail_then_lyria)

    cfg = Settings(
        llm_provider="auto",
        music_provider="auto",
        suno_api_base_url="https://suno-api.example.com",
        lyria_api_key=lyria_secret,
    )
    client, _db, quota = _make_client(cfg, monkeypatch)
    resp = client.post(
        "/api/ai/beat",
        json={"prompt": "moody rnb instrumental", "genre": "rnb", "song_bars": 32},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "lyria:lyria-3.5"
    assert any("Primary music provider failed" in w for w in body["warnings"])
    assert quota["used"] == 1

    # Unconfigured Suno (no base URL) never calls outbound music; rule-based path works
    called: list[str] = []

    def fail_if_called(url: str, **kwargs: Any) -> httpx.Response:
        called.append(str(url))
        raise AssertionError(f"Unexpected call {url}")

    _patch_outbound(monkeypatch, on_post=fail_if_called, on_get=fail_if_called)
    cfg2 = Settings(
        llm_provider="auto",
        music_provider="auto",
        suno_api_base_url=None,
        openai_api_key=None,
        gemini_api_key=None,
        lyria_api_key=None,
        elevenlabs_api_key=None,
    )
    client2, _db2, _q2 = _make_client(cfg2, monkeypatch)
    resp2 = client2.post(
        "/api/ai/beat",
        json={"prompt": "simple groove", "genre": "lofi", "song_bars": 8},
    )
    assert resp2.status_code == 200
    assert resp2.json()["provider"] == "rule-based-fallback"
    assert called == []


def test_build_suno_payload_includes_lyrics_and_style() -> None:
    req = MusicAudioRequest(
        prompt="ignored when lyrics set",
        genre="house",
        key="A minor",
        bpm=124,
        bars=4,
        song_bars=16,
        instrumental=False,
        style_label="Deep House",
        lyrics="Night lights flicker on the boulevard\nWe keep dancing till the dawn",
    )
    payload = build_suno_generate_payload(req, model="chirp-v3-5", wait_audio=False)
    assert payload["prompt"].startswith("Night lights")
    assert payload["make_instrumental"] is False
    assert "Deep House" in payload["tags"]
    assert payload["model"] == "chirp-v3-5"
    assert payload["wait_audio"] is False
