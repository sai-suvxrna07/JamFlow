from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Callable
from datetime import date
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
    RuleBasedMockBeatFillProvider,
    _build_beat_fill_prompt,
    select_beat_fill_providers,
    validate_and_normalize_beat_fill,
)
from musico_api.providers.context import ProjectContextAnalyzer
from musico_api.providers.presets_catalog import PRESET_CATALOG
from musico_api.quota import QuotaStatus
from musico_api.routers import ai as ai_router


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
    """Intercept outbound HTTPS provider POSTs (and OpenAI /models GETs)."""
    orig_post = httpx.Client.post
    orig_get = httpx.Client.get

    def _wrapped(self: httpx.Client, url: Any, *args: Any, **kwargs: Any) -> httpx.Response:
        url_str = str(url)
        if url_str.startswith("https://"):
            return handler(url_str, kwargs)
        return orig_post(self, url, *args, **kwargs)

    def _wrapped_get(self: httpx.Client, url: Any, *args: Any, **kwargs: Any) -> httpx.Response:
        url_str = str(url)
        if (
            url_str.startswith("https://")
            and "api.openai.com" in url_str
            and url_str.rstrip("/").endswith("/models")
        ):
            req = httpx.Request("GET", url_str)
            return httpx.Response(
                200,
                request=req,
                json={
                    "data": [
                        {"id": "gpt-6-luna"},
                        {"id": "gpt-6.2-sol"},
                        {"id": "gpt-4.1-mini"},
                    ]
                },
            )
        return orig_get(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "post", _wrapped)
    monkeypatch.setattr(httpx.Client, "get", _wrapped_get)


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    llm_provider: str = "auto",
    openai_api_key: str | None = None,
    gemini_api_key: str | None = None,
    openai_model: str = "gpt-6-luna",
    openai_beat_model: str = "gpt-6.2-sol",
    gemini_model: str = "gemini-3.5-flash-lite",
) -> tuple[TestClient, _FakeDbSession]:
    cfg = Settings(
        _env_file=None,
        llm_provider=llm_provider,
        openai_api_key=openai_api_key,
        gemini_api_key=gemini_api_key,
        openai_model=openai_model,
        openai_beat_model=openai_beat_model,
        gemini_model=gemini_model,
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
            date=date(2026, 12, 3),
            used=1,
            limit=daily_limit,
        ),
    )
    monkeypatch.setattr("musico_api.providers.beat_fill.time.sleep", lambda _s: None)
    monkeypatch.setattr("musico_api.providers.melody.time.sleep", lambda _s: None)
    return TestClient(app, raise_server_exceptions=False), fake_db


def _compact_ai_beat_json() -> str:
    # Dense enough to pass the musical quality gate for a 2-bar motif.
    return json.dumps(
        {
            "name": "Midnight Trap",
            "swing": 0.08,
            "parts": [
                {
                    "r": "drums",
                    "n": "Trap Kick",
                    "p": "kick-trap",
                    "s": [
                        [0, 0.96],
                        [6, 0.88],
                        [10, 0.92],
                        [16, 0.95],
                        [19, 0.74],
                        [26, 0.9],
                    ],
                },
                {
                    "r": "drums",
                    "n": "Trap Snare",
                    "p": "snare-trap",
                    "s": [[8, 0.94], [15, 0.4], [24, 0.95], [31, 0.42]],
                },
                {
                    "r": "drums",
                    "n": "Trap Hats",
                    "p": "hat-trap-closed",
                    "s": [
                        [0, 0.72],
                        [2, 0.56],
                        [4, 0.7],
                        [6, 0.58],
                        [8, 0.74],
                        [10, 0.6],
                        [12, 0.7],
                        [14, 0.6, -2],
                        [15, 0.55, -4],
                        [16, 0.72],
                        [18, 0.56],
                        [20, 0.7],
                        [22, 0.58],
                        [24, 0.74],
                        [26, 0.6],
                        [28, 0.7],
                        [30, 0.62, -2],
                    ],
                },
                {
                    "r": "bass",
                    "n": "Trap 808",
                    "p": "trap-808",
                    "nt": [
                        [36, 0.0, 1.5, 0.94],
                        [36, 1.5, 0.9, 0.9],
                        [43, 2.5, 1.2, 0.92],
                        [36, 4.0, 1.5, 0.94],
                        [39, 5.75, 1.0, 0.9],
                        [31, 7.0, 0.8, 0.88],
                    ],
                },
                {
                    "r": "chords",
                    "n": "Dark Piano",
                    "p": "grand-piano",
                    "nt": [
                        [48, 0.0, 3.5, 0.72],
                        [51, 0.0, 3.5, 0.7],
                        [55, 0.0, 3.5, 0.72],
                        [43, 4.0, 3.5, 0.7],
                        [46, 4.0, 3.5, 0.68],
                        [50, 4.0, 3.5, 0.7],
                    ],
                },
                {
                    "r": "lead",
                    "n": "Solo Violin",
                    "p": "solo-violin",
                    "nt": [
                        [60, 0.5, 1.0, 0.82],
                        [63, 2.0, 1.0, 0.78],
                        [67, 3.0, 0.75, 0.8],
                        [60, 4.5, 1.0, 0.85],
                        [65, 5.75, 0.75, 0.78],
                        [67, 6.75, 1.0, 0.84],
                    ],
                },
            ],
        }
    )


def test_auto_provider_chain_order_openai_then_gemini_then_fallback() -> None:
    cfg = Settings(
        _env_file=None,
        llm_provider="auto",
        openai_api_key=_fake_openai_key("chain"),
        gemini_api_key=_fake_gemini_key("chain"),
        openai_beat_model="gpt-6.2-sol",
    )
    chain = select_beat_fill_providers(cfg)
    assert [p.name for p in chain] == [
        "openai:gpt-6.2-sol",
        "gemini:gemini-3.5-flash-lite",
        FALLBACK_PROVIDER_NAME,
    ]


def test_beat_openai_success_compact_params_and_token_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=_fake_openai_key("live"),
        gemini_api_key=_fake_gemini_key("live"),
    )
    captured_requests: list[tuple[str, dict[str, Any]]] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        captured_requests.append((url, kwargs))
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": _compact_ai_beat_json()}}],
                "usage": {
                    "prompt_tokens": 295,
                    "completion_tokens": 180,
                    "total_tokens": 475,
                },
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "dark cinematic trap beat with violin",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "openai:gpt-6.2-sol"
    assert data["model"] == "gpt-6.2-sol"
    assert data["used_fallback"] is False
    assert data["fallback_reason"] is None
    assert data["usage"] == {
        "prompt_tokens": 295,
        "completion_tokens": 180,
        "total_tokens": 475,
        "reasoning_tokens": 0,
    }
    assert len(data["parts"]) == 6
    preset_ids = {p["instrument_json"]["presetId"] for p in data["parts"]}
    assert {
        "kick-trap",
        "snare-trap",
        "hat-trap-closed",
        "trap-808",
        "grand-piano",
        "solo-violin",
    } == preset_ids

    # Verify structured-output request settings & token caps
    assert len(captured_requests) == 1
    url, req_kwargs = captured_requests[0]
    assert "api.openai.com" in url
    body = req_kwargs["json"]
    assert body["model"] == "gpt-6.2-sol"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["max_completion_tokens"] == 6144
    assert body["reasoning_effort"] == "low"
    assert "max_tokens" not in body
    assert "temperature" not in body
    assert len(body["messages"][1]["content"]) < 3200


def test_beat_cross_provider_failover_openai_to_gemini_on_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=_fake_openai_key("failover"),
        gemini_api_key=_fake_gemini_key("failover"),
    )
    gemini_payloads: list[dict[str, Any]] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        request = httpx.Request("POST", url)
        if "api.openai.com" in url:
            return httpx.Response(429, request=request, json={"error": "rate limited"})
        gemini_payloads.append(kwargs["json"])
        return httpx.Response(
            200,
            request=request,
            json={
                "candidates": [{"content": {"parts": [{"text": _compact_ai_beat_json()}]}}],
                "usageMetadata": {
                    "promptTokenCount": 280,
                    "candidatesTokenCount": 190,
                    "totalTokenCount": 470,
                },
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "dark trap beat",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "gemini:gemini-3.5-flash-lite"
    assert data["model"] == "gemini-3.5-flash-lite"
    assert data["used_fallback"] is False
    assert data["fallback_reason"] is not None
    assert "openai" in data["fallback_reason"].lower()
    assert data["usage"] == {
        "prompt_tokens": 280,
        "completion_tokens": 190,
        "total_tokens": 470,
        "reasoning_tokens": 0,
    }
    assert any("failed over to gemini:gemini-3.5-flash-lite" in w for w in data["warnings"])

    assert len(gemini_payloads) == 1
    gbody = gemini_payloads[0]
    assert "systemInstruction" in gbody
    assert gbody["generationConfig"]["responseMimeType"] == "application/json"
    assert gbody["generationConfig"]["maxOutputTokens"] == 6144
    assert gbody["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
    assert "temperature" not in gbody["generationConfig"]


def test_beat_failover_chain_openai_invalid_json_then_gemini_403_to_fallback_no_key_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_openai = _fake_openai_key("failover-leak")
    fake_gemini = _fake_gemini_key("FailoverLeak")
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=fake_openai,
        gemini_api_key=fake_gemini,
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        if "api.openai.com" in url:
            request = httpx.Request("POST", url)
            return httpx.Response(
                200,
                request=request,
                json={"choices": [{"message": {"content": "{not valid json"}}]},
            )
        full_url = f"{url}?key={kwargs.get('params', {}).get('key', '')}"
        request = httpx.Request("POST", full_url)
        return httpx.Response(403, request=request, json={"error": "API key invalid"})

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "chill lofi piano beat",
            "genre": "lofi",
            "key": "A minor",
            "bpm": 85,
            "bars": 2,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == FALLBACK_PROVIDER_NAME
    assert data["model"] is None
    assert data["used_fallback"] is True
    assert data["fallback_reason"] is not None
    assert "openai:" in data["fallback_reason"]
    assert "gemini: HTTP 403" in data["fallback_reason"]
    raw_text = json.dumps(data)
    assert fake_openai not in raw_text
    assert fake_gemini not in raw_text

    # In-memory /api/ai/status should reflect both observed failures safely
    status_resp = client.get("/api/ai/status")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    by_provider = {p["provider"]: p for p in status_data["providers"]}
    assert by_provider["openai"]["last_ok"] is False
    assert by_provider["gemini"]["last_ok"] is False
    assert "HTTP 403" in (by_provider["gemini"]["last_error"] or "")
    assert fake_gemini not in status_resp.text


def test_melody_cross_provider_failover_and_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=_fake_openai_key("melody"),
        gemini_api_key=_fake_gemini_key("melody"),
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        request = httpx.Request("POST", url)
        if "api.openai.com" in url:
            raise httpx.ReadTimeout("openai timed out")
        return httpx.Response(
            200,
            request=request,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "nt": [
                                                [60, 0.0, 0.75, 0.85],
                                                [63, 1.0, 0.75, 0.8],
                                                [67, 2.0, 1.5, 0.9],
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 95,
                    "candidatesTokenCount": 55,
                    "totalTokenCount": 150,
                },
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/melody",
        json={"prompt": "dark lead hook", "key": "C minor", "bpm": 140, "bars": 2},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "gemini:gemini-3.5-flash-lite"
    assert data["model"] == "gemini-3.5-flash-lite"
    assert data["used_fallback"] is False
    assert data["fallback_reason"] is not None
    assert "openai" in data["fallback_reason"].lower()
    assert data["usage"]["total_tokens"] == 150
    assert len(data["notes"]) == 3


def test_ai_status_and_test_endpoints_minimal_tokens_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_openai = _fake_openai_key("status")
    fake_gemini = _fake_gemini_key("Status")
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=fake_openai,
        gemini_api_key=fake_gemini,
    )

    # Initial status: configured booleans only, never raw keys
    st0 = client.get("/api/ai/status")
    assert st0.status_code == 200
    body0 = st0.json()
    assert body0["llm_provider"] == "auto"
    assert body0["openai_configured"] is True
    assert body0["gemini_configured"] is True
    assert fake_openai not in st0.text
    assert fake_gemini not in st0.text

    ping_payloads: list[tuple[str, dict[str, Any]]] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        ping_payloads.append((url, kwargs["json"]))
        if "api.openai.com" in url:
            request = httpx.Request("POST", url)
            return httpx.Response(
                200,
                request=request,
                json={"choices": [{"message": {"content": "OK"}}]},
            )
        full_url = f"{url}?key={kwargs.get('params', {}).get('key', '')}"
        request = httpx.Request("POST", full_url)
        return httpx.Response(403, request=request, json={"error": "denied"})

    _patch_external_post(monkeypatch, _handler)

    test_resp = client.post("/api/ai/test", json={"provider": "all"})
    assert test_resp.status_code == 200
    results = {r["provider"]: r for r in test_resp.json()["results"]}
    assert results["openai"]["ok"] is True
    assert results["openai"]["model"] == "gpt-6-luna"
    assert results["openai"]["error"] is None
    assert results["openai_beat"]["ok"] is True
    assert results["openai_beat"]["model_requested"] == "gpt-6.2-sol"
    assert results["gemini"]["ok"] is False
    assert results["gemini"]["model"] == "gemini-3.5-flash-lite"
    assert "HTTP 403" in (results["gemini"]["error"] or "")
    assert results["gemini"]["http_status"] == 403
    assert fake_gemini not in test_resp.text
    assert fake_openai not in test_resp.text

    # Cheap Luna ping + beat-shaped Sol probe + Gemini ping
    assert len(ping_payloads) == 3
    openai_bodies = [b for u, b in ping_payloads if "api.openai.com" in u]
    assert len(openai_bodies) == 2
    cheap_body = next(b for b in openai_bodies if b.get("max_completion_tokens") == 8)
    beat_body = next(b for b in openai_bodies if b.get("max_completion_tokens") == 384)
    gemini_body = next(b for u, b in ping_payloads if "googleapis.com" in u)
    assert cheap_body["reasoning_effort"] == "none"
    assert beat_body["model"] == "gpt-6.2-sol"
    assert beat_body["reasoning_effort"] == "low"
    assert beat_body["response_format"]["type"] == "json_schema"
    assert beat_body["response_format"]["json_schema"]["strict"] is True
    assert gemini_body["generationConfig"]["maxOutputTokens"] == 8

    # /api/ai/status now reflects the test outcomes
    st1 = client.get("/api/ai/status").json()
    by_p = {p["provider"]: p for p in st1["providers"]}
    assert by_p["openai"]["last_ok"] is True
    assert by_p["openai_beat"]["last_ok"] is True
    assert by_p["gemini"]["last_ok"] is False
    assert by_p["gemini"]["last_checked_at"] is not None
    assert st1["last_beat_ok"] is True


@pytest.mark.parametrize(
    ("genre", "key", "bpm", "expected_presets"),
    [
        ("trap", "C minor", 140, {"kick-trap", "trap-808"}),
        ("lofi", "A minor", 84, {"lofi-felt-piano"}),
        ("house", "F minor", 124, {"kick-house", "moog-analog-sub"}),
        ("boom_bap", "D minor", 92, {"kick-boombap"}),
        ("pop", "G major", 118, {"kick-house", "bright-pop-piano"}),
        ("rnb", "Eb major", 96, {"electric-rhodes"}),
        ("edm", "F# minor", 128, {"kick-house", "supersaw-lead"}),
    ],
)
def test_musical_validity_across_all_genres(
    genre: str,
    key: str,
    bpm: int,
    expected_presets: set[str],
) -> None:
    analyzer = ProjectContextAnalyzer()
    ctx = analyzer.analyze(key=key, bpm=bpm, bar_start=0, bar_end=2)
    req = BeatFillRequest(
        mode="beat",
        prompt=f"authentic {genre} beat",
        genre=genre,
        key=key,
        bpm=bpm,
        bars=2,
        time_signature="4/4",
        scale_lock=True,
        target_roles=["drums", "bass", "chords", "lead"],
        context=ctx,
    )
    res = BeatFillService(RuleBasedMockBeatFillProvider()).generate(req)

    assert res.provider == FALLBACK_PROVIDER_NAME
    assert res.step_count == 32
    assert len(res.parts) >= 5

    # Every part must have a valid PR #17 presetId
    used_presets: set[str] = set()
    for part in res.parts:
        preset_id = part["instrument_json"].get("presetId")
        assert preset_id in PRESET_CATALOG, f"Unknown presetId {preset_id!r} for {genre}"
        used_presets.add(str(preset_id))

    assert expected_presets.issubset(used_presets)

    # Scale lock check on every melodic role
    scale_pcs = set(ctx.scale_pitch_classes)
    for part in res.parts:
        if part["role"] in ("bass", "chords", "lead", "pad", "arp"):
            assert len(part["notes"]) > 0
            for note in part["notes"]:
                assert (int(note["pitch"]) % 12) in scale_pcs

    # Kick-808 alignment check for Trap (bass hits on kick downbeats)
    if genre == "trap":
        kick = next(p for p in res.parts if p["role"] == "drums" and "kick" in p["name"].lower())
        bass = next(p for p in res.parts if p["role"] == "bass")
        kick_beats = {i * 0.25 for i, s in enumerate(kick["steps"]) if s["active"]}
        bass_starts = {round(float(n["start"]), 2) for n in bass["notes"]}
        assert len(kick_beats.intersection(bass_starts)) >= 2

    # Velocity variation (not robotic uniform values)
    all_drum_vels = [
        float(s["velocity"])
        for p in res.parts
        if p["role"] == "drums"
        for s in p["steps"]
        if s["active"]
    ]
    assert len(set(round(v, 2) for v in all_drum_vels)) >= 4


def test_compact_prompt_is_lean_and_sanitizes_hallucinated_samples() -> None:
    analyzer = ProjectContextAnalyzer()
    ctx = analyzer.analyze(key="C minor", bpm=140, bar_start=0, bar_end=2)
    req = BeatFillRequest(
        mode="beat",
        prompt="dark violin trap beat",
        genre="trap",
        key="C minor",
        bpm=140,
        bars=2,
        time_signature="4/4",
        scale_lock=True,
        target_roles=["drums", "bass", "chords", "lead"],
        context=ctx,
    )
    prompt = _build_beat_fill_prompt(req)
    assert len(prompt) < 2800  # Lean producer prompt with catalog + hard constraints
    assert "trap-808" in prompt

    raw_with_bad_sample = json.dumps(
        {
            "name": "Sanitized",
            "parts": [
                {
                    "role": "drums",
                    "name": "Kick",
                    "kind": "sampler",
                    "instrument_json": {"sampleUrl": "/samples/nonexistent-hallucinated.wav"},
                    "s": [[0, 0.95], [8, 0.9]],
                },
                {
                    "role": "bass",
                    "name": "808",
                    "p": "not-a-real-preset",
                    "nt": [[37, 0.0, 1.5, 0.9]],  # C# -> should snap to C minor scale
                },
            ],
        }
    )
    normalized, _warnings = validate_and_normalize_beat_fill(
        raw_with_bad_sample,
        bars=req.bars,
        time_signature=req.time_signature,
        scale_pcs=ctx.scale_pitch_classes,
        scale_lock=True,
        genre=req.genre,
        prompt=req.prompt,
    )
    parts = normalized["parts"]
    assert parts[0]["instrument_json"]["sampleUrl"] == "/samples/kick-808.wav"
    assert parts[0]["instrument_json"]["presetId"] == "kick-trap"
    assert parts[1]["instrument_json"]["presetId"] in PRESET_CATALOG
    assert (parts[1]["notes"][0]["pitch"] % 12) in ctx.scale_pitch_classes


def test_drake_calabasas_violin_solo_full_song_arrangement_and_mix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression test: Drake late-night 4pm in Calabasas violin solo prompt.

    Verifies:
    - Slow OVO half-time tempo (70-85 BPM), minor key, ovo_late_night style profile
    - Named Solo Violin preset (not synth) with Reverb (15) & Delay (16) sends
    - Lowpassed Rhodes/felt piano keys + gliding/saturated 808 with saturation & limiter
    - Zero chiptune-square / square waveform anywhere
    - Full-song arrangement: >= 32 bars, >= 4 distinct sections, a real beat switch
      (changing drum pattern + 808 rhythm while staying in key), and different active layers
      across Intro / Verse / Hook / Beat Switch / Outro
    """
    client, _db = _make_client(
        monkeypatch,
        llm_provider="mock",
        openai_api_key=None,
        gemini_api_key=None,
    )
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "Drake type late night beat sounding like 4pm in Calabasas, violin solo",
            "genre": "hiphop",
            "bars": 4,
            "song_bars": 48,
            "include_bass": True,
            "include_melody": True,
            "scale_lock": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()

    # 1. Style, Tempo & Minor Key
    assert data["style_profile"] == "ovo_late_night"
    assert 70 <= data["suggested_bpm"] <= 85
    assert "minor" in data["suggested_key"].lower()

    parts = data["parts"]
    # 2. Zero chiptune or harsh square waveforms anywhere
    for part in parts:
        pid = part["instrument_json"].get("presetId")
        assert pid in PRESET_CATALOG
        assert pid != "chiptune-square"
        assert str(part["instrument_json"].get("waveform", "")).lower() != "square"
        assert 1 <= part["mixer_insert_index"] <= 14

    # 3. Solo Violin lead with reverb & delay sends
    lead = next(p for p in parts if p["role"] == "lead")
    assert lead["instrument_json"]["presetId"] == "solo-violin"
    assert len(lead["notes"]) >= 8
    lead_send_targets = {s["target_insert_index"] for s in lead["sends"]}
    assert 15 in lead_send_targets  # Reverb Send
    assert 16 in lead_send_targets  # Delay Send

    # 4. Keys (Rhodes / felt piano) with lowpass filter FX
    chords = next(p for p in parts if p["role"] == "chords")
    assert chords["instrument_json"]["presetId"] in {"electric-rhodes", "lofi-felt-piano"}
    assert any(
        fx["type"] == "filter" and fx.get("params", {}).get("filterType") == "lowpass"
        for fx in chords["effects"]
    )

    # 5. Gliding/heavy 808 with saturation + limiter FX and strong sub volume
    bass = next(p for p in parts if p["role"] == "bass")
    assert bass["instrument_json"]["presetId"] in {"glide-808", "saturated-808"}
    assert bass["volume"] >= 0.90
    bass_fx_types = {fx["type"] for fx in bass["effects"]}
    assert "distortion" in bass_fx_types
    assert "limiter" in bass_fx_types

    # 6. Sparse nocturnal hi-hats (not wall-to-wall 64/64 spam)
    hat_parts = [
        p
        for p in parts
        if p["role"] == "drums" and "hat" in p["name"].lower() and "open" not in p["name"].lower()
    ]
    assert len(hat_parts) >= 1
    active_hat_steps = sum(1 for st in hat_parts[0]["steps"] if st["active"])
    assert 12 <= active_hat_steps <= 36

    # 7. Full-song arrangement: >= 32 bars, >= 4 sections, beat switch, contrasting layers
    assert data["total_bars"] >= 32
    sections = data["arrangement_sections"]
    assert len(sections) >= 4
    section_names = [s["name"] for s in sections]
    assert len(set(section_names)) >= 4
    assert sum(s["bars"] for s in sections) == data["total_bars"]

    # Distinct active layer combinations across sections
    layer_signatures = {tuple(sorted(s["active_roles"])) for s in sections}
    assert len(layer_signatures) >= 3

    intro = next(s for s in sections if s["section_kind"] == "intro")
    verse1 = next(s for s in sections if s["section_kind"] == "verse")
    hook = next(s for s in sections if s["section_kind"] == "chorus")
    beat_switch = next(s for s in sections if s["section_kind"] == "beat_switch")
    outro = next(s for s in sections if s["section_kind"] == "outro")

    # Intro strips bass/lead; Verse omits lead so vocals breathe; Hook brings full violin solo
    assert "bass" not in intro["active_roles"]
    assert "lead" not in verse1["active_roles"]
    assert "lead" in hook["active_roles"]
    assert "drums" in hook["active_roles"]
    assert "bass" not in outro["active_roles"]

    # Beat switch MUST change both drum pattern AND 808 rhythm while remaining 100% in key
    scale_pcs = set(data["context"]["scale_pitch_classes"])
    hook_drum_sig = [
        [i for i, st in enumerate(pd["steps"]) if st["active"]]
        for pd in hook["parts_data"]
        if pd["role"] == "drums"
    ]
    switch_drum_sig = [
        [i for i, st in enumerate(pd["steps"]) if st["active"]]
        for pd in beat_switch["parts_data"]
        if pd["role"] == "drums"
    ]
    assert switch_drum_sig != hook_drum_sig

    hook_bass_starts = [
        round(float(n["start"]), 2)
        for pd in hook["parts_data"]
        if pd["role"] == "bass"
        for n in pd["notes"]
    ]
    switch_bass_notes = [
        n for pd in beat_switch["parts_data"] if pd["role"] == "bass" for n in pd["notes"]
    ]
    switch_bass_starts = [round(float(n["start"]), 2) for n in switch_bass_notes]
    assert switch_bass_starts != hook_bass_starts
    assert len(switch_bass_notes) >= 4
    for n in switch_bass_notes:
        assert (int(n["pitch"]) % 12) in scale_pcs


def test_llm_named_instrument_override_and_anti_chiptune(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if an LLM returns chiptune-square or wrong synth for a violin solo prompt,
    post-validation MUST enforce solo-violin and block square waves."""
    client, _db = _make_client(
        monkeypatch,
        llm_provider="openai",
        openai_api_key=_fake_openai_key("override"),
    )

    bad_llm_json = json.dumps(
        {
            "name": "Wrong Synth Beat",
            "swing": 0.12,
            "parts": [
                {
                    "r": "drums",
                    "n": "Kick",
                    "p": "kick-trap",
                    "s": [
                        [0, 0.95],
                        [10, 0.88],
                        [16, 0.94],
                        [22, 0.7],
                        [26, 0.86],
                        [32, 0.95],
                        [38, 0.72],
                        [42, 0.88],
                        [48, 0.94],
                        [51, 0.68],
                        [58, 0.86],
                    ],
                },
                {
                    "r": "drums",
                    "n": "Snare",
                    "p": "snare-lofi",
                    "s": [[8, 0.9], [24, 0.88], [40, 0.9], [55, 0.4], [56, 0.86]],
                },
                {
                    "r": "bass",
                    "n": "Weak Bass",
                    "p": "pluck-synth-bass",
                    "nt": [
                        [41, 0.0, 2.0, 0.85],
                        [36, 4.0, 2.0, 0.9],
                        [41, 8.0, 2.0, 0.88],
                        [33, 12.0, 2.5, 0.92],
                    ],
                },
                {
                    "r": "chords",
                    "n": "Keys",
                    "p": "electric-rhodes",
                    "nt": [
                        [53, 0.0, 3.5, 0.72],
                        [56, 0.0, 3.5, 0.7],
                        [48, 4.0, 3.5, 0.7],
                        [51, 4.0, 3.5, 0.68],
                        [53, 8.0, 3.5, 0.72],
                        [60, 8.0, 3.5, 0.7],
                        [48, 12.0, 3.5, 0.68],
                        [53, 12.0, 3.5, 0.66],
                    ],
                },
                {
                    "r": "lead",
                    "n": "8-bit Lead",
                    "p": "chiptune-square",
                    "instrument_json": {"waveform": "square"},
                    "nt": [
                        [65, 0.0, 1.5, 0.84],
                        [68, 2.0, 1.5, 0.8],
                        [60, 4.5, 1.0, 0.78],
                        [65, 6.0, 1.5, 0.82],
                        [72, 8.5, 1.0, 0.86],
                        [68, 10.0, 1.5, 0.8],
                        [65, 12.5, 1.0, 0.78],
                        [60, 14.0, 1.5, 0.84],
                    ],
                },
                {
                    "r": "pad",
                    "n": "Pad",
                    "p": "dark-atmospheric-pad",
                    "nt": [
                        [53, 0.0, 4.0, 0.6],
                        [48, 4.0, 4.0, 0.58],
                        [53, 8.0, 4.0, 0.6],
                        [50, 12.0, 4.0, 0.56],
                    ],
                },
            ],
        }
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [{"message": {"content": bad_llm_json}}],
                "usage": {"prompt_tokens": 350, "completion_tokens": 220, "total_tokens": 570},
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "Drake type late night beat sounding like 4pm in Calabasas, violin solo",
            "genre": "hiphop",
            "bars": 4,
            "song_bars": 48,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["used_fallback"] is False
    lead = next(p for p in data["parts"] if p["role"] == "lead")
    bass = next(p for p in data["parts"] if p["role"] == "bass")
    assert lead["instrument_json"]["presetId"] == "solo-violin"
    assert str(lead["instrument_json"].get("waveform", "")).lower() != "square"
    assert bass["instrument_json"]["presetId"] == "glide-808"
    assert data["total_bars"] >= 32
    assert any(s["section_kind"] == "beat_switch" for s in data["arrangement_sections"])


def test_named_piano_and_hard_trap_heavy_808_and_song_lengths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _db = _make_client(monkeypatch, llm_provider="mock")

    # 1. Named piano prompt MUST produce a piano preset (and no chiptune)
    piano_resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "emotional late night piano beat with soft drums",
            "genre": "lofi",
            "bars": 4,
            "song_bars": 32,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert piano_resp.status_code == 200
    piano_data = piano_resp.json()
    chords = next(p for p in piano_data["parts"] if p["role"] == "chords")
    assert chords["instrument_json"]["presetId"] in {
        "grand-piano",
        "lofi-felt-piano",
        "bright-pop-piano",
    }
    assert piano_data["total_bars"] == 32
    assert all(
        p["instrument_json"].get("presetId") != "chiptune-square" for p in piano_data["parts"]
    )

    # 2. Hard trap, heavy 808s -> saturated-808, distortion + limiter, louder deep notes
    trap_resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "hard trap, heavy 808s, dark knocking club beat",
            "genre": "trap",
            "bars": 4,
            "song_bars": 64,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert trap_resp.status_code == 200
    trap_data = trap_resp.json()
    bass = next(p for p in trap_data["parts"] if p["role"] == "bass")
    assert bass["instrument_json"]["presetId"] in {"saturated-808", "glide-808"}
    assert bass["volume"] >= 0.90
    bass_fx = {fx["type"] for fx in bass["effects"]}
    assert {"distortion", "limiter"}.issubset(bass_fx)
    assert max(float(n["duration"]) for n in bass["notes"]) >= 1.4
    assert min(int(n["pitch"]) for n in bass["notes"]) <= 46
    assert trap_data["total_bars"] == 64

    # 3. Single loop mode (song_bars=4) stays compact 4-bar single pattern
    loop_resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "bouncy modern house groove",
            "genre": "house",
            "bars": 4,
            "song_bars": 4,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert loop_resp.status_code == 200
    loop_data = loop_resp.json()
    assert loop_data["total_bars"] == 4
    assert loop_data["arrangement_sections"] == []


def test_context_fill_honors_named_instruments_and_mixer_fx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _db = _make_client(monkeypatch, llm_provider="mock")
    resp = client.post(
        "/api/ai/fill",
        json={
            "prompt": "add soulful violin solo counter-melody and dark pad",
            "genre": "rnb",
            "key": "F minor",
            "bpm": 80,
            "fill_mode": "vertical",
            "bar_start": 0,
            "bar_end": 4,
            "target_roles": ["lead", "pad"],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    by_role = {p["role"]: p for p in data["parts"]}
    assert by_role["lead"]["instrument_json"]["presetId"] == "solo-violin"
    assert any(s["target_insert_index"] == 15 for s in by_role["lead"]["sends"])
    assert by_role["pad"]["instrument_json"]["presetId"] == "dark-atmospheric-pad"
    assert any(s["target_insert_index"] == 15 for s in by_role["pad"]["sends"])


def test_security_audit_failed_generation_and_quota_persist_in_separate_transactions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit (a): failed AI generations and quota charges commit outside the rolled-back tx."""
    from sqlalchemy.orm import Session as SqlAlchemySession

    from musico_api.models import AiGeneration

    class _TrackedSession(SqlAlchemySession):
        def __init__(self, label: str) -> None:
            self.label = label
            self.added_rows: list[object] = []
            self.committed = False
            self.rolled_back = False

        def add(self, instance: object, _warn: bool = True) -> None:
            del _warn
            self.added_rows.append(instance)

        def flush(self, objects: Any = None) -> None:
            del objects

    request_sessions: list[_TrackedSession] = []
    separate_sessions: list[_TrackedSession] = []
    quota_sessions: list[_TrackedSession] = []

    def _fake_open_rls_session(user_id: uuid.UUID, settings: Settings | None = None):
        del user_id, settings
        sess = _TrackedSession("separate")
        separate_sessions.append(sess)
        try:
            yield sess
        except BaseException:
            sess.rolled_back = True
            raise
        else:
            sess.committed = True

    def _fake_request_db():
        sess = _TrackedSession("request")
        request_sessions.append(sess)
        try:
            yield sess
        except BaseException:
            sess.rolled_back = True
            raise
        else:
            sess.committed = True

    class _AlwaysFailingProvider:
        name = "openai:gpt-4o-mini"

        def generate_raw_json(self, req: Any, retry_feedback: str | None = None) -> str:
            del req, retry_feedback
            raise RuntimeError("upstream HTTP 503")

    cfg = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key=_fake_openai_key("separate-tx"),
        database_url="postgresql://user:pass@localhost:5432/musico_test",
    )
    app = create_app(cfg)
    fake_user = AuthenticatedUser(id=uuid.uuid4(), email="audit@musico.dev")
    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_authed_db] = _fake_request_db
    app.state.beat_fill_provider_override = _AlwaysFailingProvider()

    monkeypatch.setattr(ai_router, "open_rls_session", _fake_open_rls_session)

    def _fake_consume(db: Any, owner_id: uuid.UUID, daily_limit: int) -> QuotaStatus:
        del owner_id
        quota_sessions.append(db)
        return QuotaStatus(date=date(2026, 12, 3), used=1, limit=daily_limit)

    monkeypatch.setattr(ai_router, "consume_generation_quota", _fake_consume)

    client = TestClient(app, raise_server_exceptions=False)
    resp = client.post(
        "/api/ai/beat",
        json={"prompt": "dark trap beat", "genre": "trap", "bars": 2},
    )
    assert resp.status_code == 502

    # Quota was consumed in its own committed separate transaction (not request_sessions[0])
    assert len(quota_sessions) == 1
    assert quota_sessions[0] is separate_sessions[0]
    assert separate_sessions[0].committed is True
    assert separate_sessions[0].rolled_back is False

    # Failed AiGeneration row was persisted in a second committed separate transaction
    assert len(separate_sessions) == 2
    assert separate_sessions[1].committed is True
    assert separate_sessions[1].rolled_back is False
    failed_rows = [r for r in separate_sessions[1].added_rows if isinstance(r, AiGeneration)]
    assert len(failed_rows) == 1
    assert failed_rows[0].valid is False
    assert failed_rows[0].kind == "beat"
    assert request_sessions[0].added_rows == []


def test_security_audit_422_returns_fixed_safe_messages_without_leaking_provider_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit (b): ValueError paths return fixed messages, never raw provider/secret text."""
    leaked_openai = _fake_openai_key("leak")
    leaked_gemini = _fake_gemini_key("Leak")
    leaked_secret = f"Bearer {leaked_openai} key={leaked_gemini}"

    class _InvalidBeatProvider:
        name = "openai:gpt-4o-mini"

        def generate_raw_json(self, req: Any, retry_feedback: str | None = None) -> str:
            del req, retry_feedback
            raise ValueError(f"Provider exploded with {leaked_secret}")

    client, fake_db = _make_client(
        monkeypatch, llm_provider="openai", openai_api_key=_fake_openai_key("safe-422")
    )
    client.app.state.beat_fill_provider_override = _InvalidBeatProvider()
    client.app.state.melody_provider_override = _InvalidBeatProvider()

    beat_resp = client.post(
        "/api/ai/beat",
        json={"prompt": "trap beat", "genre": "trap", "bars": 2},
    )
    assert beat_resp.status_code == 422
    assert beat_resp.json()["detail"] == (
        "AI beat provider returned an invalid response. Please try again."
    )
    assert leaked_openai not in beat_resp.text and leaked_gemini not in beat_resp.text

    fill_resp = client.post(
        "/api/ai/fill",
        json={
            "prompt": "add bass",
            "genre": "trap",
            "bar_start": 0,
            "bar_end": 2,
            "target_roles": ["bass"],
        },
    )
    assert fill_resp.status_code == 422
    assert fill_resp.json()["detail"] == (
        "AI context fill provider returned an invalid response. Please try again."
    )
    assert leaked_openai not in fill_resp.text

    melody_resp = client.post(
        "/api/ai/melody",
        json={"prompt": "synth hook", "key": "C minor", "bpm": 120, "bars": 2},
    )
    assert melody_resp.status_code == 422
    assert melody_resp.json()["detail"] == (
        "AI melody provider returned an invalid response. Please try again."
    )
    assert leaked_openai not in melody_resp.text

    chords_resp = client.post(
        "/api/ai/chords",
        json={"key": "NotARealKey###", "mood": "dark", "bars": 4},
    )
    assert chords_resp.status_code == 422
    assert chords_resp.json()["detail"] == (
        "Invalid key or chord progression parameters. Please check key, mood, and bars."
    )
    # Recorded failure telemetry must also never contain raw exception secrets
    for row in fake_db.added:
        meta = getattr(row, "metadata_json", {}) or {}
        assert leaked_openai not in json.dumps(meta)


def test_security_audit_project_id_ownership_enforced_before_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit (c): /api/ai/beat and /api/ai/fill verify project_id ownership before quota/AI."""
    owned_pid = uuid.uuid4()
    other_pid = uuid.uuid4()
    quota_calls = 0

    class _OwnershipDbSession(_FakeDbSession):
        def scalar(self, stmt: Any) -> uuid.UUID | None:
            params = stmt.compile().params.values()
            return owned_pid if owned_pid in params else None

    cfg = Settings(_env_file=None, llm_provider="mock")
    app = create_app(cfg)
    fake_user = AuthenticatedUser(id=uuid.uuid4(), email="owner@musico.dev")
    fake_db = _OwnershipDbSession()
    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_authed_db] = lambda: fake_db

    def _counting_quota(db: Any, owner_id: uuid.UUID, daily_limit: int) -> QuotaStatus:
        nonlocal quota_calls
        del db, owner_id
        quota_calls += 1
        return QuotaStatus(date=date(2026, 12, 3), used=quota_calls, limit=daily_limit)

    monkeypatch.setattr(ai_router, "consume_generation_quota", _counting_quota)
    client = TestClient(app, raise_server_exceptions=False)

    # Foreign project_id -> 404 and quota is NOT charged
    r_beat_404 = client.post(
        "/api/ai/beat",
        json={"prompt": "trap", "genre": "trap", "project_id": str(other_pid)},
    )
    assert r_beat_404.status_code == 404
    assert r_beat_404.json()["detail"] == "Project not found."

    r_fill_404 = client.post(
        "/api/ai/fill",
        json={
            "prompt": "add drums",
            "genre": "trap",
            "bar_start": 0,
            "bar_end": 2,
            "target_roles": ["drums"],
            "project_id": str(other_pid),
        },
    )
    assert r_fill_404.status_code == 404
    assert quota_calls == 0
    assert fake_db.added == []

    # Owned project_id -> 200 and quota IS charged
    r_beat_ok = client.post(
        "/api/ai/beat",
        json={"prompt": "trap", "genre": "trap", "project_id": str(owned_pid)},
    )
    assert r_beat_ok.status_code == 200
    assert quota_calls == 1
    assert len(fake_db.added) == 1


def test_security_audit_redaction_and_outbound_limits() -> None:
    """Audit (d) & (e): shared redaction scrubs tokens/headers; outbound calls enforce size caps."""
    from musico_api.providers.provider_status import (
        _BoundedByteStream,
        build_provider_client,
        read_bounded_json,
        sanitize_error_text,
    )

    fake_gemini = _fake_gemini_key("SuperSecret")
    fake_openai = _fake_openai_key("proj-abcdef")
    fake_basic = base64.b64encode(b"user:pass").decode("ascii")
    fake_jwt = ".".join(
        (
            base64.urlsafe_b64encode(b'{"alg":"HS256"}').decode("ascii").rstrip("="),
            base64.urlsafe_b64encode(b'{"sub":"12345"}').decode("ascii").rstrip("="),
            "sig" + "0" * 12,
        )
    )
    sample = (
        f"POST https://generativelanguage.googleapis.com/v1beta?key={fake_gemini} "
        f"Authorization: Bearer {fake_openai} "
        f"Authorization=Basic {fake_basic} "
        f"jwt={fake_jwt}"
    )
    scrubbed = sanitize_error_text(sample)
    assert fake_gemini not in scrubbed
    assert fake_openai not in scrubbed
    assert fake_basic not in scrubbed
    assert fake_jwt.split(".")[0] not in scrubbed

    # Client sets per-stage timeouts and disables redirects
    with build_provider_client(15.0, max_bytes=1024) as client:
        assert client.follow_redirects is False
        assert client.timeout.connect == 5.0
        assert client.timeout.read == 15.0
        assert client.timeout.write == 15.0
        assert client.timeout.pool == 5.0

    # Oversized Content-Length rejected
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    big_cl_resp = httpx.Response(
        200,
        request=req,
        headers={"content-length": "9999999"},
        content=b"{}",
    )
    with pytest.raises(RuntimeError, match="size limit"):
        read_bounded_json(big_cl_resp, max_bytes=1024)

    # Oversized body content rejected
    big_body_resp = httpx.Response(200, request=req, content=b"{" + b" " * 2048 + b"}")
    with pytest.raises(RuntimeError, match="size limit"):
        read_bounded_json(big_body_resp, max_bytes=1024)

    # Oversized chunked byte stream aborted during iteration
    class _ChunkedStream(httpx.SyncByteStream):
        def __init__(self) -> None:
            self.closed = False

        def __iter__(self):
            yield b"a" * 600
            yield b"b" * 600

        def close(self) -> None:
            self.closed = True

    raw_stream = _ChunkedStream()
    bounded = _BoundedByteStream(raw_stream, max_bytes=1024)
    with pytest.raises(RuntimeError, match="size limit"):
        list(bounded)
    assert raw_stream.closed is True


def test_beat_maker_accepts_long_multiline_prompt_with_boom_bap_and_two_bars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: 1000+ char multi-line Beat Prompt with boom_bap + bars=2 must not 422."""
    long_prompt = (
        "Create a Drake-style late-night nocturnal beat with an emotional atmospheric mood.\n"
        "Start with warm filtered Rhodes electric piano chords drenched in lush stereo reverb,\n"
        "layered underneath a moody haunting vocal chop choir pad that swells into the hook.\n"
        "Bring in an expressive, lyrical solo violin melody that weaves around the chord tones\n"
        "with subtle vibrato, dramatic rests, and high-register emotional phrasing in the chorus.\n"
        "Add an airy synth flute counter-melody echoing the violin motif in the second half.\n"
        "Anchor the groove with a deep, warm house-style sub bass and knocking low-end pocket\n"
        "paired with crisp dusty boom bap drums, tight snare ghost notes, sparse swung hi-hats,\n"
        "and a clean percussive turnaround fill heading into a moody beat switch breakdown.\n"
        "Keep every instrument locked tightly to the scale with tasteful stereo width, low-pass\n"
        "warmth on the electric keys, subtle vinyl crackle texture in the intro and outro, and\n"
        "plenty of headroom so vocals can sit cleanly right in the center of the final mix.\n"
        "Build clear dynamic contrast across intro, verse, hook, verse two, beat switch, and outro."
    )
    assert len(long_prompt) > 1000

    client, _ = _make_client(monkeypatch, llm_provider="mock")
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": long_prompt,
            "genre": "boom_bap",
            "key": "C major",
            "bpm": 120,
            "bars": 2,
            "time_signature": "4/4",
            "include_bass": True,
            "include_melody": True,
            "scale_lock": True,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["step_count"] == 32
    assert data["total_bars"] == 48
    assert len(data["arrangement_sections"]) >= 5
    assert sum(sec["bars"] for sec in data["arrangement_sections"]) == 48

    presets = {p["instrument_json"].get("presetId") for p in data["parts"]}
    assert "solo-violin" in presets
    assert "electric-rhodes" in presets

    # Ensure the compact LLM prompt builder collapses newlines and stays bounded
    ctx = ProjectContextAnalyzer().analyze(key="F minor", bpm=78, bar_start=0, bar_end=2)
    llm_prompt = _build_beat_fill_prompt(
        BeatFillRequest(
            mode="beat",
            prompt=long_prompt,
            genre="boom_bap",
            key="F minor",
            bpm=78,
            bars=2,
            time_signature="4/4",
            scale_lock=True,
            target_roles=["drums", "bass", "chords", "lead", "pad"],
            context=ctx,
            song_bars=48,
        )
    )
    prompt_lines = [line for line in llm_prompt.splitlines() if line.startswith("Prompt:")]
    assert len(prompt_lines) == 1
    assert len(prompt_lines[0]) <= len("Prompt:") + 240
    # #28 keeps Prompt: snippet bounded; #33 adds Task/Key/Tempo hard-constraint lines.
    assert len(llm_prompt) < 2800


def test_beat_maker_short_song_bars_and_validation_error_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Short song_bars (2 bars) succeed; over-cap or blank prompts return field-level 422."""
    from musico_api.schemas import MAX_AI_PROMPT_CHARS

    client, _ = _make_client(monkeypatch, llm_provider="mock")

    # Explicit 2-bar loop (song_bars=2 without bars) is accepted instead of 422
    short_resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "dusty boom bap drum break with rhodes",
            "genre": "boom_bap",
            "song_bars": 2,
            "include_bass": True,
            "include_melody": True,
            "scale_lock": True,
        },
    )
    assert short_resp.status_code == 200, short_resp.text
    short_data = short_resp.json()
    assert short_data["step_count"] == 32
    assert short_data["total_bars"] == 2
    assert short_data["arrangement_sections"] == []

    # Context Fill also accepts long multi-line prompts
    fill_resp = client.post(
        "/api/ai/fill",
        json={
            "prompt": "Add warm Rhodes chords and tight boom bap drums. " * 25,
            "genre": "boom_bap",
            "bar_start": 0,
            "bar_end": 2,
            "target_roles": ["drums", "bass"],
        },
    )
    assert fill_resp.status_code == 200, fill_resp.text

    # Over-cap prompt returns 422 with structured loc pointing to prompt
    over_cap = client.post(
        "/api/ai/beat",
        json={"prompt": "a" * (MAX_AI_PROMPT_CHARS + 1), "genre": "boom_bap", "bars": 2},
    )
    assert over_cap.status_code == 422
    detail = over_cap.json()["detail"]
    assert isinstance(detail, list)
    assert any("prompt" in err.get("loc", []) for err in detail)

    # Blank whitespace prompt returns 422 pointing to prompt
    blank = client.post(
        "/api/ai/beat",
        json={"prompt": "     ", "genre": "boom_bap", "bars": 2},
    )
    assert blank.status_code == 422
    assert any("prompt" in err.get("loc", []) for err in blank.json()["detail"])


def test_beat_gemini_fenced_json_and_thought_parts_parsed_reliably(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compact = _compact_ai_beat_json()

    # 1. Direct validator tolerates fenced JSON, prose + fenced JSON, and embedded JSON
    fenced_variants = [
        f"```json\n{compact}\n```",
        f"Here is your Boom Bap / Trap beat:\n```json\n{compact}\n```\nEnjoy!",
        f"Sure, here is the pattern:\n{compact}\nHope this helps.",
    ]
    for variant in fenced_variants:
        normalized, _warnings = validate_and_normalize_beat_fill(
            variant,
            bars=2,
            time_signature="4/4",
            scale_pcs=[0, 2, 3, 5, 7, 8, 10],
            scale_lock=True,
            genre="trap",
            prompt="dusty boom bap trap beat",
        )
        assert normalized["pattern_name"] == "Midnight Trap"
        assert len(normalized["parts"]) == 6

    # 2. Full /api/ai/beat Gemini path tolerates thought part + fenced JSON and sums thoughts tokens
    client, _db = _make_client(
        monkeypatch,
        llm_provider="gemini",
        gemini_api_key=_fake_gemini_key("fenced-ok"),
    )
    captured_payloads: list[dict[str, Any]] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        captured_payloads.append(kwargs["json"])
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"thought": True, "text": "planning boom bap groove"},
                                {"text": f"Here is the beat JSON:\n```json\n{compact}\n```"},
                            ]
                        },
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 310,
                    "candidatesTokenCount": 210,
                    "thoughtsTokenCount": 40,
                    "totalTokenCount": 560,
                },
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "Boom Bap meets modern Trap with dusty vinyl drums, deep 808s, dark piano",
            "genre": "trap",
            "key": "C minor",
            "bpm": 92,
            "bars": 2,
            "include_bass": True,
            "include_melody": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "gemini:gemini-3.5-flash-lite"
    assert data["used_fallback"] is False
    assert data["fallback_reason"] is None
    assert data["usage"] == {
        "prompt_tokens": 310,
        "completion_tokens": 250,
        "total_tokens": 560,
        "reasoning_tokens": 40,
    }
    assert len(data["parts"]) == 6
    assert len(captured_payloads) == 1
    gen_cfg = captured_payloads[0]["generationConfig"]
    assert gen_cfg["responseMimeType"] == "application/json"
    assert gen_cfg["maxOutputTokens"] == 6144
    assert gen_cfg["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}


def test_beat_gemini_truncated_max_tokens_falls_back_with_finish_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_gemini = _fake_gemini_key("TruncatedSecret99")
    raw_prompt = (
        "UNIQUE_SECRET_PROMPT_MARKER Boom Bap x Trap hybrid with chopped jazz piano, "
        "crisp hi-hat rolls, crunchy snare, punchy sub-bass, vinyl crackle, and eerie synth lead"
    )
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=None,
        gemini_api_key=fake_gemini,
    )
    calls = 0

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        nonlocal calls
        calls += 1
        del kwargs
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {
                            "parts": [{"text": '{"name":"Boom Bap Cut","p":[{"r":"kick","s":"x...'}]
                        },
                    }
                ]
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": raw_prompt,
            "genre": "trap",
            "key": "C minor",
            "bpm": 92,
            "bars": 2,
            "song_bars": 4,
            "include_bass": True,
            "include_melody": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert calls == 2  # Retries once with a larger maxOutputTokens budget
    assert data["provider"] == "rule-based-fallback"
    assert data["used_fallback"] is True
    reason = data["fallback_reason"] or ""
    assert "gemini:" in reason
    assert "finishReason=MAX_TOKENS" in reason
    serialized = json.dumps(data)
    assert fake_gemini not in serialized
    assert "UNIQUE_SECRET_PROMPT_MARKER" not in serialized


@pytest.mark.parametrize(
    ("gemini_body", "expected_marker"),
    [
        ({"candidates": []}, "EMPTY_CANDIDATES"),
        ({"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}, "blockReason=SAFETY"),
    ],
)
def test_beat_gemini_empty_candidates_falls_back_with_reason_no_leaks(
    monkeypatch: pytest.MonkeyPatch,
    gemini_body: dict[str, Any],
    expected_marker: str,
) -> None:
    fake_gemini = _fake_gemini_key("EmptyCandSecret77")
    raw_prompt = "PRIVATE_PROMPT_TOKEN_8821 dark boom bap trap drums with piano"
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=None,
        gemini_api_key=fake_gemini,
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json=gemini_body)

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": raw_prompt,
            "genre": "trap",
            "key": "C minor",
            "bpm": 90,
            "bars": 2,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "rule-based-fallback"
    assert data["used_fallback"] is True
    reason = data["fallback_reason"] or ""
    assert "gemini:" in reason
    assert expected_marker in reason
    serialized = json.dumps(data)
    assert fake_gemini not in serialized
    assert "PRIVATE_PROMPT_TOKEN_8821" not in serialized


def test_beat_gemini_malformed_json_reports_parse_error_type_no_leaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_gemini = _fake_gemini_key("MalformedSecret55")
    raw_prompt = "SECRET_PROMPT_MARKER_9914 gritty boom bap beat"
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=None,
        gemini_api_key=fake_gemini,
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": "not valid json {broken"}]},
                    }
                ]
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": raw_prompt,
            "genre": "trap",
            "key": "C minor",
            "bpm": 90,
            "bars": 2,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "rule-based-fallback"
    assert data["used_fallback"] is True
    reason = data["fallback_reason"] or ""
    assert "gemini:" in reason
    assert "JSONDecodeError" in reason
    serialized = json.dumps(data)
    assert fake_gemini not in serialized
    assert "SECRET_PROMPT_MARKER_9914" not in serialized


def test_beat_openai_empty_content_length_retries_then_surfaces_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """finish_reason=length + reasoning tokens: empty content, retry, then fallback."""
    fake_openai = _fake_openai_key("EmptyLength99")
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=fake_openai,
        gemini_api_key=None,
    )
    captured_budgets: list[int] = []
    calls = 0

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = kwargs.get("json") or {}
        captured_budgets.append(int(body.get("max_completion_tokens") or 0))
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": "", "refusal": None},
                    }
                ],
                "usage": {
                    "prompt_tokens": 400,
                    "completion_tokens": 2048,
                    "total_tokens": 2448,
                    "completion_tokens_details": {"reasoning_tokens": 2000},
                },
            },
        )

    _patch_external_post(monkeypatch, _handler)

    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "PRIVATE_EMPTY_MARKER dark late night trap loop",
            "genre": "trap",
            "key": "C minor",
            "bpm": 92,
            "bars": 2,
            "song_bars": 4,
            "include_bass": True,
            "include_melody": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "rule-based-fallback"
    assert data["used_fallback"] is True
    reason = data["fallback_reason"] or ""
    assert "openai:" in reason
    assert "empty content" in reason
    assert "finish_reason=LENGTH" in reason
    assert "reasoning_tokens=2000/" in reason
    assert calls == 2
    assert captured_budgets[0] == 6144
    assert captured_budgets[1] == 8192
    assert fake_openai not in json.dumps(data)
    assert "PRIVATE_EMPTY_MARKER" not in json.dumps(data)


def test_beat_openai_empty_then_success_on_retry_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """EmptyContentError on first call recovers when retry uses the larger token budget."""
    client, _db = _make_client(
        monkeypatch,
        llm_provider="openai",
        openai_api_key=_fake_openai_key("RetryBudget"),
        gemini_api_key=None,
    )
    calls = 0
    budgets: list[int] = []

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = kwargs.get("json") or {}
        budgets.append(int(body.get("max_completion_tokens") or 0))
        request = httpx.Request("POST", url)
        if calls == 1:
            return httpx.Response(
                200,
                request=request,
                json={
                    "choices": [{"finish_reason": "length", "message": {"content": ""}}],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 2048,
                        "total_tokens": 2058,
                        "completion_tokens_details": {"reasoning_tokens": 2040},
                    },
                },
            )
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": _compact_ai_beat_json()},
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 400,
                    "total_tokens": 412,
                    "completion_tokens_details": {"reasoning_tokens": 40},
                },
            },
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={
            "prompt": "trap drums and 808",
            "genre": "trap",
            "key": "C minor",
            "bpm": 140,
            "bars": 2,
            "song_bars": 4,
            "include_bass": True,
            "include_melody": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"].startswith("openai:")
    assert data["used_fallback"] is False
    assert calls == 2
    assert budgets[0] == 6144
    assert budgets[1] == 8192
    assert data["usage"]["reasoning_tokens"] == 2080  # 2040 + 40 accumulated


def test_beat_openai_refusal_surfaces_in_fallback_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _db = _make_client(
        monkeypatch,
        llm_provider="auto",
        openai_api_key=_fake_openai_key("RefusalCase"),
        gemini_api_key=None,
    )

    def _handler(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": None, "refusal": "Can't assist with that."},
                    }
                ],
                "usage": {"prompt_tokens": 9, "completion_tokens": 12, "total_tokens": 21},
            },
        )

    _patch_external_post(monkeypatch, _handler)
    resp = client.post(
        "/api/ai/beat",
        json={"prompt": "make a beat", "genre": "trap", "key": "C minor", "bpm": 120, "bars": 2},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["used_fallback"] is True
    reason = data["fallback_reason"] or ""
    assert "empty content" in reason
    assert "refusal" in reason
    assert "Can't assist" not in reason  # never leak model refusal prose


def test_full_song_prompt_asks_for_empty_arrangement_server_side_expand() -> None:
    req = BeatFillRequest(
        mode="beat",
        prompt="late night trap song",
        genre="trap",
        key="C minor",
        bpm=92,
        bars=4,
        time_signature="4/4",
        scale_lock=True,
        target_roles=["drums", "bass", "chords", "lead"],
        song_bars=48,
    )
    prompt = _build_beat_fill_prompt(req)
    assert "return []" in prompt
    assert "server expands" in prompt.lower() or "server expands" in prompt


def test_role_generation_chunks_split_rhythm_and_color() -> None:
    from musico_api.providers.beat_fill import _role_generation_chunks, _should_chunk_beat_request

    chunks = _role_generation_chunks(["drums", "bass", "chords", "lead", "pad"])
    assert chunks[0] == ["drums", "bass"]
    assert ["chords", "lead"] in chunks or chunks[1] == ["chords", "lead"]
    req = BeatFillRequest(
        mode="beat",
        prompt="x",
        genre="trap",
        key="C minor",
        bpm=100,
        bars=4,
        time_signature="4/4",
        scale_lock=True,
        target_roles=["drums", "bass", "chords", "lead"],
        song_bars=48,
    )
    assert _should_chunk_beat_request(req) is True
