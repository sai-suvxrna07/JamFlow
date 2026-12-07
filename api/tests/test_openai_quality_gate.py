"""Mocked tests for OpenAI-first routing, quality gate, repair, and corrective retry."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.config import Settings
from musico_api.main import create_app
from musico_api.providers.beat_fill import (
    FALLBACK_PROVIDER_NAME,
    BeatFillRequest,
    BeatFillService,
    OpenAIBeatFillProvider,
    select_beat_fill_providers,
    validate_and_normalize_beat_fill,
)
from musico_api.providers.quality_gate import (
    evaluate_beat_fill_quality,
    repair_notes,
)
from musico_api.quota import QuotaStatus
from musico_api.routers import ai as ai_router

FIXTURES = Path(__file__).parent / "fixtures" / "beat_quality"


def _fake_openai_key(tag: str = "demo") -> str:
    return "-".join(("sk", tag, "0" * 16))


def _fake_gemini_key(tag: str = "demo") -> str:
    return "".join(("AI", "za", "Sy", tag, "0" * 16))


class _FakeDbSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        return None


def _patch_external_post(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[str, dict[str, Any]], httpx.Response],
) -> None:
    orig_post = httpx.Client.post

    def _wrapped(self: httpx.Client, url: Any, *args: Any, **kwargs: Any) -> httpx.Response:
        url_str = str(url)
        if url_str.startswith("https://"):
            return handler(url_str, kwargs)
        return orig_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "post", _wrapped)


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    llm_provider: str = "auto",
    openai_api_key: str | None = None,
    gemini_api_key: str | None = None,
    openai_model: str = "gpt-6-luna",
    openai_beat_model: str = "gpt-6.2-sol",
) -> TestClient:
    cfg = Settings(
        _env_file=None,
        llm_provider=llm_provider,
        openai_api_key=openai_api_key,
        gemini_api_key=gemini_api_key,
        openai_model=openai_model,
        openai_beat_model=openai_beat_model,
    )
    app = create_app(cfg)
    fake_db = _FakeDbSession()
    fake_user = AuthenticatedUser(id=uuid.uuid4(), email="producer@musico.dev")
    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_authed_db] = lambda: fake_db
    monkeypatch.setattr(
        ai_router,
        "consume_generation_quota",
        lambda db, owner_id, daily_limit: QuotaStatus(
            date=date(2026, 12, 5),
            used=1,
            limit=daily_limit,
        ),
    )
    monkeypatch.setattr("musico_api.providers.beat_fill.time.sleep", lambda _s: None)
    return TestClient(app, raise_server_exceptions=False)


def _scale_c_minor() -> list[int]:
    return [0, 2, 3, 5, 7, 8, 10]


def test_disabled_llm_provider_aliases_to_mock() -> None:
    cfg = Settings(_env_file=None, llm_provider="disabled")
    assert cfg.llm_provider == "mock"
    chain = select_beat_fill_providers(cfg)
    assert [p.name for p in chain] == [FALLBACK_PROVIDER_NAME]


def test_auto_chain_uses_openai_beat_model_then_gemini() -> None:
    cfg = Settings(
        _env_file=None,
        llm_provider="auto",
        openai_api_key=_fake_openai_key("beat"),
        gemini_api_key=_fake_gemini_key("beat"),
        openai_model="gpt-6-luna",
        openai_beat_model="gpt-6.2-sol",
    )
    chain = select_beat_fill_providers(cfg)
    assert [p.name for p in chain] == [
        "openai:gpt-6.2-sol",
        "gemini:gemini-3.5-flash-lite",
        FALLBACK_PROVIDER_NAME,
    ]


def test_openai_beat_payload_uses_strict_schema_and_low_reasoning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(
        monkeypatch,
        openai_api_key=_fake_openai_key("schema"),
        gemini_api_key=_fake_gemini_key("schema"),
    )
    captured: list[dict[str, Any]] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        captured.append(kwargs["json"])
        request = httpx.Request("POST", url)
        body = (FIXTURES / "trap_808_good.json").read_text(encoding="utf-8")
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": body}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 200, "total_tokens": 300},
            },
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "heavy trap beat with 808s",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
            "include_bass": True,
            "include_melody": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "openai:gpt-6.2-sol"
    assert data["model"] == "gpt-6.2-sol"
    assert data["used_fallback"] is False
    assert data["fallback_reason"] is None
    assert data["usage"]["total_tokens"] == 300

    assert len(captured) == 1
    body = captured[0]
    assert body["model"] == "gpt-6.2-sol"
    assert body["max_completion_tokens"] == 6144
    assert "max_tokens" not in body
    assert body["reasoning_effort"] == "low"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["name"] == "beat_fill"


def test_provider_order_openai_fail_then_gemini_sets_failover_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(
        monkeypatch,
        openai_api_key=_fake_openai_key("fail"),
        gemini_api_key=_fake_gemini_key("fail"),
    )
    call_hosts: list[str] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        if "api.openai.com" in url:
            call_hosts.append("openai")
            return httpx.Response(500, request=request, json={"error": "boom"})
        call_hosts.append("gemini")
        body = (FIXTURES / "lofi_good.json").read_text(encoding="utf-8")
        return httpx.Response(
            200,
            request=request,
            json={"candidates": [{"content": {"parts": [{"text": body}]}}]},
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "dusty lo-fi chill beat",
            "genre": "lofi",
            "key": "F major",
            "bpm": 84,
            "bars": 2,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert call_hosts[0] == "openai"
    assert "gemini" in call_hosts
    assert data["provider"].startswith("gemini:")
    assert data["used_fallback"] is False
    assert data["fallback_reason"] is not None
    assert "openai" in data["fallback_reason"].lower()


def test_both_llm_fail_then_rule_based(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _make_client(
        monkeypatch,
        openai_api_key=_fake_openai_key("both"),
        gemini_api_key=_fake_gemini_key("both"),
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        return httpx.Response(503, request=request, json={"error": "down"})

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "trap beat",
            "genre": "trap",
            "key": "A minor",
            "bpm": 140,
            "bars": 2,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == FALLBACK_PROVIDER_NAME
    assert data["used_fallback"] is True
    assert data["fallback_reason"] is not None
    assert "openai" in data["fallback_reason"]
    assert "gemini" in data["fallback_reason"]


def test_retry_with_feedback_then_pass() -> None:
    good = (FIXTURES / "ovo_violin_good.json").read_text(encoding="utf-8")
    bad = (FIXTURES / "bad_sparse_repeated.json").read_text(encoding="utf-8")

    class SequenceProvider:
        name = "openai:gpt-6.2-sol"

        def __init__(self) -> None:
            self.calls = 0
            self.feedbacks: list[str | None] = []

        def generate_raw_json(self, req: BeatFillRequest, retry_feedback: str | None = None) -> str:
            del req
            self.feedbacks.append(retry_feedback)
            self.calls += 1
            return bad if self.calls == 1 else good

    provider = SequenceProvider()
    service = BeatFillService(provider, max_attempts=2)
    res = service.generate(
        BeatFillRequest(
            mode="beat",
            prompt="late-night Drake-style beat with violin solo",
            genre="rnb",
            key="A minor",
            bpm=72,
            bars=2,
            time_signature="4/4",
            scale_lock=True,
            target_roles=["drums", "bass", "chords", "lead"],
            song_bars=2,
        )
    )
    assert res.attempts == 2
    assert provider.calls == 2
    assert provider.feedbacks[0] is None
    assert provider.feedbacks[1] is not None
    assert "Quality gate failed" in (provider.feedbacks[1] or "")
    presets = {p["instrument_json"]["presetId"] for p in res.parts}
    assert "solo-violin" in presets


def test_repair_snaps_scale_clamps_and_fixes_overlaps() -> None:
    notes = [
        {"pitch": 61, "start": 0.0, "duration": 2.0, "velocity": 1.5},  # C# -> snap
        {"pitch": 64, "start": 1.0, "duration": 2.0, "velocity": 0.8},  # other pitch
        {"pitch": 60, "start": 0.5, "duration": 0.0, "velocity": 0.8},  # zero len
        {"pitch": 60, "start": 0.5, "duration": 2.0, "velocity": 0.8},  # overlap
        {"pitch": 72, "start": 9.0, "duration": 1.0, "velocity": 0.8},  # past end
    ]

    def snap(pitch: int, pcs: list[int]) -> int:
        from musico_api.providers.beat_fill import _snap_pitch_to_scale

        return _snap_pitch_to_scale(pitch, pcs)

    repaired = repair_notes(
        notes,
        max_beats=8.0,
        scale_pcs=[0, 2, 4, 5, 7, 9, 11],
        scale_lock=True,
        role="lead",
        snap_pitch_fn=snap,
    )
    assert all(24 <= n["pitch"] <= 108 for n in repaired)
    assert all((n["pitch"] % 12) in {0, 2, 4, 5, 7, 9, 11} for n in repaired)
    assert all(0.05 <= n["velocity"] <= 1.0 for n in repaired)
    assert all(n["duration"] >= 0.0625 for n in repaired)
    assert all(n["start"] < 8.0 for n in repaired)
    # Same-pitch overlap truncated
    same_pitch = [n for n in repaired if n["pitch"] % 12 == 0 and n["start"] <= 0.5]
    assert same_pitch
    first_end = same_pitch[0]["start"] + same_pitch[0]["duration"]
    assert first_end <= same_pitch[-1]["start"] + 0.0001 or len(same_pitch) == 1


def test_quality_gate_fixtures_pass_and_fail() -> None:
    for name, expect_pass, roles in (
        ("ovo_violin_good.json", True, ["drums", "bass", "chords", "lead"]),
        ("trap_808_good.json", True, ["drums", "bass", "chords"]),
        ("lofi_good.json", True, ["drums", "bass", "chords", "lead"]),
        ("bad_sparse_repeated.json", False, ["drums", "bass", "lead"]),
    ):
        raw = (FIXTURES / name).read_text(encoding="utf-8")
        normalized, _ = validate_and_normalize_beat_fill(
            raw,
            bars=2,
            time_signature="4/4",
            scale_pcs=(
                _scale_c_minor() if "trap" in name or "bad" in name else [0, 2, 4, 5, 7, 9, 11]
            ),
            scale_lock=True,
            genre="trap",
            prompt="fixture",
            song_bars=2,
        )
        failures = evaluate_beat_fill_quality(
            normalized,
            bars=2,
            time_signature="4/4",
            song_bars=2,
            target_roles=roles,
        )
        if expect_pass:
            assert failures == [], f"{name} unexpectedly failed: {failures}"
            assert int(normalized["step_count"]) == 32
            assert float(normalized["length_beats"]) == 8.0
        else:
            assert failures, f"{name} should fail quality gate"


def test_openai_provider_records_token_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Settings(
        _env_file=None,
        openai_api_key=_fake_openai_key("usage"),
        openai_beat_model="gpt-6.2-sol",
    )
    provider = OpenAIBeatFillProvider(cfg)

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (FIXTURES / "trap_808_good.json").read_text(encoding="utf-8")
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 111,
                    "completion_tokens": 222,
                    "total_tokens": 333,
                },
            },
        )

    _patch_external_post(monkeypatch, _handler)
    monkeypatch.setattr("musico_api.providers.beat_fill.time.sleep", lambda _s: None)
    raw = provider.generate_raw_json(
        BeatFillRequest(
            mode="beat",
            prompt="trap",
            genre="trap",
            key="C minor",
            bpm=140,
            bars=2,
            time_signature="4/4",
            scale_lock=True,
            target_roles=["drums", "bass"],
        )
    )
    assert json.loads(raw)["pattern_name"] == "Heavy Trap 808"
    assert provider.last_token_usage is not None
    assert provider.last_token_usage.total_tokens == 333


def test_openai_retries_after_unsupported_reasoning_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sol rejects none|minimal; recovery bumps to low and stays on Sol."""
    client = _make_client(
        monkeypatch,
        openai_api_key=_fake_openai_key("effort"),
        gemini_api_key=_fake_gemini_key("effort"),
    )
    efforts: list[str | None] = []

    # Force the first payload to use the historically-broken "minimal" effort.
    real_build = __import__(
        "musico_api.providers.provider_status", fromlist=["build_openai_chat_payload"]
    ).build_openai_chat_payload

    def _forced_minimal(model: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        body = real_build(model, *args, **kwargs)
        if "sol" in model.lower():
            body["reasoning_effort"] = "minimal"
        return body

    monkeypatch.setattr(
        "musico_api.providers.beat_fill.build_openai_chat_payload",
        _forced_minimal,
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        if "api.openai.com" not in url:
            raise AssertionError("Gemini must not be called when Sol recovers")
        body = kwargs["json"]
        efforts.append(body.get("reasoning_effort"))
        if body.get("reasoning_effort") == "minimal":
            return httpx.Response(
                400,
                request=request,
                json={
                    "error": {
                        "message": (
                            "Unsupported value: 'minimal' is not supported "
                            "with the 'gpt-6.2-sol' model for reasoning_effort."
                        ),
                        "type": "invalid_request_error",
                        "code": "unsupported_value",
                        "param": "reasoning_effort",
                    }
                },
            )
        fixture = (FIXTURES / "trap_808_good.json").read_text(encoding="utf-8")
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": fixture}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            },
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "heavy trap beat with 808s",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
            "include_bass": True,
            "include_melody": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "openai:gpt-6.2-sol"
    assert data["used_fallback"] is False
    assert efforts == ["minimal", "low"]

    status = client.get("/api/ai/status").json()
    assert status["last_beat_ok"] is True
    by_p = {p["provider"]: p for p in status["providers"]}
    assert by_p["openai_beat"]["last_ok"] is True


def test_openai_sol_param_fail_falls_back_to_luna_before_gemini(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unrecoverable Sol 400 → Luna (OPENAI_MODEL) before Gemini."""
    client = _make_client(
        monkeypatch,
        openai_api_key=_fake_openai_key("luna"),
        gemini_api_key=_fake_gemini_key("luna"),
    )
    models_seen: list[str] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        if "googleapis.com" in url:
            raise AssertionError("Gemini must not run when Luna succeeds")
        body = kwargs["json"]
        model = str(body.get("model"))
        models_seen.append(model)
        if "sol" in model:
            return httpx.Response(
                400,
                request=request,
                json={
                    "error": {
                        "message": "Unsupported parameter: foo_bar is not permitted.",
                        "type": "invalid_request_error",
                        "code": "unsupported_parameter",
                    }
                },
            )
        fixture = (FIXTURES / "trap_808_good.json").read_text(encoding="utf-8")
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": fixture}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 22, "total_tokens": 33},
            },
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "heavy trap beat with 808s",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
            "include_bass": True,
            "include_melody": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"].startswith("openai:")
    assert "gpt-6-luna" in data["provider"]
    assert data["used_fallback"] is False
    assert any("sol" in m for m in models_seen)
    assert any("luna" in m for m in models_seen)
    assert not any("gemini" in m for m in models_seen)


def test_openai_empty_sol_content_retries_on_luna(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(
        monkeypatch,
        openai_api_key=_fake_openai_key("empty"),
        gemini_api_key=_fake_gemini_key("empty"),
    )
    models_seen: list[str] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        if "googleapis.com" in url:
            raise AssertionError("Gemini must not run when Luna succeeds")
        body = kwargs["json"]
        model = str(body.get("model"))
        models_seen.append(model)
        if "sol" in model:
            return httpx.Response(
                200,
                request=request,
                json={
                    "choices": [
                        {
                            "message": {"content": ""},
                            "finish_reason": "length",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 0,
                        "total_tokens": 10,
                        "completion_tokens_details": {"reasoning_tokens": 2048},
                    },
                },
            )
        fixture = (FIXTURES / "trap_808_good.json").read_text(encoding="utf-8")
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": fixture}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 24, "total_tokens": 36},
            },
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "heavy trap beat with 808s",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
            "include_bass": True,
            "include_melody": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "gpt-6-luna" in data["provider"]
    assert any("sol" in m for m in models_seen)
    assert any("luna" in m for m in models_seen)


def test_beat_failure_persists_concrete_error_on_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(
        monkeypatch,
        openai_api_key=_fake_openai_key("persist"),
        gemini_api_key=_fake_gemini_key("persist"),
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        if "api.openai.com" in url:
            return httpx.Response(
                400,
                request=request,
                json={
                    "error": {
                        "message": "Unsupported value: 'minimal' is not supported.",
                        "type": "invalid_request_error",
                        "code": "unsupported_value",
                        "param": "reasoning_effort",
                    }
                },
            )
        fixture = (FIXTURES / "lofi_good.json").read_text(encoding="utf-8")
        return httpx.Response(
            200,
            request=request,
            json={"candidates": [{"content": {"parts": [{"text": fixture}]}}]},
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "lofi chill",
            "genre": "lofi",
            "key": "A minor",
            "bpm": 84,
            "bars": 2,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"].startswith("gemini:")
    assert data["fallback_reason"] is not None
    assert "HTTP 400" in data["fallback_reason"] or "unsupported" in data["fallback_reason"].lower()

    status = client.get("/api/ai/status").json()
    assert status["last_beat_ok"] is False
    assert status["last_beat_error"] is not None
    assert (
        "HTTP 400" in status["last_beat_error"]
        or "unsupported" in status["last_beat_error"].lower()
    )
    by_p = {p["provider"]: p for p in status["providers"]}
    assert by_p["openai"]["last_ok"] is False
    assert by_p["openai_beat"]["last_ok"] is False
    assert by_p["openai"]["last_error"] is not None
    assert by_p["openai_beat"]["last_error"] is not None
