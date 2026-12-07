from __future__ import annotations

import base64
import logging
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from typing import Annotated

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.config import Settings
from musico_api.db import open_rls_session
from musico_api.models import AiGeneration, Asset, Channel, Pattern, PlaylistLane, Project
from musico_api.providers.arrangement import default_arrangement_plan
from musico_api.providers.base import ChordRequest, MelodyRequest, MelodyResult, TokenUsage
from musico_api.providers.beat_fill import (
    FALLBACK_PROVIDER_NAME,
    BeatFillProvider,
    BeatFillRequest,
    BeatFillResult,
    BeatFillService,
    RuleBasedMockBeatFillProvider,
    select_beat_fill_providers,
)
from musico_api.providers.chords import Music21ChordProvider
from musico_api.providers.context import AnalyzedProjectContext, ProjectContextAnalyzer
from musico_api.providers.melody import (
    MelodyGeneratorService,
    MelodyProvider,
    RuleBasedMockMelodyProvider,
    select_melody_providers,
)
from musico_api.providers.music_audio import (
    MusicAudioProvider,
    MusicAudioRequest,
    MusicAudioResult,
    MusicSectionCue,
    select_music_audio_providers,
    suno_configured,
)
from musico_api.providers.provider_status import (
    ProviderHealthStore,
    ProviderKey,
    ProviderPingResult,
    extract_model_name,
    ping_openai_beat_model,
    ping_provider,
    sanitize_error_text,
    short_provider_name,
    summarize_provider_error,
)
from musico_api.providers.style_engine import parse_prompt_music_plan
from musico_api.providers.transcription import (
    describe_transcription_error,
    select_transcription_provider,
)
from musico_api.quota import QuotaStatus, consume_generation_quota, get_quota_status
from musico_api.schemas import (
    AiArrangementSectionRead,
    AiGeneratedAudioRead,
    AiGeneratedPartRead,
    AiProviderStatusItem,
    AiProviderTestItem,
    AiProviderTestRequest,
    AiProviderTestResponse,
    AiStatusResponse,
    AnalyzedContextRead,
    BarChordSummaryRead,
    BeatGenerateRequest,
    BeatGenerateResponse,
    ChordItemRead,
    ChordSuggestRequest,
    ChordSuggestResponse,
    FillGenerateRequest,
    FillGenerateResponse,
    MelodyGenerateRequest,
    MelodyGenerateResponse,
    QuotaRead,
    TokenUsageRead,
    TranscribeAudioRequest,
    TranscribeAudioResponse,
)
from musico_api.storage import StorageService, storage_path_belongs_to

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ai", tags=["ai"])


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


def _get_health_store(request: Request) -> ProviderHealthStore:
    store = getattr(request.app.state, "ai_provider_health", None)
    if not isinstance(store, ProviderHealthStore):
        store = ProviderHealthStore()
        request.app.state.ai_provider_health = store
    return store


@contextmanager
def _separate_rls_tx(
    user_id: uuid.UUID,
    cfg: Settings,
) -> Generator[Session, None, None]:
    """Run a short-lived committed RLS transaction independent of the request session."""
    yield from open_rls_session(user_id=user_id, settings=cfg)


def _consume_quota_durable(
    db: Session,
    user_id: uuid.UUID,
    cfg: Settings,
) -> QuotaStatus:
    """Commit the quota charge separately so provider failures never roll it back."""
    if isinstance(db, Session) and cfg.database_url:
        with _separate_rls_tx(user_id, cfg) as tx_db:
            return consume_generation_quota(tx_db, user_id, daily_limit=cfg.daily_generation_limit)
    return consume_generation_quota(db, user_id, daily_limit=cfg.daily_generation_limit)


def _persist_failed_generation(
    db: Session,
    user_id: uuid.UUID,
    cfg: Settings,
    row: AiGeneration,
) -> None:
    """Persist failed AI generation telemetry in a separate transaction that survives rollback."""
    if isinstance(db, Session) and cfg.database_url:
        try:
            with _separate_rls_tx(user_id, cfg) as tx_db:
                tx_db.add(row)
                tx_db.flush()
        except Exception as exc:
            logger.warning("Failed to persist failed AI generation row: %s", type(exc).__name__)
        return
    db.add(row)
    db.flush()


def _assert_project_ownership(
    db: Session,
    user_id: uuid.UUID,
    project_id: uuid.UUID | None,
) -> None:
    """Ensure a referenced project_id belongs to the authenticated user."""
    if project_id is None:
        return
    owned_proj = db.scalar(
        select(Project.id).where(Project.id == project_id, Project.owner_id == user_id)
    )
    if owned_proj is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )


def _to_usage_read(usage: TokenUsage | None) -> TokenUsageRead | None:
    if usage is None:
        return None
    return TokenUsageRead(
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
        reasoning_tokens=usage.reasoning_tokens,
    )


def _usage_to_dict(usage: TokenUsage | None) -> dict[str, int] | None:
    if usage is None:
        return None
    return {
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "total_tokens": usage.total_tokens,
        "reasoning_tokens": usage.reasoning_tokens,
    }


def _default_fallback_reason(cfg: Settings, failure_reasons: list[str]) -> str:
    if failure_reasons:
        return "; ".join(failure_reasons)
    if cfg.llm_provider.strip().lower() == "mock":
        return "LLM_PROVIDER is set to mock"
    return "No OPENAI_API_KEY or GEMINI_API_KEY configured"


def _is_fallback_provider(provider_name: str) -> bool:
    return provider_name in (FALLBACK_PROVIDER_NAME, "mock")


def _build_beat_fill_chain(
    cfg: Settings, override_provider: BeatFillProvider | None
) -> list[BeatFillProvider]:
    llm_mode = cfg.llm_provider.strip().lower()
    if override_provider is not None:
        if llm_mode == "auto" and not _is_fallback_provider(override_provider.name):
            return [override_provider, RuleBasedMockBeatFillProvider()]
        return [override_provider]
    return select_beat_fill_providers(cfg)


def _build_melody_chain(
    cfg: Settings, override_provider: MelodyProvider | None
) -> list[MelodyProvider]:
    llm_mode = cfg.llm_provider.strip().lower()
    if override_provider is not None:
        if llm_mode == "auto" and not _is_fallback_provider(override_provider.name):
            return [override_provider, RuleBasedMockMelodyProvider()]
        return [override_provider]
    return select_melody_providers(cfg)


def _run_beat_fill_with_failover(
    *,
    kind_label: str,
    beat_req: BeatFillRequest,
    cfg: Settings,
    override_provider: BeatFillProvider | None,
    health: ProviderHealthStore,
) -> tuple[BeatFillResult, bool, str | None]:
    """Execute BeatFill generation with OpenAI -> Gemini -> fallback failover in auto mode."""
    llm_mode = cfg.llm_provider.strip().lower()
    try:
        chain = _build_beat_fill_chain(cfg, override_provider)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"AI {kind_label} provider is misconfigured.",
        ) from exc

    failure_reasons: list[str] = []
    failed_providers: list[str] = []
    start_ns = time.monotonic_ns()
    chain_budget_s = max(10.0, float(cfg.llm_chain_budget_s))
    deadline = time.monotonic() + chain_budget_s

    for idx, provider in enumerate(chain):
        has_next = idx < len(chain) - 1
        remaining_s = deadline - time.monotonic()
        # If OpenAI already burned most of the Render-safe budget, skip Gemini and
        # jump to the fast rule-based provider so the HTTP request still completes.
        if (
            remaining_s < 8.0
            and has_next
            and not _is_fallback_provider(provider.name)
            and any(_is_fallback_provider(p.name) for p in chain[idx + 1 :])
        ):
            skip_reason = (
                f"{short_provider_name(provider.name)}: skipped "
                f"(llm chain budget {chain_budget_s:g}s nearly exhausted)"
            )
            failure_reasons.append(skip_reason)
            failed_providers.append(provider.name)
            continue
        service = BeatFillService(provider)
        attempt_start_ns = time.monotonic_ns()
        try:
            res = service.generate(beat_req)
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            if not _is_fallback_provider(res.provider):
                health.record(res.provider, ok=True, latency_ms=elapsed_ms, error=None)
                if short_provider_name(res.provider) == "openai":
                    health.record_beat(
                        ok=True,
                        latency_ms=elapsed_ms,
                        error=None,
                        model=extract_model_name(res.provider) or res.provider,
                        model_requested=cfg.openai_beat_model,
                    )

            used_fallback = _is_fallback_provider(res.provider)
            warnings = list(res.warnings)
            fallback_reason: str | None = None
            if used_fallback:
                fallback_reason = _default_fallback_reason(cfg, failure_reasons)
                if failed_providers:
                    warnings = [w for w in warnings if "because no OPENAI_API_KEY" not in w]
                    warnings.append(
                        f"Upstream AI provider ({', '.join(failed_providers)}) unavailable "
                        f"({fallback_reason}); used built-in {kind_label} generator."
                    )
            elif failure_reasons:
                fallback_reason = "; ".join(failure_reasons)
                warnings.append(
                    f"Primary AI provider failed ({fallback_reason}); "
                    f"failed over to {res.provider}."
                )

            total_latency = int((time.monotonic_ns() - start_ns) / 1_000_000)
            final = BeatFillResult(
                pattern_name=res.pattern_name,
                step_count=res.step_count,
                length_beats=res.length_beats,
                swing=res.swing,
                parts=res.parts,
                provider=res.provider,
                attempts=res.attempts,
                latency_ms=total_latency,
                cost_estimate=res.cost_estimate,
                warnings=warnings,
                token_usage=res.token_usage,
                arrangement_sections=res.arrangement_sections,
                total_bars=res.total_bars,
                style_profile=res.style_profile,
            )
            return final, used_fallback, fallback_reason
        except (RuntimeError, httpx.HTTPError) as exc:
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            reason = summarize_provider_error(provider.name, exc)
            health.record(provider.name, ok=False, latency_ms=elapsed_ms, error=reason)
            if short_provider_name(provider.name) == "openai":
                health.record_beat(
                    ok=False,
                    latency_ms=elapsed_ms,
                    error=reason,
                    model=extract_model_name(provider.name),
                    model_requested=cfg.openai_beat_model,
                )
            logger.warning(
                "AI %s provider '%s' failed (mode=%s): %s",
                kind_label,
                provider.name,
                llm_mode,
                sanitize_error_text(str(exc)),
            )
            failure_reasons.append(reason)
            failed_providers.append(provider.name)
            if has_next and llm_mode == "auto":
                continue
            raise
        except ValueError as exc:
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            reason = summarize_provider_error(provider.name, exc)
            health.record(provider.name, ok=False, latency_ms=elapsed_ms, error=reason)
            if short_provider_name(provider.name) == "openai":
                health.record_beat(
                    ok=False,
                    latency_ms=elapsed_ms,
                    error=reason,
                    model=extract_model_name(provider.name),
                    model_requested=cfg.openai_beat_model,
                )
            logger.warning(
                "AI %s provider '%s' returned invalid output (mode=%s): %s",
                kind_label,
                provider.name,
                llm_mode,
                sanitize_error_text(str(exc)),
            )
            failure_reasons.append(reason)
            failed_providers.append(provider.name)
            if has_next and llm_mode == "auto":
                continue
            raise

    raise RuntimeError(f"All AI {kind_label} providers exhausted.")


def _run_music_audio_with_failover(
    *,
    music_req: MusicAudioRequest,
    cfg: Settings,
    override_provider: MusicAudioProvider | None,
    health: ProviderHealthStore,
) -> tuple[MusicAudioResult | None, list[str], list[str]]:
    """Try configured Suno / Lyria / ElevenLabs audio providers in order.

    Returns failures for fallback.
    """
    chain: list[MusicAudioProvider] = (
        [override_provider] if override_provider is not None else select_music_audio_providers(cfg)
    )
    if not chain:
        return None, [], []

    music_mode = cfg.music_provider.strip().lower()
    failure_reasons: list[str] = []
    failed_providers: list[str] = []

    for provider in chain:
        attempt_start_ns = time.monotonic_ns()
        try:
            res = provider.generate(music_req)
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            health.record(res.provider, ok=True, latency_ms=elapsed_ms, error=None)
            if failure_reasons:
                res.warnings.append(
                    f"Primary music provider failed ({'; '.join(failure_reasons)}); "
                    f"failed over to {res.provider}."
                )
            return res, failure_reasons, failed_providers
        except (RuntimeError, ValueError, httpx.HTTPError) as exc:
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            reason = summarize_provider_error(provider.name, exc)
            health.record(provider.name, ok=False, latency_ms=elapsed_ms, error=reason)
            logger.warning(
                "AI music audio provider '%s' failed (mode=%s): %s",
                provider.name,
                music_mode,
                sanitize_error_text(str(exc)),
            )
            failure_reasons.append(reason)
            failed_providers.append(provider.name)

    return None, failure_reasons, failed_providers


@router.get("/quota", response_model=QuotaRead)
def read_quota(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> QuotaRead:
    cfg = _get_settings(request)
    qs = get_quota_status(db, user.id, daily_limit=cfg.daily_generation_limit)
    return QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining)


@router.post("/transcribe", response_model=TranscribeAudioResponse)
def transcribe_audio(
    request: Request,
    payload: TranscribeAudioRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> TranscribeAudioResponse:
    """Transcribe an owned audio asset via OpenAI Whisper when configured.

    Gracefully returns HTTP 503 when no transcription provider/key is available.
    Uses the same daily generation quota as other AI endpoints.
    """
    cfg = _get_settings(request)
    provider = select_transcription_provider(cfg)
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Speech transcription is unavailable. Configure OPENAI_API_KEY to enable "
                "automatic lyrics transcription, or enter lyrics manually."
            ),
        )

    asset = db.scalar(select(Asset).where(Asset.id == payload.asset_id, Asset.owner_id == user.id))
    if asset is None or not storage_path_belongs_to(asset.storage_path, user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found.")

    if payload.project_id is not None:
        owned = db.scalar(
            select(Project.id).where(
                Project.id == payload.project_id,
                Project.owner_id == user.id,
            )
        )
        if owned is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
        if asset.project_id is not None and asset.project_id != payload.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Asset does not belong to the requested project.",
            )

    # Cap transcription to the same upload duration guardrail (5 min / 20 MB).
    if asset.duration_s > 300.0 or asset.size_bytes > 20 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Audio exceeds transcription size/duration limits (20 MB / 5 min).",
        )

    quota = consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)
    storage = StorageService(cfg)
    try:
        audio_bytes = storage.get_bytes(asset.storage_path)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored audio file not found.",
        ) from exc

    filename = asset.storage_path.rsplit("/", 1)[-1] or "vocal.webm"
    try:
        result = provider.transcribe(
            audio_bytes=audio_bytes,
            filename=filename,
            mime_type=asset.type,
            duration_s=asset.duration_s,
            language=payload.language,
        )
    except Exception as exc:
        detail = describe_transcription_error(exc)
        db.add(
            AiGeneration(
                owner_id=user.id,
                project_id=payload.project_id or asset.project_id,
                kind="transcribe",
                provider=provider.name[:64],
                prompt="",
                attempts=1,
                valid=False,
                latency_ms=0,
                cost_estimate=0.0,
                metadata_json={"error": detail[:500], "asset_id": str(asset.id)},
            )
        )
        db.flush()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Transcription failed: {detail}",
        ) from exc

    db.add(
        AiGeneration(
            owner_id=user.id,
            project_id=payload.project_id or asset.project_id,
            kind="transcribe",
            provider=result.provider[:64],
            prompt=result.text[:500],
            attempts=1,
            valid=True,
            latency_ms=result.latency_ms,
            cost_estimate=result.cost_estimate,
            metadata_json={
                "asset_id": str(asset.id),
                "model": result.model,
                "language": result.language,
            },
        )
    )
    db.flush()

    return TranscribeAudioResponse(
        text=result.text,
        language=result.language,
        provider=result.provider,
        model=result.model,
        duration_s=result.duration_s,
        latency_ms=result.latency_ms,
        cost_estimate=result.cost_estimate,
        available=True,
        quota=QuotaRead(
            date=quota.date,
            used=quota.used,
            limit=quota.limit,
            remaining=quota.remaining,
        ),
        warnings=[],
    )


@router.get("/status", response_model=AiStatusResponse)
def read_ai_status(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AiStatusResponse:
    del user
    cfg = _get_settings(request)
    health = _get_health_store(request)
    openai_obs = health.get("openai")
    gemini_obs = health.get("gemini")
    lyria_obs = health.get("lyria")
    elevenlabs_obs = health.get("elevenlabs")
    suno_obs = health.get("suno")
    openai_configured = bool(cfg.openai_api_key)
    gemini_configured = bool(cfg.gemini_api_key)
    lyria_configured = bool(cfg.lyria_api_key)
    elevenlabs_configured = bool(cfg.elevenlabs_api_key)
    beat_obs = health.get_beat()
    suno_is_configured = suno_configured(cfg)

    return AiStatusResponse(
        llm_provider=cfg.llm_provider.strip().lower(),
        music_provider=cfg.music_provider.strip().lower(),
        openai_configured=openai_configured,
        gemini_configured=gemini_configured,
        lyria_configured=lyria_configured,
        elevenlabs_configured=elevenlabs_configured,
        suno_configured=suno_is_configured,
        providers=[
            AiProviderStatusItem(
                provider="openai",
                configured=openai_configured,
                model=cfg.openai_model,
                last_ok=openai_obs.last_ok,
                last_latency_ms=openai_obs.last_latency_ms,
                last_error=openai_obs.last_error,
                last_checked_at=openai_obs.last_checked_at,
            ),
            AiProviderStatusItem(
                provider="openai_beat",
                configured=openai_configured,
                model=cfg.openai_beat_model,
                last_ok=beat_obs.last_ok,
                last_latency_ms=beat_obs.last_latency_ms,
                last_error=beat_obs.last_error,
                last_checked_at=beat_obs.last_checked_at,
            ),
            AiProviderStatusItem(
                provider="gemini",
                configured=gemini_configured,
                model=cfg.gemini_model,
                last_ok=gemini_obs.last_ok,
                last_latency_ms=gemini_obs.last_latency_ms,
                last_error=gemini_obs.last_error,
                last_checked_at=gemini_obs.last_checked_at,
            ),
            AiProviderStatusItem(
                provider="suno",
                configured=suno_is_configured,
                model=cfg.suno_model,
                last_ok=suno_obs.last_ok,
                last_latency_ms=suno_obs.last_latency_ms,
                last_error=suno_obs.last_error,
                last_checked_at=suno_obs.last_checked_at,
            ),
            AiProviderStatusItem(
                provider="lyria",
                configured=lyria_configured,
                model=cfg.lyria_model,
                last_ok=lyria_obs.last_ok,
                last_latency_ms=lyria_obs.last_latency_ms,
                last_error=lyria_obs.last_error,
                last_checked_at=lyria_obs.last_checked_at,
            ),
            AiProviderStatusItem(
                provider="elevenlabs",
                configured=elevenlabs_configured,
                model=cfg.elevenlabs_music_model,
                last_ok=elevenlabs_obs.last_ok,
                last_latency_ms=elevenlabs_obs.last_latency_ms,
                last_error=elevenlabs_obs.last_error,
                last_checked_at=elevenlabs_obs.last_checked_at,
            ),
        ],
        last_beat_ok=beat_obs.last_ok,
        last_beat_error=beat_obs.last_error,
        last_beat_model=beat_obs.last_model,
        last_beat_model_requested=beat_obs.last_model_requested,
        last_beat_latency_ms=beat_obs.last_latency_ms,
        last_beat_checked_at=beat_obs.last_checked_at,
    )


@router.post("/test", response_model=AiProviderTestResponse)
def test_ai_providers(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    payload: Annotated[AiProviderTestRequest | None, Body()] = None,
) -> AiProviderTestResponse:
    del user
    effective_payload = payload or AiProviderTestRequest()
    cfg = _get_settings(request)
    health = _get_health_store(request)
    run_all = effective_payload.provider == "all"
    targets: list[ProviderKey | str] = (
        ["openai", "openai_beat", "gemini", "suno", "lyria", "elevenlabs"]
        if run_all
        else [effective_payload.provider]
    )

    def _to_test_item(res: ProviderPingResult) -> AiProviderTestItem:
        return AiProviderTestItem(
            provider=res.provider,  # type: ignore[arg-type]
            configured=res.configured,
            ok=res.ok,
            model=res.model,
            latency_ms=res.latency_ms,
            error=res.error,
            http_status=res.http_status,
            error_type=res.error_type,
            error_code=res.error_code,
            error_message=res.error_message,
            hint=res.hint,
            failure_kind=res.failure_kind,
            key_prefix=res.key_prefix,
            key_length=res.key_length,
            key_chars_removed=res.key_chars_removed,
            key_well_formed=res.key_well_formed,
            model_requested=res.model_requested,
            model_used=res.model_used,
            model_fallback_used=res.model_fallback_used,
            models_list_ok=res.models_list_ok,
            timeout_stage=res.timeout_stage,
            timeout_budget_s=res.timeout_budget_s,
        )

    items: list[AiProviderTestItem] = []
    for target in targets:
        if target == "openai_beat":
            res = ping_openai_beat_model(cfg)
            if res.configured:
                health.record_beat(
                    ok=res.ok,
                    latency_ms=res.latency_ms,
                    error=res.error,
                    model=res.model_used or res.model,
                    model_requested=res.model_requested or cfg.openai_beat_model,
                )
            items.append(_to_test_item(res))
            continue
        res = ping_provider(target, cfg)  # type: ignore[arg-type]
        if res.configured:
            health.record(target, ok=res.ok, latency_ms=res.latency_ms, error=res.error)
        items.append(_to_test_item(res))

    return AiProviderTestResponse(results=items)


@router.post("/melody", response_model=MelodyGenerateResponse)
def generate_melody(
    payload: MelodyGenerateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> MelodyGenerateResponse:
    cfg = _get_settings(request)
    health = _get_health_store(request)
    qs = _consume_quota_durable(db, user.id, cfg)

    llm_mode = cfg.llm_provider.lower().strip()
    melody_req = MelodyRequest(
        prompt=payload.prompt,
        key=payload.key,
        bpm=payload.bpm,
        bars=payload.bars,
        time_signature=payload.time_signature,
    )

    override_provider = getattr(request.app.state, "melody_provider_override", None)
    try:
        chain = _build_melody_chain(cfg, override_provider)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI melody provider is misconfigured.",
        ) from exc

    failure_reasons: list[str] = []
    failed_providers: list[str] = []
    result: MelodyResult | None = None
    used_fallback = False
    fallback_reason: str | None = None
    chain_budget_s = max(10.0, float(cfg.llm_chain_budget_s))
    deadline = time.monotonic() + chain_budget_s

    for idx, provider in enumerate(chain):
        has_next = idx < len(chain) - 1
        remaining_s = deadline - time.monotonic()
        if (
            remaining_s < 8.0
            and has_next
            and not _is_fallback_provider(provider.name)
            and any(_is_fallback_provider(p.name) for p in chain[idx + 1 :])
        ):
            skip_reason = (
                f"{short_provider_name(provider.name)}: skipped "
                f"(llm chain budget {chain_budget_s:g}s nearly exhausted)"
            )
            failure_reasons.append(skip_reason)
            failed_providers.append(provider.name)
            continue
        attempt_start_ns = time.monotonic_ns()
        try:
            service = MelodyGeneratorService(provider)
            res = service.generate(melody_req)
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            if not _is_fallback_provider(res.provider):
                health.record(res.provider, ok=True, latency_ms=elapsed_ms, error=None)

            used_fallback = _is_fallback_provider(res.provider)
            warnings = list(res.warnings)
            if used_fallback:
                fallback_reason = _default_fallback_reason(cfg, failure_reasons)
                if failed_providers:
                    warnings = [w for w in warnings if "because no OPENAI_API_KEY" not in w]
                    warnings.append(
                        f"Upstream AI provider ({', '.join(failed_providers)}) unavailable "
                        f"({fallback_reason}); used built-in melody generator."
                    )
            elif failure_reasons:
                fallback_reason = "; ".join(failure_reasons)
                warnings.append(
                    f"Primary AI provider failed ({fallback_reason}); "
                    f"failed over to {res.provider}."
                )

            result = MelodyResult(
                notes=res.notes,
                midi_bytes=res.midi_bytes,
                provider=res.provider,
                attempts=res.attempts,
                warnings=warnings,
                token_usage=res.token_usage,
            )
            break
        except (RuntimeError, httpx.HTTPError) as exc:
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            reason = summarize_provider_error(provider.name, exc)
            health.record(provider.name, ok=False, latency_ms=elapsed_ms, error=reason)
            logger.warning(
                "AI melody provider '%s' failed (mode=%s): %s",
                provider.name,
                llm_mode,
                sanitize_error_text(str(exc)),
            )
            failure_reasons.append(reason)
            failed_providers.append(provider.name)
            if has_next and llm_mode == "auto":
                continue
            _persist_failed_generation(
                db,
                user.id,
                cfg,
                AiGeneration(
                    owner_id=user.id,
                    project_id=None,
                    kind="melody",
                    provider=provider.name[:64],
                    prompt=payload.prompt,
                    attempts=1,
                    valid=False,
                    latency_ms=elapsed_ms,
                    cost_estimate=0.0,
                    metadata_json={"error": "upstream_provider_error"},
                ),
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI melody provider request failed. Please retry shortly.",
            ) from exc
        except ValueError as exc:
            elapsed_ms = int((time.monotonic_ns() - attempt_start_ns) / 1_000_000)
            reason = summarize_provider_error(provider.name, exc)
            health.record(provider.name, ok=False, latency_ms=elapsed_ms, error=reason)
            logger.warning(
                "AI melody provider '%s' returned invalid output (mode=%s): %s",
                provider.name,
                llm_mode,
                sanitize_error_text(str(exc)),
            )
            failure_reasons.append(reason)
            failed_providers.append(provider.name)
            if has_next and llm_mode == "auto":
                continue
            _persist_failed_generation(
                db,
                user.id,
                cfg,
                AiGeneration(
                    owner_id=user.id,
                    project_id=None,
                    kind="melody",
                    provider=provider.name[:64],
                    prompt=payload.prompt,
                    attempts=2,
                    valid=False,
                    latency_ms=elapsed_ms,
                    cost_estimate=0.0,
                    metadata_json={"error": "invalid_provider_output"},
                ),
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="AI melody provider returned an invalid response. Please try again.",
            ) from exc

    assert result is not None
    return MelodyGenerateResponse(
        notes=result.notes,
        midi_base64=base64.b64encode(result.midi_bytes).decode("ascii"),
        provider=result.provider,
        model=extract_model_name(result.provider),
        used_fallback=used_fallback,
        fallback_reason=fallback_reason,
        attempts=result.attempts,
        warnings=result.warnings,
        usage=_to_usage_read(result.token_usage),
        quota=QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining),
    )


@router.post("/chords", response_model=ChordSuggestResponse)
def suggest_chords(
    payload: ChordSuggestRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> ChordSuggestResponse:
    cfg = _get_settings(request)
    quota_read: QuotaRead | None = None
    if payload.vary_with_llm:
        qs = _consume_quota_durable(db, user.id, cfg)
        quota_read = QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining)

    provider = Music21ChordProvider(settings=cfg)
    try:
        result = provider.suggest_chords(
            ChordRequest(
                key=payload.key,
                mood=payload.mood,
                bars=payload.bars,
                vary_with_llm=payload.vary_with_llm,
            )
        )
    except ValueError as exc:
        logger.warning("Chord suggestion validation failed: %s", sanitize_error_text(str(exc)))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid key or chord progression parameters. Please check key, mood, and bars.",
        ) from exc

    return ChordSuggestResponse(
        key=result.key,
        mood=result.mood,
        chords=[
            ChordItemRead(
                roman=c.roman,
                symbol=c.symbol,
                pitch_classes=c.pitch_classes,
                midi_notes=c.midi_notes,
                start_beat=c.start_beat,
                duration_beats=c.duration_beats,
            )
            for c in result.chords
        ],
        explanation=result.explanation,
        variation_chords=(
            [
                ChordItemRead(
                    roman=c.roman,
                    symbol=c.symbol,
                    pitch_classes=c.pitch_classes,
                    midi_notes=c.midi_notes,
                    start_beat=c.start_beat,
                    duration_beats=c.duration_beats,
                )
                for c in result.variation_chords
            ]
            if result.variation_chords is not None
            else None
        ),
        variation_explanation=result.variation_explanation,
        provider=result.provider,
        llm_used=result.llm_used,
        quota=quota_read,
    )


def _serialize_context(ctx: AnalyzedProjectContext) -> AnalyzedContextRead:
    return AnalyzedContextRead(
        key=ctx.key,
        detected_key=ctx.detected_key,
        scale_pitch_classes=ctx.scale_pitch_classes,
        bpm=ctx.bpm,
        time_signature=ctx.time_signature,
        beats_per_bar=ctx.beats_per_bar,
        bar_start=ctx.bar_start,
        bar_end=ctx.bar_end,
        bar_chords=[
            BarChordSummaryRead(
                bar=bc.bar,
                symbol=bc.symbol,
                roman=bc.roman,
                root_midi=bc.root_midi,
            )
            for bc in ctx.bar_chords
        ],
        rhythmic_density=ctx.rhythmic_density,
        avg_onsets_per_bar=ctx.avg_onsets_per_bar,
        existing_roles=ctx.existing_roles,
        total_notes_analyzed=ctx.total_notes_analyzed,
        summary_text=ctx.summary_text,
    )


def _load_project_snapshot_for_context(
    db: Session,
    user_id,
    project_id,
) -> tuple[list[dict[str, object]], list[dict[str, object]], list[dict[str, object]]]:
    proj = db.scalar(select(Project).where(Project.id == project_id, Project.owner_id == user_id))
    if proj is None:
        return [], [], []

    ch_rows = db.scalars(
        select(Channel).where(Channel.project_id == proj.id).order_by(Channel.order)
    ).all()
    pat_rows = db.scalars(
        select(Pattern).where(Pattern.project_id == proj.id).order_by(Pattern.order)
    ).all()
    lane_rows = db.scalars(
        select(PlaylistLane).where(PlaylistLane.project_id == proj.id).order_by(PlaylistLane.order)
    ).all()

    channels = [
        {
            "id": str(c.id),
            "name": c.name,
            "kind": c.kind,
            "instrument_json": c.instrument_json,
        }
        for c in ch_rows
    ]
    patterns = [
        {
            "id": str(p.id),
            "name": p.name,
            "length_beats": p.length_beats,
            "step_count": p.step_count,
            "channel_data": p.channel_data,
        }
        for p in pat_rows
    ]
    lanes = [
        {
            "id": str(lane.id),
            "name": lane.name,
            "items": [
                {
                    "kind": it.kind,
                    "start_beat": it.start_beat,
                    "length_beats": it.length_beats,
                    "pattern_id": str(it.pattern_id) if it.pattern_id else None,
                }
                for it in lane.items
            ],
        }
        for lane in lane_rows
    ]
    return channels, patterns, lanes


@router.post("/beat", response_model=BeatGenerateResponse)
def generate_beat(
    payload: BeatGenerateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> BeatGenerateResponse:
    cfg = _get_settings(request)
    health = _get_health_store(request)
    _assert_project_ownership(db, user.id, payload.project_id)
    qs = _consume_quota_durable(db, user.id, cfg)

    plan = parse_prompt_music_plan(payload.prompt, payload.genre)
    fields_set = payload.model_fields_set
    effective_bpm = payload.bpm
    if payload.auto_style_tempo_key and (
        "bpm" not in fields_set or (plan.style_explicitly_matched and payload.bpm == 120)
    ):
        effective_bpm = plan.suggested_bpm

    effective_key = payload.key
    if payload.auto_style_tempo_key and (
        "key" not in fields_set
        or (plan.style_explicitly_matched and payload.key in ("A minor", "C major"))
    ):
        effective_key = plan.suggested_key

    effective_bars = payload.bars
    if "bars" not in fields_set and payload.song_bars < effective_bars:
        effective_bars = payload.song_bars

    analyzer = ProjectContextAnalyzer()
    ctx = analyzer.analyze(
        key=effective_key,
        bpm=effective_bpm,
        time_signature=payload.time_signature,
        bar_start=0,
        bar_end=effective_bars,
    )

    roles: list[str] = ["drums"]
    if payload.include_bass:
        roles.append("bass")
    if payload.include_melody:
        roles.extend(["chords", "lead"])
        if payload.song_bars >= 16 or plan.style.id in ("ovo_late_night", "rnb", "lofi", "edm"):
            roles.append("pad")
    for req_role in plan.required_roles:
        if req_role not in roles:
            roles.append(req_role)

    override_provider = getattr(request.app.state, "beat_fill_provider_override", None)
    override_music_provider = getattr(request.app.state, "music_audio_provider_override", None)
    beat_req = BeatFillRequest(
        mode="beat",
        prompt=payload.prompt,
        genre=payload.genre,
        key=effective_key,
        bpm=effective_bpm,
        bars=effective_bars,
        time_signature=payload.time_signature,
        scale_lock=payload.scale_lock,
        target_roles=roles,
        context=ctx,
        song_bars=payload.song_bars,
    )

    # Route loops, instrumentals & song structure to Suno / Lyria / ElevenLabs
    # ONLY when a music-generation URL/key is configured (or overridden in tests).
    music_failure_reasons: list[str] = []
    music_failed_providers: list[str] = []
    if payload.generate_audio:
        arrangement_specs = default_arrangement_plan(payload.song_bars, roles, plan)
        music_req = MusicAudioRequest(
            prompt=payload.prompt,
            genre=payload.genre,
            key=effective_key,
            bpm=effective_bpm,
            bars=payload.bars,
            song_bars=payload.song_bars,
            time_signature=payload.time_signature,
            instrumental=payload.instrumental,
            lyrics=payload.lyrics,
            style_label=plan.style.label,
            sections=tuple(
                MusicSectionCue(
                    name=sec.name,
                    section_kind=sec.section_kind,
                    bars=sec.bars,
                    active_roles=tuple(sec.active_roles),
                    variation=sec.variation,
                )
                for sec in arrangement_specs
            ),
        )
        music_res, music_failure_reasons, music_failed_providers = _run_music_audio_with_failover(
            music_req=music_req,
            cfg=cfg,
            override_provider=override_music_provider,
            health=health,
        )
        if music_res is not None:
            # Build a lightweight deterministic DAW arrangement scaffold alongside the stereo audio
            # so Beat Maker remains playable, inspectable, and applyable to DAW channels.
            scaffold = BeatFillService(RuleBasedMockBeatFillProvider()).generate(beat_req)
            audio_read = AiGeneratedAudioRead(
                audio_base64=base64.b64encode(music_res.audio_bytes).decode("ascii"),
                mime_type=music_res.mime_type,
                sample_rate_hz=music_res.sample_rate_hz,
                channels=music_res.channels,
                duration_s=music_res.duration_s,
                provider=music_res.provider,
                model=music_res.model,
                structure_notes=music_res.structure_notes,
                external_song_id=music_res.external_song_id,
            )
            db.add(
                AiGeneration(
                    owner_id=user.id,
                    project_id=payload.project_id,
                    kind="beat",
                    provider=music_res.provider[:64],
                    prompt=payload.prompt,
                    attempts=music_res.attempts,
                    valid=True,
                    latency_ms=music_res.latency_ms,
                    cost_estimate=music_res.cost_estimate,
                    metadata_json={
                        "genre": payload.genre,
                        "bars": payload.bars,
                        "song_bars": payload.song_bars,
                        "roles": roles,
                        "parts_count": len(scaffold.parts),
                        "used_fallback": False,
                        "audio_generated": True,
                        "audio_mime_type": music_res.mime_type,
                        "audio_bytes": len(music_res.audio_bytes),
                        "audio_channels": music_res.channels,
                        "audio_sample_rate_hz": music_res.sample_rate_hz,
                        "audio_duration_s": music_res.duration_s,
                    },
                )
            )
            db.flush()

            return BeatGenerateResponse(
                pattern_name=scaffold.pattern_name,
                step_count=scaffold.step_count,
                length_beats=scaffold.length_beats,
                swing=scaffold.swing,
                parts=[AiGeneratedPartRead.model_validate(p) for p in scaffold.parts],
                arrangement_sections=[
                    AiArrangementSectionRead.model_validate(s)
                    for s in scaffold.arrangement_sections
                ],
                total_bars=scaffold.total_bars,
                suggested_bpm=effective_bpm,
                suggested_key=effective_key,
                style_profile=scaffold.style_profile or plan.style.id,
                generated_audio=audio_read,
                provider=music_res.provider,
                model=music_res.model,
                used_fallback=False,
                fallback_reason=None,
                attempts=music_res.attempts,
                latency_ms=music_res.latency_ms,
                cost_estimate=music_res.cost_estimate,
                usage=None,
                warnings=music_res.warnings,
                context=_serialize_context(ctx),
                quota=QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining),
            )

    start_ns = time.monotonic_ns()
    try:
        result, used_fallback, fallback_reason = _run_beat_fill_with_failover(
            kind_label="beat",
            beat_req=beat_req,
            cfg=cfg,
            override_provider=override_provider,
            health=health,
        )
    except (RuntimeError, httpx.HTTPError) as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        provider_label = getattr(override_provider, "name", cfg.llm_provider)[:64]
        _persist_failed_generation(
            db,
            user.id,
            cfg,
            AiGeneration(
                owner_id=user.id,
                project_id=payload.project_id,
                kind="beat",
                provider=provider_label,
                prompt=payload.prompt,
                attempts=1,
                valid=False,
                latency_ms=elapsed_ms,
                cost_estimate=0.0,
                metadata_json={"genre": payload.genre, "error": "upstream_provider_error"},
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI beat provider request failed. Please retry shortly.",
        ) from exc
    except ValueError as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        provider_label = getattr(override_provider, "name", cfg.llm_provider)[:64]
        _persist_failed_generation(
            db,
            user.id,
            cfg,
            AiGeneration(
                owner_id=user.id,
                project_id=payload.project_id,
                kind="beat",
                provider=provider_label,
                prompt=payload.prompt,
                attempts=2,
                valid=False,
                latency_ms=elapsed_ms,
                cost_estimate=0.0,
                metadata_json={"genre": payload.genre, "error": "invalid_provider_output"},
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="AI beat provider returned an invalid response. Please try again.",
        ) from exc

    warnings = list(result.warnings)
    if music_failure_reasons:
        music_summary = "; ".join(music_failure_reasons)
        warnings.insert(
            0,
            f"Music audio provider ({', '.join(music_failed_providers)}) unavailable "
            f"({music_summary}); fell back to {result.provider}.",
        )
        if used_fallback:
            fallback_reason = (
                f"{music_summary}; {fallback_reason}" if fallback_reason else music_summary
            )

    db.add(
        AiGeneration(
            owner_id=user.id,
            project_id=payload.project_id,
            kind="beat",
            provider=result.provider[:64],
            prompt=payload.prompt,
            attempts=result.attempts,
            valid=True,
            latency_ms=result.latency_ms,
            cost_estimate=result.cost_estimate,
            metadata_json={
                "genre": payload.genre,
                "bars": payload.bars,
                "roles": roles,
                "parts_count": len(result.parts),
                "used_fallback": used_fallback,
                "fallback_reason": fallback_reason,
                "audio_generated": False,
                "usage": _usage_to_dict(result.token_usage),
            },
        )
    )
    db.flush()

    return BeatGenerateResponse(
        pattern_name=result.pattern_name,
        step_count=result.step_count,
        length_beats=result.length_beats,
        swing=result.swing,
        parts=[AiGeneratedPartRead.model_validate(p) for p in result.parts],
        arrangement_sections=[
            AiArrangementSectionRead.model_validate(s) for s in result.arrangement_sections
        ],
        total_bars=result.total_bars,
        suggested_bpm=effective_bpm,
        suggested_key=effective_key,
        style_profile=result.style_profile or plan.style.id,
        generated_audio=None,
        provider=result.provider,
        model=extract_model_name(result.provider),
        used_fallback=used_fallback,
        fallback_reason=fallback_reason,
        attempts=result.attempts,
        latency_ms=result.latency_ms,
        cost_estimate=result.cost_estimate,
        usage=_to_usage_read(result.token_usage),
        warnings=warnings,
        context=_serialize_context(ctx),
        quota=QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining),
    )


@router.post("/fill", response_model=FillGenerateResponse)
def generate_context_fill(
    payload: FillGenerateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> FillGenerateResponse:
    cfg = _get_settings(request)
    health = _get_health_store(request)
    _assert_project_ownership(db, user.id, payload.project_id)
    qs = _consume_quota_durable(db, user.id, cfg)

    channels = payload.channels
    patterns = payload.patterns
    playlist_lanes = payload.playlist_lanes
    if payload.project_id is not None and not channels and not patterns:
        channels, patterns, playlist_lanes = _load_project_snapshot_for_context(
            db, user.id, payload.project_id
        )

    analyzer = ProjectContextAnalyzer()
    ctx = analyzer.analyze(
        key=payload.key,
        bpm=payload.bpm,
        time_signature=payload.time_signature,
        channels=channels,
        patterns=patterns,
        playlist_lanes=playlist_lanes,
        bar_start=payload.bar_start,
        bar_end=payload.bar_end,
    )

    bars = payload.bar_end - payload.bar_start
    override_provider = getattr(request.app.state, "beat_fill_provider_override", None)
    fill_req = BeatFillRequest(
        mode="fill",
        prompt=payload.prompt,
        genre=payload.genre,
        key=payload.key,
        bpm=payload.bpm,
        bars=bars,
        time_signature=payload.time_signature,
        scale_lock=payload.scale_lock,
        target_roles=list(payload.target_roles),
        fill_mode=payload.fill_mode,
        context=ctx,
    )

    start_ns = time.monotonic_ns()
    try:
        result, used_fallback, fallback_reason = _run_beat_fill_with_failover(
            kind_label="fill",
            beat_req=fill_req,
            cfg=cfg,
            override_provider=override_provider,
            health=health,
        )
    except (RuntimeError, httpx.HTTPError) as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        provider_label = getattr(override_provider, "name", cfg.llm_provider)[:64]
        _persist_failed_generation(
            db,
            user.id,
            cfg,
            AiGeneration(
                owner_id=user.id,
                project_id=payload.project_id,
                kind="fill",
                provider=provider_label,
                prompt=payload.prompt,
                attempts=1,
                valid=False,
                latency_ms=elapsed_ms,
                cost_estimate=0.0,
                metadata_json={
                    "fill_mode": payload.fill_mode,
                    "error": "upstream_provider_error",
                },
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI context fill provider request failed. Please retry shortly.",
        ) from exc
    except ValueError as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        provider_label = getattr(override_provider, "name", cfg.llm_provider)[:64]
        _persist_failed_generation(
            db,
            user.id,
            cfg,
            AiGeneration(
                owner_id=user.id,
                project_id=payload.project_id,
                kind="fill",
                provider=provider_label,
                prompt=payload.prompt,
                attempts=2,
                valid=False,
                latency_ms=elapsed_ms,
                cost_estimate=0.0,
                metadata_json={
                    "fill_mode": payload.fill_mode,
                    "error": "invalid_provider_output",
                },
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="AI context fill provider returned an invalid response. Please try again.",
        ) from exc

    db.add(
        AiGeneration(
            owner_id=user.id,
            project_id=payload.project_id,
            kind="fill",
            provider=result.provider[:64],
            prompt=payload.prompt,
            attempts=result.attempts,
            valid=True,
            latency_ms=result.latency_ms,
            cost_estimate=result.cost_estimate,
            metadata_json={
                "fill_mode": payload.fill_mode,
                "bar_start": payload.bar_start,
                "bar_end": payload.bar_end,
                "target_roles": list(payload.target_roles),
                "detected_key": ctx.detected_key,
                "parts_count": len(result.parts),
                "used_fallback": used_fallback,
                "fallback_reason": fallback_reason,
                "usage": _usage_to_dict(result.token_usage),
            },
        )
    )
    db.flush()

    return FillGenerateResponse(
        pattern_name=result.pattern_name,
        step_count=result.step_count,
        length_beats=result.length_beats,
        swing=result.swing,
        bar_start=payload.bar_start,
        bar_end=payload.bar_end,
        fill_mode=payload.fill_mode,
        parts=[AiGeneratedPartRead.model_validate(p) for p in result.parts],
        provider=result.provider,
        model=extract_model_name(result.provider),
        used_fallback=used_fallback,
        fallback_reason=fallback_reason,
        attempts=result.attempts,
        latency_ms=result.latency_ms,
        cost_estimate=result.cost_estimate,
        usage=_to_usage_read(result.token_usage),
        warnings=result.warnings,
        context=_serialize_context(ctx),
        quota=QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining),
    )
