from __future__ import annotations

import uuid
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.config import Settings
from musico_api.main import create_app
from musico_api.providers.base import MelodyRequest
from musico_api.providers.beat_fill import (
    BeatFillRequest,
    GeminiBeatFillProvider,
    OpenAIBeatFillProvider,
)
from musico_api.providers.melody import GeminiMelodyProvider, OpenAIMelodyProvider
from musico_api.quota import QuotaStatus
from musico_api.routers import ai as ai_router


class _FakeDbSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        return None


class _FailingBeatFillProvider:
    name = "gemini"

    def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
        del req, retry_feedback
        raise RuntimeError(
            "Gemini beat/fill request failed: 404 https://generativelanguage.googleapis.com/v1beta?key=super-secret-key"
        )


class _FailingMelodyProvider:
    name = "openai"

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str:
        del req, retry_feedback
        raise httpx.ReadTimeout("upstream timed out")


def _sample_beat_req() -> BeatFillRequest:
    return BeatFillRequest(
        mode="beat",
        prompt="punchy trap beat",
        genre="trap",
        key="C minor",
        bpm=140,
        bars=2,
        time_signature="4/4",
        scale_lock=True,
        target_roles=["drums", "bass"],
    )


def _sample_melody_req() -> MelodyRequest:
    return MelodyRequest(
        prompt="bright synth lead",
        key="C minor",
        bpm=128,
        bars=2,
        time_signature="4/4",
    )


def test_default_ai_settings_updated() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.openai_model == "gpt-6-luna"
    assert cfg.gemini_model == "gemini-3.5-flash-lite"
    assert cfg.openai_beat_model == "gpt-6.2-sol"
    assert cfg.openai_fallback_model == "gpt-4.1-mini"
    assert cfg.external_request_timeout_s == 20.0
    assert cfg.openai_beat_timeout_s == 35.0
    assert cfg.openai_llm_timeout_s == 25.0
    assert cfg.llm_chain_budget_s == 50.0
    assert cfg.llm_max_output_tokens_beat == 6144


def test_unhandled_500_preserves_cors_headers_for_allowed_origin() -> None:
    origin = "https://musicly-lovat.vercel.app"
    app = create_app(Settings(_env_file=None, cors_origins=origin))

    @app.get("/api/test-boom")
    def _boom() -> dict[str, str]:
        raise RuntimeError("unexpected failure")

    client = TestClient(app, raise_server_exceptions=False)

    allowed_resp = client.get("/api/test-boom", headers={"Origin": origin})
    assert allowed_resp.status_code == 500
    assert allowed_resp.json() == {"detail": "Internal server error."}
    assert allowed_resp.headers.get("access-control-allow-origin") == origin
    # Bearer-token auth needs no cookies, so credentialed CORS stays off.
    assert "access-control-allow-credentials" not in allowed_resp.headers

    disallowed_resp = client.get("/api/test-boom", headers={"Origin": "https://evil.example"})
    assert disallowed_resp.status_code == 500
    assert "access-control-allow-origin" not in disallowed_resp.headers


@pytest.mark.parametrize("status_code", [400, 401, 403, 404])
def test_beat_and_melody_providers_do_not_retry_non_retryable_4xx(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    """Provider-level backoff must not sleep-retry hard 4xx.

    OpenAI may still walk its in-provider model chain (Sol → Luna → fallbacks)
    on 400/403 before raising; that is intentional failover, not a sleep retry.
    """
    cfg = Settings(
        _env_file=None,
        openai_api_key="test-openai",
        gemini_api_key="test-gemini",
    )
    sleep_calls: list[float] = []
    monkeypatch.setattr("musico_api.providers.beat_fill.time.sleep", sleep_calls.append)
    monkeypatch.setattr("musico_api.providers.melody.time.sleep", sleep_calls.append)
    # openai_chat_completion_with_fallback also sleeps briefly between model tries.
    monkeypatch.setattr("musico_api.providers.provider_status.time.sleep", sleep_calls.append)

    for provider, req in [
        (GeminiBeatFillProvider(cfg), _sample_beat_req()),
        (OpenAIBeatFillProvider(cfg), _sample_beat_req()),
        (GeminiMelodyProvider(cfg), _sample_melody_req()),
        (OpenAIMelodyProvider(cfg), _sample_melody_req()),
    ]:
        calls = 0

        def _fake_post(self: httpx.Client, url: str, **kwargs: object) -> httpx.Response:
            nonlocal calls
            del self, kwargs
            calls += 1
            request = httpx.Request("POST", url)
            return httpx.Response(status_code, request=request, json={"error": "bad request"})

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        with pytest.raises(RuntimeError):
            provider.generate_raw_json(req)
        is_openai = provider.__class__.__name__.startswith("OpenAI")
        if is_openai and status_code in {400, 403}:
            # Sol/Luna + default fallback list (deduped) — not a single-call abort.
            assert calls >= 2
            assert calls <= 6
        else:
            assert calls == 1

    # No exponential backoff sleeps for hard 4xx (model-chain micro-sleeps are ok to clear).
    assert all(s < 0.5 for s in sleep_calls)


def test_providers_cap_retries_at_two_attempts_on_transient_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        openai_api_key="test-openai",
        gemini_api_key="test-gemini",
    )
    monkeypatch.setattr("musico_api.providers.beat_fill.time.sleep", lambda _s: None)
    monkeypatch.setattr("musico_api.providers.melody.time.sleep", lambda _s: None)

    for provider, req in [
        (GeminiBeatFillProvider(cfg), _sample_beat_req()),
        (OpenAIBeatFillProvider(cfg), _sample_beat_req()),
        (GeminiMelodyProvider(cfg), _sample_melody_req()),
        (OpenAIMelodyProvider(cfg), _sample_melody_req()),
    ]:
        calls = 0

        def _fake_post(self: httpx.Client, url: str, **kwargs: object) -> httpx.Response:
            nonlocal calls
            del self, kwargs
            calls += 1
            request = httpx.Request("POST", url)
            return httpx.Response(503, request=request, json={"error": "unavailable"})

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        with pytest.raises(RuntimeError):
            provider.generate_raw_json(req)
        assert calls == 2


def _make_ai_test_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    llm_provider: str,
    origin: str = "https://musicly-lovat.vercel.app",
) -> tuple[TestClient, _FakeDbSession]:
    cfg = Settings(
        _env_file=None,
        cors_origins=origin,
        llm_provider=llm_provider,
    )
    app = create_app(cfg)
    fake_db = _FakeDbSession()
    fake_user = AuthenticatedUser(id=uuid.uuid4(), email="tester@musico.dev")

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_authed_db] = lambda: fake_db
    app.state.beat_fill_provider_override = _FailingBeatFillProvider()
    app.state.melody_provider_override = _FailingMelodyProvider()

    monkeypatch.setattr(
        ai_router,
        "consume_generation_quota",
        lambda db, owner_id, daily_limit: QuotaStatus(
            date=date(2026, 12, 3),
            used=1,
            limit=daily_limit,
        ),
    )
    return TestClient(app, raise_server_exceptions=False), fake_db


def test_ai_endpoints_fallback_to_mock_in_auto_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    origin = "https://musicly-lovat.vercel.app"
    client, _fake_db = _make_ai_test_client(monkeypatch, llm_provider="auto", origin=origin)

    beat_resp = client.post(
        "/api/ai/beat",
        headers={"Origin": origin},
        json={
            "prompt": "dark trap beat",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
        },
    )
    assert beat_resp.status_code == 200
    assert beat_resp.headers.get("access-control-allow-origin") == origin
    beat_data = beat_resp.json()
    assert beat_data["provider"] == "rule-based-fallback"
    assert beat_data["used_fallback"] is True
    assert beat_data["fallback_reason"] is not None
    assert "super-secret-key" not in beat_data["fallback_reason"]
    assert len(beat_data["parts"]) >= 1
    assert any("built-in beat generator" in w for w in beat_data["warnings"])

    fill_resp = client.post(
        "/api/ai/fill",
        headers={"Origin": origin},
        json={
            "prompt": "add drums and bass",
            "genre": "lofi",
            "key": "A minor",
            "bpm": 120,
            "bar_start": 0,
            "bar_end": 2,
            "target_roles": ["drums", "bass"],
        },
    )
    assert fill_resp.status_code == 200
    assert fill_resp.headers.get("access-control-allow-origin") == origin
    fill_data = fill_resp.json()
    assert fill_data["provider"] == "rule-based-fallback"
    assert fill_data["used_fallback"] is True
    assert any("built-in fill generator" in w for w in fill_data["warnings"])

    melody_resp = client.post(
        "/api/ai/melody",
        headers={"Origin": origin},
        json={
            "prompt": "catchy synth hook",
            "key": "C minor",
            "bpm": 128,
            "bars": 2,
        },
    )
    assert melody_resp.status_code == 200
    assert melody_resp.headers.get("access-control-allow-origin") == origin
    melody_data = melody_resp.json()
    assert melody_data["provider"] == "rule-based-fallback"
    assert melody_data["used_fallback"] is True
    assert len(melody_data["notes"]) >= 1
    assert any("built-in melody generator" in w for w in melody_data["warnings"])


def test_ai_endpoints_return_cors_safe_502_in_explicit_provider_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin = "https://musicly-lovat.vercel.app"
    client, _fake_db = _make_ai_test_client(monkeypatch, llm_provider="gemini", origin=origin)

    beat_resp = client.post(
        "/api/ai/beat",
        headers={"Origin": origin},
        json={
            "prompt": "dark trap beat",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
        },
    )
    assert beat_resp.status_code == 502
    assert beat_resp.headers.get("access-control-allow-origin") == origin
    assert "super-secret-key" not in beat_resp.text
    assert beat_resp.json()["detail"] == "AI beat provider request failed. Please retry shortly."

    fill_resp = client.post(
        "/api/ai/fill",
        headers={"Origin": origin},
        json={
            "prompt": "add drums",
            "genre": "lofi",
            "key": "A minor",
            "bpm": 120,
            "bar_start": 0,
            "bar_end": 2,
            "target_roles": ["drums"],
        },
    )
    assert fill_resp.status_code == 502
    assert fill_resp.headers.get("access-control-allow-origin") == origin
    assert "super-secret-key" not in fill_resp.text

    melody_resp = client.post(
        "/api/ai/melody",
        headers={"Origin": origin},
        json={
            "prompt": "catchy synth hook",
            "key": "C minor",
            "bpm": 128,
            "bars": 2,
        },
    )
    assert melody_resp.status_code == 502
    assert melody_resp.headers.get("access-control-allow-origin") == origin
