from __future__ import annotations

import uuid
from typing import Any

import httpcore
import httpx
import pytest
from fastapi.testclient import TestClient

from musico_api.auth import AuthenticatedUser, get_current_user
from musico_api.config import Settings
from musico_api.main import create_app
from musico_api.providers.provider_status import (
    MAX_ERROR_BODY_BYTES,
    MAX_LLM_OUTPUT_TOKENS,
    ProviderOutputError,
    adjust_openai_payload_after_param_error,
    build_gemini_generation_config,
    build_openai_chat_payload,
    describe_provider_error,
    extract_gemini_response_text,
    is_openai_unsupported_parameter_error,
)


def _fake_openai_key(tag: str) -> str:
    # Concatenate at runtime so static secret scanners ignore the fixture.
    return "sk-" + f"proj-diag{tag}" + ("0" * 16)


def _fake_gemini_key(tag: str) -> str:
    return "AIza" + f"SyDiag{tag}" + ("0" * 20)


def _openai_fixture(suffix: str) -> str:
    return "sk-" + "proj-abc" + suffix


def _make_test_client(
    *,
    openai_api_key: str | None = None,
    gemini_api_key: str | None = None,
    lyria_api_key: str | None = None,
    elevenlabs_api_key: str | None = None,
    openai_model: str | None = None,
    gemini_model: str | None = None,
) -> TestClient:
    kwargs: dict[str, Any] = {
        "_env_file": None,
        "llm_provider": "auto",
        "openai_api_key": openai_api_key,
        "gemini_api_key": gemini_api_key,
        "lyria_api_key": lyria_api_key,
        "elevenlabs_api_key": elevenlabs_api_key,
    }
    if openai_model is not None:
        kwargs["openai_model"] = openai_model
    if gemini_model is not None:
        kwargs["gemini_model"] = gemini_model
    app = create_app(Settings(**kwargs))
    fake_user = AuthenticatedUser(id=uuid.uuid4(), email="diag@musico.dev")
    app.dependency_overrides[get_current_user] = lambda: fake_user
    return TestClient(app, raise_server_exceptions=False)


def _default_openai_models_get(url: str, kwargs: dict[str, Any]) -> httpx.Response:
    del kwargs
    req = httpx.Request("GET", url)
    if "api.openai.com" in url and url.rstrip("/").endswith("/models"):
        return httpx.Response(
            200,
            request=req,
            json={
                "data": [
                    {"id": "gpt-6-luna"},
                    {"id": "gpt-6.2-sol"},
                    {"id": "gpt-4.1-mini"},
                    {"id": "gpt-4.1"},
                    {"id": "gpt-4o-mini"},
                ]
            },
        )
    return httpx.Response(404, request=req, json={"error": {"message": "not mocked"}})


def _patch_httpx(
    monkeypatch: pytest.MonkeyPatch,
    *,
    on_post: Any = None,
    on_get: Any = None,
) -> None:
    if on_post is not None:
        real_post = httpx.Client.post

        def _fake_post(self: httpx.Client, url: Any, *args: Any, **kwargs: Any) -> httpx.Response:
            if not str(url).startswith("https://"):
                return real_post(self, url, *args, **kwargs)
            return on_post(str(url), kwargs)

        monkeypatch.setattr(httpx.Client, "post", _fake_post)

    # OpenAI Test AI Keys now probes GET /v1/models first; default a safe mock.
    effective_get = on_get if on_get is not None else _default_openai_models_get
    real_get = httpx.Client.get

    def _fake_get(self: httpx.Client, url: Any, *args: Any, **kwargs: Any) -> httpx.Response:
        if not str(url).startswith("https://"):
            return real_get(self, url, *args, **kwargs)
        return effective_get(str(url), kwargs)

    monkeypatch.setattr(httpx.Client, "get", _fake_get)


def test_ai_test_401_unauthorized_reports_status_code_message_hint_and_redacts_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_key = _fake_openai_key("401")
    client = _make_test_client(openai_api_key=openai_key)

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        req = httpx.Request("POST", url)
        return httpx.Response(
            401,
            request=req,
            json={
                "error": {
                    "message": f"Incorrect API key provided: {openai_key}.",
                    "type": "invalid_request_error",
                    "code": "invalid_api_key",
                }
            },
        )

    _patch_httpx(monkeypatch, on_post=_post)

    resp = client.post("/api/ai/test", json={"provider": "openai"})
    assert resp.status_code == 200
    assert openai_key not in resp.text

    item = resp.json()["results"][0]
    assert item["ok"] is False
    assert item["http_status"] == 401
    assert item["error_type"] == "invalid_request_error"
    assert item["error_code"] == "invalid_api_key"
    assert "Incorrect API key provided" in (item["error_message"] or "")
    assert "invalid" in (item["hint"] or "").lower()
    assert "HTTP 401" in (item["error"] or "")
    assert "invalid_api_key" in (item["error"] or "")
    assert openai_key not in (item["error"] or "")


def test_ai_test_403_forbidden_reports_status_message_hint_and_redacts_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gemini_key = _fake_gemini_key("403")
    client = _make_test_client(gemini_api_key=gemini_key)

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        full_url = f"{url}?key={kwargs.get('params', {}).get('key', '')}"
        req = httpx.Request("POST", full_url)
        return httpx.Response(
            403,
            request=req,
            json={
                "error": {
                    "code": 403,
                    "message": f"Generative Language API has not been used for key={gemini_key}.",
                    "status": "PERMISSION_DENIED",
                }
            },
        )

    _patch_httpx(monkeypatch, on_post=_post)

    resp = client.post("/api/ai/test", json={"provider": "gemini"})
    assert resp.status_code == 200
    assert gemini_key not in resp.text

    item = resp.json()["results"][0]
    assert item["ok"] is False
    assert item["http_status"] == 403
    assert item["error_type"] == "PERMISSION_DENIED"
    assert "Generative Language API" in (item["error_message"] or "")
    assert "access" in (item["hint"] or "").lower()
    assert "HTTP 403" in (item["error"] or "")
    assert "PERMISSION_DENIED" in (item["error"] or "")


def test_ai_test_404_model_not_found_for_gemini_and_openai(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_key = _fake_openai_key("404")
    gemini_key = _fake_gemini_key("404")
    client = _make_test_client(
        openai_api_key=openai_key,
        gemini_api_key=gemini_key,
        openai_model="gpt-nonexistent",
        gemini_model="gemini-2.5-flash",
    )

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        if "api.openai.com" in url:
            req = httpx.Request("POST", url)
            return httpx.Response(
                404,
                request=req,
                json={
                    "error": {
                        "message": (
                            "The model `gpt-nonexistent` does not exist "
                            "or you do not have access to it."
                        ),
                        "type": "invalid_request_error",
                        "code": "model_not_found",
                    }
                },
            )
        full_url = f"{url}?key={kwargs.get('params', {}).get('key', '')}"
        req = httpx.Request("POST", full_url)
        return httpx.Response(
            404,
            request=req,
            json={
                "error": {
                    "code": 404,
                    "message": "models/gemini-2.5-flash is not found for API version v1beta.",
                    "status": "NOT_FOUND",
                }
            },
        )

    _patch_httpx(monkeypatch, on_post=_post)

    resp = client.post("/api/ai/test", json={"provider": "all"})
    assert resp.status_code == 200
    assert openai_key not in resp.text
    assert gemini_key not in resp.text

    by_provider = {r["provider"]: r for r in resp.json()["results"]}

    oa = by_provider["openai"]
    assert oa["ok"] is False
    assert oa["http_status"] == 404
    assert oa["error_type"] == "invalid_request_error"
    assert oa["error_code"] == "model_not_found"
    assert "gpt-nonexistent" in (oa["error_message"] or "")
    assert "model id" in (oa["hint"] or "").lower()
    assert "HTTP 404" in (oa["error"] or "")

    gem = by_provider["gemini"]
    assert gem["ok"] is False
    assert gem["http_status"] == 404
    assert gem["error_type"] == "NOT_FOUND"
    assert gem["error_code"] is None  # redundant numeric 404 code omitted
    assert "gemini-2.5-flash" in (gem["error_message"] or "")
    assert "model id" in (gem["hint"] or "").lower()
    assert "HTTP 404" in (gem["error"] or "")
    assert "NOT_FOUND" in (gem["error"] or "")


def test_ai_test_429_quota_and_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    openai_key = _fake_openai_key("429")
    gemini_key = _fake_gemini_key("429")
    client = _make_test_client(openai_api_key=openai_key, gemini_api_key=gemini_key)

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        req = httpx.Request("POST", url)
        if "api.openai.com" in url:
            return httpx.Response(
                429,
                request=req,
                json={
                    "error": {
                        "message": (
                            "You exceeded your current quota, please check "
                            "your plan and billing details."
                        ),
                        "type": "insufficient_quota",
                        "code": "insufficient_quota",
                    }
                },
            )
        return httpx.Response(
            429,
            request=req,
            json={
                "error": {
                    "code": 429,
                    "message": "Resource has been exhausted (e.g. check quota).",
                    "status": "RESOURCE_EXHAUSTED",
                }
            },
        )

    _patch_httpx(monkeypatch, on_post=_post)

    resp = client.post("/api/ai/test", json={"provider": "all"})
    assert resp.status_code == 200
    assert openai_key not in resp.text
    assert gemini_key not in resp.text

    by_provider = {r["provider"]: r for r in resp.json()["results"]}
    oa = by_provider["openai"]
    assert oa["ok"] is False
    assert oa["http_status"] == 429
    assert oa["error_type"] == "insufficient_quota"
    assert "exceeded your current quota" in (oa["error_message"] or "")
    assert "quota" in (oa["hint"] or "").lower()
    assert "HTTP 429" in (oa["error"] or "")

    gem = by_provider["gemini"]
    assert gem["ok"] is False
    assert gem["http_status"] == 429
    assert gem["error_type"] == "RESOURCE_EXHAUSTED"
    assert "quota" in (gem["hint"] or "").lower()
    assert "HTTP 429" in (gem["error"] or "")


def test_ai_test_timeout_with_httpcore_cause_chain_is_not_collapsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_key = _fake_openai_key("timeout")
    client = _make_test_client(openai_api_key=openai_key)

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del url, kwargs
        try:
            raise httpcore.ReadTimeout("timed out reading from upstream")
        except httpcore.ReadTimeout as inner:
            raise httpx.ReadTimeout(f"read timed out with Bearer {openai_key}") from inner

    _patch_httpx(monkeypatch, on_post=_post)

    resp = client.post("/api/ai/test", json={"provider": "openai"})
    assert resp.status_code == 200
    assert openai_key not in resp.text

    item = resp.json()["results"][0]
    assert item["ok"] is False
    assert item["http_status"] is None
    assert item["error_type"] == "timeout"
    assert item["error_code"] == "ReadTimeout"
    assert item["timeout_stage"] == "read"
    assert "timed out" in (item["hint"] or "").lower() or "response" in (item["hint"] or "").lower()
    assert "timed out" in (item["error"] or "").lower()
    assert "stage read" in (item["error"] or "").lower()
    assert "request failed" not in (item["error"] or "").lower()


def test_ai_test_connection_and_protocol_errors_with_httpcore_cause_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: real httpx.RequestError wraps httpcore.* in __cause__; never drop it."""
    openai_key = _fake_openai_key("conn")
    gemini_key = _fake_gemini_key("proto")
    client = _make_test_client(openai_api_key=openai_key, gemini_api_key=gemini_key)

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        if "api.openai.com" in url:
            try:
                raise httpcore.ConnectError("TLS handshake failed")
            except httpcore.ConnectError as inner:
                raise httpx.ConnectError("TLS handshake failed") from inner
        try:
            raise httpcore.LocalProtocolError(f"Illegal header value b'{gemini_key}\\n'")
        except httpcore.LocalProtocolError as inner:
            raise httpx.LocalProtocolError(f"Illegal header value b'{gemini_key}\\n'") from inner

    _patch_httpx(monkeypatch, on_post=_post)

    resp = client.post("/api/ai/test", json={"provider": "all"})
    assert resp.status_code == 200
    assert openai_key not in resp.text
    assert gemini_key not in resp.text

    by_provider = {r["provider"]: r for r in resp.json()["results"]}
    oa = by_provider["openai"]
    assert oa["ok"] is False
    assert oa["http_status"] is None
    assert oa["error_type"] == "connection_error"
    assert oa["error_code"] == "ConnectError"
    assert "TLS handshake failed" in (oa["error_message"] or "")
    assert "connect" in (oa["hint"] or "").lower()
    assert "connection error" in (oa["error"] or "").lower()
    assert "request failed" not in (oa["error"] or "").lower()

    gem = by_provider["gemini"]
    assert gem["ok"] is False
    assert gem["http_status"] is None
    assert gem["error_type"] == "protocol_error"
    assert gem["error_code"] == "LocalProtocolError"
    assert "whitespace" in (gem["hint"] or "").lower()
    assert gemini_key not in (gem["error"] or "")


def test_ai_test_success_returns_ok_and_minimal_token_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_key = _fake_openai_key("ok")
    gemini_key = _fake_gemini_key("ok")
    client = _make_test_client(openai_api_key=openai_key, gemini_api_key=gemini_key)
    seen_payloads: list[tuple[str, dict[str, Any]]] = []

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        seen_payloads.append((url, kwargs["json"]))
        req = httpx.Request("POST", url)
        if "api.openai.com" in url:
            return httpx.Response(
                200, request=req, json={"choices": [{"message": {"content": "OK"}}]}
            )
        return httpx.Response(
            200,
            request=req,
            json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]},
        )

    _patch_httpx(monkeypatch, on_post=_post)

    resp = client.post("/api/ai/test", json={"provider": "all"})
    assert resp.status_code == 200
    assert openai_key not in resp.text
    assert gemini_key not in resp.text

    by_provider = {r["provider"]: r for r in resp.json()["results"]}
    for key in ("openai", "openai_beat", "gemini"):
        assert by_provider[key]["configured"] is True
        assert by_provider[key]["ok"] is True
        assert by_provider[key]["http_status"] is None
        assert by_provider[key]["error_type"] is None
        assert by_provider[key]["error_code"] is None
        assert by_provider[key]["error_message"] is None

    assert by_provider["openai"]["error"] is None
    assert by_provider["gemini"]["error"] is None
    assert by_provider["openai_beat"]["model_requested"] == "gpt-6.2-sol"
    assert by_provider["openai_beat"]["hint"] is None

    assert by_provider["lyria"]["configured"] is False
    assert by_provider["elevenlabs"]["configured"] is False

    openai_bodies = [b for u, b in seen_payloads if "api.openai.com" in u]
    cheap = next(b for b in openai_bodies if b.get("max_completion_tokens") == 8)
    beat = next(b for b in openai_bodies if b.get("max_completion_tokens") == 384)
    gem_payload = next(b for u, b in seen_payloads if "googleapis.com" in u)
    assert cheap["reasoning_effort"] == "none"
    assert "max_tokens" not in cheap
    assert beat["model"] == "gpt-6.2-sol"
    assert beat["reasoning_effort"] == "low"
    assert beat["response_format"]["json_schema"]["strict"] is True
    assert gem_payload["generationConfig"]["maxOutputTokens"] == 8
    assert "temperature" not in gem_payload["generationConfig"]


def test_adjust_openai_payload_bumps_minimal_effort_to_low() -> None:
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    resp = httpx.Response(
        400,
        request=req,
        json={
            "error": {
                "message": "Unsupported value: 'minimal' is not supported for reasoning_effort.",
                "type": "invalid_request_error",
                "code": "unsupported_value",
                "param": "reasoning_effort",
            }
        },
    )
    exc = httpx.HTTPStatusError("400", request=req, response=resp)
    assert is_openai_unsupported_parameter_error(exc) is True
    adjusted = adjust_openai_payload_after_param_error(
        {"model": "gpt-6.2-sol", "reasoning_effort": "minimal", "max_completion_tokens": 6144},
        exc,
    )
    assert adjusted is not None
    assert adjusted["reasoning_effort"] == "low"


def test_ai_test_openai_beat_probe_reports_separate_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_key = _fake_openai_key("beatprobe")
    client = _make_test_client(openai_api_key=openai_key)
    seen: list[dict[str, Any]] = []

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del url
        seen.append(kwargs["json"])
        req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        return httpx.Response(
            200, request=req, json={"choices": [{"message": {"content": '{"ok":true}'}}]}
        )

    _patch_httpx(monkeypatch, on_post=_post)
    resp = client.post("/api/ai/test", json={"provider": "openai_beat"})
    assert resp.status_code == 200
    item = resp.json()["results"][0]
    assert item["provider"] == "openai_beat"
    assert item["ok"] is True
    assert item["model_requested"] == "gpt-6.2-sol"
    assert seen[0]["model"] == "gpt-6.2-sol"
    assert seen[0]["reasoning_effort"] == "low"
    assert seen[0]["response_format"]["type"] == "json_schema"
    assert seen[0]["max_completion_tokens"] == 384

    status = client.get("/api/ai/status").json()
    assert status["last_beat_ok"] is True
    by_p = {p["provider"]: p for p in status["providers"]}
    assert by_p["openai_beat"]["last_ok"] is True


def test_error_body_size_cap_and_arbitrary_secret_redaction() -> None:
    custom_secret = "my-nonstandard-elevenlabs-token-987654"
    oversized_body = (
        f'{{"detail":{{"status":"invalid_api_key","message":"bad {custom_secret} '
        + ("x" * (MAX_ERROR_BODY_BYTES + 2048))
        + '"}}'
    ).encode()
    req = httpx.Request("GET", "https://api.elevenlabs.io/v1/user")
    resp = httpx.Response(401, request=req, content=oversized_body)
    exc = httpx.HTTPStatusError("401 Unauthorized", request=req, response=resp)

    detail = describe_provider_error("elevenlabs", exc, secrets=(custom_secret,))
    assert detail.http_status == 401
    assert custom_secret not in detail.summary
    assert detail.error_message is None or len(detail.error_message) <= 180
    assert detail.hint is not None and "invalid" in detail.hint.lower()


def test_settings_strip_whitespace_on_api_keys_and_model_ids() -> None:
    short_key = _openai_fixture("123456789")
    cfg = Settings(
        _env_file=None,
        openai_api_key=f"  {short_key}\n",
        gemini_api_key="   \n",
        openai_model=" gpt-6-luna ",
        gemini_model=" gemini-3.5-flash-lite\n",
    )
    assert cfg.openai_api_key == short_key
    assert cfg.gemini_api_key is None
    assert cfg.openai_model == "gpt-6-luna"
    assert cfg.gemini_model == "gemini-3.5-flash-lite"


def test_settings_sanitizes_quotes_bearer_smart_quotes_and_zero_width() -> None:
    long_key = _openai_fixture("1234567890123456789")
    quoted = Settings(
        _env_file=None,
        openai_api_key=f'"Bearer {long_key}"',
    )
    assert quoted.openai_api_key == long_key

    smart_key = "sk-" + "test-" + ("abcdefghijklmnopqrstuv")
    smart = Settings(
        _env_file=None,
        openai_api_key=f"\u201c{smart_key}\u201d\u200b",
    )
    assert smart.openai_api_key == smart_key
    # Non-ASCII leftover would have caused LocalProtocolError: Illegal header value.
    assert all(ord(ch) < 128 for ch in (smart.openai_api_key or ""))


def test_payload_builders_support_both_current_and_legacy_models() -> None:
    gpt6 = build_openai_chat_payload(
        "gpt-6-luna",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=16,
        temperature=0.7,
    )
    assert gpt6["max_completion_tokens"] == 16
    assert gpt6["reasoning_effort"] == "none"
    assert "temperature" not in gpt6

    gpt_sol = build_openai_chat_payload(
        "gpt-6.2-sol",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=16,
        temperature=0.7,
    )
    assert gpt_sol["max_completion_tokens"] == 16
    assert gpt_sol["reasoning_effort"] == "low"
    assert "temperature" not in gpt_sol

    gpt4 = build_openai_chat_payload(
        "gpt-4o-mini",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=16,
        temperature=0.7,
        reasoning_effort="low",  # forced effort must not leak onto legacy models
    )
    assert gpt4["max_completion_tokens"] == 16
    assert gpt4["temperature"] == pytest.approx(0.7)
    assert "reasoning_effort" not in gpt4

    gem3 = build_gemini_generation_config(
        "gemini-3.5-flash-lite",
        max_output_tokens=4096,
        temperature=0.7,
        response_mime_type="application/json",
    )
    assert gem3 == {
        "maxOutputTokens": 4096,
        "responseMimeType": "application/json",
        "thinkingConfig": {"thinkingLevel": "MINIMAL"},
    }

    gem3_pro = build_gemini_generation_config(
        "gemini-3.1-pro", max_output_tokens=99999, temperature=0.7
    )
    assert gem3_pro == {
        "maxOutputTokens": MAX_LLM_OUTPUT_TOKENS,
        "thinkingConfig": {"thinkingLevel": "LOW"},
    }
    gem3_pro_min = build_gemini_generation_config(
        "gemini-3.1-pro",
        max_output_tokens=8192,
        prefer_minimal_thinking=True,
    )
    assert gem3_pro_min["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}

    gem25 = build_gemini_generation_config(
        "gemini-2.5-flash-lite", max_output_tokens=16, temperature=0.7
    )
    assert gem25 == {
        "maxOutputTokens": 16,
        "temperature": pytest.approx(0.7),
        "thinkingConfig": {"thinkingBudget": 0},
    }

    gem25_pro = build_gemini_generation_config(
        "gemini-2.5-pro", max_output_tokens=16, temperature=0.7
    )
    assert gem25_pro == {
        "maxOutputTokens": 16,
        "temperature": pytest.approx(0.7),
        "thinkingConfig": {"thinkingBudget": 128},
    }

    gem20 = build_gemini_generation_config(
        "gemini-2.0-flash", max_output_tokens=16, temperature=0.7
    )
    assert gem20 == {"maxOutputTokens": 16, "temperature": pytest.approx(0.7)}


def test_extract_gemini_response_text_and_diagnostics() -> None:
    # Thought summaries are ignored and multiple text parts are concatenated
    text = extract_gemini_response_text(
        {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"thought": True, "text": "internal reasoning"},
                            {"text": '{"name":'},
                            {"text": '"Boom"}'},
                        ]
                    },
                }
            ]
        }
    )
    assert text == '{"name":"Boom"}'

    # Truncated MAX_TOKENS raises ProviderOutputError and formats finishReason safely
    with pytest.raises(ProviderOutputError) as trunc_exc:
        extract_gemini_response_text(
            {
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {"parts": [{"text": '{"name":"Cut'}]},
                    }
                ]
            }
        )
    trunc_detail = describe_provider_error("gemini", trunc_exc.value)
    assert trunc_detail.error_type == "output_truncated"
    assert trunc_detail.error_code == "MAX_TOKENS"
    assert "finishReason=MAX_TOKENS" in trunc_detail.summary

    # Empty candidates raises ProviderOutputError with EMPTY_CANDIDATES
    with pytest.raises(ProviderOutputError) as empty_exc:
        extract_gemini_response_text({"candidates": []})
    empty_detail = describe_provider_error("gemini", empty_exc.value)
    assert empty_detail.error_type == "empty_candidates"
    assert "EMPTY_CANDIDATES" in empty_detail.summary

    # Blocked promptFeedback surfaces blockReason
    with pytest.raises(ProviderOutputError) as blocked_exc:
        extract_gemini_response_text(
            {"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}
        )
    blocked_detail = describe_provider_error("gemini", blocked_exc.value)
    assert blocked_detail.error_type == "response_blocked"
    assert "blockReason=SAFETY" in blocked_detail.summary

    # Thought-only candidate reports THOUGHT_ONLY
    with pytest.raises(ProviderOutputError) as thought_exc:
        extract_gemini_response_text(
            {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"thought": True, "text": "only thoughts"}]},
                    }
                ]
            }
        )
    thought_detail = describe_provider_error("gemini", thought_exc.value)
    assert thought_detail.error_type == "no_text_part"
    assert "THOUGHT_ONLY" in thought_detail.summary


def test_describe_provider_error_empty_content_includes_usage_detail() -> None:
    err = ProviderOutputError(
        "OpenAI returned empty beat JSON.",
        error_kind="empty_output",
        parse_error_type="EmptyContentError",
        finish_reason="length",
        detail="finish_reason=LENGTH, reasoning_tokens=2000/2048, completion_tokens=2048/2048",
        max_output_tokens=2048,
        reasoning_tokens=2000,
        completion_tokens=2048,
    )
    detail = describe_provider_error("openai:gpt-6.2-sol", err)
    assert detail.error_type == "empty_output"
    assert "empty content:" in detail.summary
    assert "finish_reason=LENGTH" in detail.summary
    assert "reasoning_tokens=2000/2048" in detail.summary


def test_describe_provider_error_additional_shapes_and_edge_cases() -> None:
    # ElevenLabs JSON error shape + list-wrapped Google error + HTML & plain-text error bodies
    el_req = httpx.Request("GET", "https://api.elevenlabs.io/v1/user")
    el_resp = httpx.Response(
        401,
        request=el_req,
        json={"detail": {"status": "invalid_api_key", "message": "Invalid API key"}},
    )
    el_detail = describe_provider_error(
        "elevenlabs", httpx.HTTPStatusError("401", request=el_req, response=el_resp)
    )
    assert el_detail.http_status == 401
    assert el_detail.error_type == "invalid_api_key"
    assert el_detail.error_message == "Invalid API key"

    # List-wrapped Google error body
    g_req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/x")
    g_resp = httpx.Response(
        404,
        request=g_req,
        json=[{"error": {"code": 404, "status": "NOT_FOUND", "message": "Model missing"}}],
    )
    g_detail = describe_provider_error(
        "gemini", httpx.HTTPStatusError("404", request=g_req, response=g_resp)
    )
    assert g_detail.http_status == 404
    assert g_detail.error_type == "NOT_FOUND"
    assert g_detail.error_message == "Model missing"

    # HTML error page does not dump markup into error_message
    html_resp = httpx.Response(
        502, request=el_req, content=b"<!DOCTYPE html><html><body>Bad Gateway</body></html>"
    )
    html_detail = describe_provider_error(
        "openai", httpx.HTTPStatusError("502", request=el_req, response=html_resp)
    )
    assert html_detail.http_status == 502
    assert html_detail.error_message is None
    assert html_detail.hint is not None

    # Plain-text non-HTML error body is included concisely
    txt_resp = httpx.Response(503, request=el_req, content=b"Service overloaded, retry soon")
    txt_detail = describe_provider_error(
        "openai", httpx.HTTPStatusError("503", request=el_req, response=txt_resp)
    )
    assert txt_detail.http_status == 503
    assert txt_detail.error_message == "Service overloaded, retry soon"

    # Non-ASCII header encoding error (UnicodeEncodeError subclasses ValueError)
    u_err = UnicodeEncodeError("ascii", "sk-bad\u2014key", 6, 7, "ordinal not in range(128)")
    u_detail = describe_provider_error("openai", u_err)
    assert u_detail.error_type == "invalid_header"
    assert "non-ascii" in (u_detail.hint or "").lower()

    # Unexpected JSON structure (KeyError)
    k_detail = describe_provider_error("openai", KeyError("choices"))
    assert k_detail.error_type == "invalid_response"
    assert k_detail.error_code == "KeyError"

    # Oversized response RuntimeError
    size_detail = describe_provider_error(
        "openai", RuntimeError("Upstream AI provider response exceeded size limit.")
    )
    assert size_detail.error_type == "response_too_large"


def test_timeout_diagnostics_include_stage_and_budget() -> None:
    from musico_api.providers.provider_status import (
        build_provider_timeout,
        classify_openai_failure,
        timeout_stage_name,
    )

    read_exc = httpx.ReadTimeout("read timed out")
    detail = describe_provider_error(
        "openai",
        read_exc,
        timeout_budget_s=35.0,
    )
    assert detail.error_type == "timeout"
    assert detail.timeout_stage == "read"
    assert detail.timeout_budget_s == 35.0
    assert "timed out after 35s at stage read" in detail.summary
    assert classify_openai_failure(detail) == "timeout"
    assert timeout_stage_name(httpx.ConnectTimeout("c")) == "connect"
    assert timeout_stage_name(httpx.WriteTimeout("w")) == "write"

    t = build_provider_timeout(35.0, max_timeout_s=60.0)
    assert t.read == 35.0
    assert t.connect == 5.0
    assert t.write == 15.0
    assert t.pool == 5.0


def test_openai_model_fallback_on_model_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_key = _fake_openai_key("fallback")
    client = _make_test_client(
        openai_api_key=openai_key,
        openai_model="gpt-nonexistent-premium",
    )
    seen_models: list[str] = []

    def _get(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        req = httpx.Request("GET", url)
        if url.endswith("/models"):
            return httpx.Response(
                200,
                request=req,
                json={
                    "data": [
                        {"id": "gpt-4.1-mini"},
                        {"id": "gpt-4.1"},
                        {"id": "gpt-4o-mini"},
                    ]
                },
            )
        return httpx.Response(404, request=req, json={"error": {"message": "missing"}})

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        payload = kwargs.get("json") or {}
        model = str(payload.get("model"))
        seen_models.append(model)
        req = httpx.Request("POST", url)
        if model == "gpt-nonexistent-premium":
            return httpx.Response(
                404,
                request=req,
                json={
                    "error": {
                        "message": (
                            f"The model `{model}` does not exist or you do not have access to it."
                        ),
                        "type": "invalid_request_error",
                        "code": "model_not_found",
                    }
                },
            )
        return httpx.Response(200, request=req, json={"choices": [{"message": {"content": "OK"}}]})

    _patch_httpx(monkeypatch, on_post=_post, on_get=_get)

    resp = client.post("/api/ai/test", json={"provider": "openai"})
    assert resp.status_code == 200
    item = resp.json()["results"][0]
    assert item["ok"] is True
    assert item["model_fallback_used"] is True
    assert item["model_requested"] == "gpt-nonexistent-premium"
    assert item["model_used"] == "gpt-4.1-mini"
    assert item["key_well_formed"] is True
    assert item["key_prefix"] is None
    assert item["key_length"] is None
    assert openai_key not in resp.text
    assert "gpt-nonexistent-premium" in seen_models
    assert "gpt-4.1-mini" in seen_models


def test_openai_timeout_then_fast_model_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from musico_api.providers.provider_status import openai_chat_completion_with_fallback

    calls: list[str] = []

    class _FakeClient:
        def post(self, url: str, **kwargs: Any) -> httpx.Response:
            del url
            model = str((kwargs.get("json") or {}).get("model"))
            calls.append(model)
            req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
            if model == "gpt-6.2-sol":
                raise httpx.ReadTimeout("Sol read timed out")
            return httpx.Response(
                200, request=req, json={"choices": [{"message": {"content": "OK"}}]}
            )

    resp, used, fallback = openai_chat_completion_with_fallback(
        _FakeClient(),  # type: ignore[arg-type]
        api_key=_fake_openai_key("to"),
        primary_model="gpt-6.2-sol",
        make_payload=lambda m: {"model": m, "messages": []},
        fallback_model="gpt-4.1-mini",
        timeout_retries=1,
        extra_fast_models=("gpt-6-luna",),
        primary_read_timeout_s=35.0,
        fallback_read_timeout_s=18.0,
    )
    assert fallback is True
    assert used == "gpt-6-luna"
    assert resp.status_code == 200
    # Primary attempted twice (timeout retry), then one fast model.
    assert calls == ["gpt-6.2-sol", "gpt-6.2-sol", "gpt-6-luna"]


def test_ai_test_timeout_reports_stage_budget_and_failure_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_key = _fake_openai_key("stage")
    client = _make_test_client(openai_api_key=openai_key)

    def _get(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del kwargs
        req = httpx.Request("GET", url)
        return httpx.Response(200, request=req, json={"data": [{"id": "gpt-6-luna"}]})

    def _post(url: str, kwargs: dict[str, Any]) -> httpx.Response:
        del url, kwargs
        raise httpx.ReadTimeout("The read operation timed out")

    _patch_httpx(monkeypatch, on_post=_post, on_get=_get)

    resp = client.post("/api/ai/test", json={"provider": "openai"})
    assert resp.status_code == 200
    item = resp.json()["results"][0]
    assert item["ok"] is False
    assert item["failure_kind"] == "timeout"
    assert item["timeout_stage"] == "read"
    assert item["timeout_budget_s"] == 10.0  # ping caps external timeout at 10s
    assert "timed out after 10s at stage read" in (item["error"] or "")
    assert openai_key not in resp.text
