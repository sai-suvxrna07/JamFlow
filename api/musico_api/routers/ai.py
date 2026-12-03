from __future__ import annotations

import base64
import logging
import re
import time
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.config import Settings
from musico_api.models import AiGeneration, Channel, Pattern, PlaylistLane, Project
from musico_api.providers.base import ChordRequest, MelodyRequest, MelodyResult
from musico_api.providers.beat_fill import (
    BeatFillRequest,
    BeatFillResult,
    BeatFillService,
    RuleBasedMockBeatFillProvider,
    select_beat_fill_provider,
)
from musico_api.providers.chords import Music21ChordProvider
from musico_api.providers.context import AnalyzedProjectContext, ProjectContextAnalyzer
from musico_api.providers.melody import (
    MelodyGeneratorService,
    RuleBasedMockMelodyProvider,
    select_melody_provider,
)
from musico_api.quota import consume_generation_quota, get_quota_status
from musico_api.schemas import (
    AiGeneratedPartRead,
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
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ai", tags=["ai"])

_SENSITIVE_KEY_PARAM_RE = re.compile(r"([?&]key=)[^&\s'\"]+", re.IGNORECASE)


def _sanitize_error_for_log(exc: Exception) -> str:
    return _SENSITIVE_KEY_PARAM_RE.sub(r"\1[REDACTED]", str(exc))


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get("/quota", response_model=QuotaRead)
def read_quota(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> QuotaRead:
    cfg = _get_settings(request)
    qs = get_quota_status(db, user.id, daily_limit=cfg.daily_generation_limit)
    return QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining)


@router.post("/melody", response_model=MelodyGenerateResponse)
def generate_melody(
    payload: MelodyGenerateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> MelodyGenerateResponse:
    cfg = _get_settings(request)
    qs = consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)

    llm_mode = cfg.llm_provider.lower().strip()
    melody_req = MelodyRequest(
        prompt=payload.prompt,
        key=payload.key,
        bpm=payload.bpm,
        bars=payload.bars,
        time_signature=payload.time_signature,
    )

    override_provider = getattr(request.app.state, "melody_provider_override", None)
    provider_name = getattr(override_provider, "name", llm_mode)
    try:
        provider = override_provider or select_melody_provider(cfg)
        provider_name = provider.name
        service = MelodyGeneratorService(provider)
        result = service.generate(melody_req)
    except (RuntimeError, httpx.HTTPError) as exc:
        logger.warning(
            "AI melody provider '%s' failed (mode=%s): %s",
            provider_name,
            llm_mode,
            _sanitize_error_for_log(exc),
        )
        if llm_mode == "auto" and provider_name != "mock":
            fallback = MelodyGeneratorService(RuleBasedMockMelodyProvider()).generate(melody_req)
            result = MelodyResult(
                notes=fallback.notes,
                midi_bytes=fallback.midi_bytes,
                provider=fallback.provider,
                attempts=fallback.attempts,
                warnings=[
                    f"Upstream AI provider ({provider_name}) unavailable; "
                    "used built-in melody generator."
                ],
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI melody provider request failed. Please retry shortly.",
            ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    return MelodyGenerateResponse(
        notes=result.notes,
        midi_base64=base64.b64encode(result.midi_bytes).decode("ascii"),
        provider=result.provider,
        attempts=result.attempts,
        warnings=result.warnings,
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
        qs = consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)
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
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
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
    qs = consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)

    analyzer = ProjectContextAnalyzer()
    ctx = analyzer.analyze(
        key=payload.key,
        bpm=payload.bpm,
        time_signature=payload.time_signature,
        bar_start=0,
        bar_end=payload.bars,
    )

    roles: list[str] = ["drums"]
    if payload.include_bass:
        roles.append("bass")
    if payload.include_melody:
        roles.append("lead")

    llm_mode = cfg.llm_provider.lower().strip()
    override_provider = getattr(request.app.state, "beat_fill_provider_override", None)
    provider = override_provider or select_beat_fill_provider(cfg)
    service = BeatFillService(provider)
    beat_req = BeatFillRequest(
        mode="beat",
        prompt=payload.prompt,
        genre=payload.genre,
        key=payload.key,
        bpm=payload.bpm,
        bars=payload.bars,
        time_signature=payload.time_signature,
        scale_lock=payload.scale_lock,
        target_roles=roles,
        context=ctx,
    )

    start_ns = time.monotonic_ns()
    try:
        result = service.generate(beat_req)
    except (RuntimeError, httpx.HTTPError) as exc:
        logger.warning(
            "AI beat provider '%s' failed (mode=%s): %s",
            provider.name,
            llm_mode,
            _sanitize_error_for_log(exc),
        )
        if llm_mode == "auto" and provider.name != "mock":
            fallback = BeatFillService(RuleBasedMockBeatFillProvider()).generate(beat_req)
            result = BeatFillResult(
                pattern_name=fallback.pattern_name,
                step_count=fallback.step_count,
                length_beats=fallback.length_beats,
                swing=fallback.swing,
                parts=fallback.parts,
                provider=fallback.provider,
                attempts=fallback.attempts,
                latency_ms=int((time.monotonic_ns() - start_ns) / 1_000_000),
                cost_estimate=0.0,
                warnings=[
                    *fallback.warnings,
                    f"Upstream AI provider ({provider.name}) unavailable; "
                    "used built-in beat generator.",
                ],
            )
        else:
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            db.add(
                AiGeneration(
                    owner_id=user.id,
                    project_id=payload.project_id,
                    kind="beat",
                    provider=provider.name,
                    prompt=payload.prompt,
                    attempts=1,
                    valid=False,
                    latency_ms=elapsed_ms,
                    cost_estimate=0.0,
                    metadata_json={"genre": payload.genre, "error": "upstream_provider_error"},
                )
            )
            db.flush()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI beat provider request failed. Please retry shortly.",
            ) from exc
    except ValueError as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        db.add(
            AiGeneration(
                owner_id=user.id,
                project_id=payload.project_id,
                kind="beat",
                provider=provider.name,
                prompt=payload.prompt,
                attempts=service.max_attempts,
                valid=False,
                latency_ms=elapsed_ms,
                cost_estimate=0.0,
                metadata_json={"genre": payload.genre, "error": str(exc)},
            )
        )
        db.flush()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    db.add(
        AiGeneration(
            owner_id=user.id,
            project_id=payload.project_id,
            kind="beat",
            provider=result.provider,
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
        provider=result.provider,
        attempts=result.attempts,
        latency_ms=result.latency_ms,
        cost_estimate=result.cost_estimate,
        warnings=result.warnings,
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
    qs = consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)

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
    llm_mode = cfg.llm_provider.lower().strip()
    override_provider = getattr(request.app.state, "beat_fill_provider_override", None)
    provider = override_provider or select_beat_fill_provider(cfg)
    service = BeatFillService(provider)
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
        result = service.generate(fill_req)
    except (RuntimeError, httpx.HTTPError) as exc:
        logger.warning(
            "AI fill provider '%s' failed (mode=%s): %s",
            provider.name,
            llm_mode,
            _sanitize_error_for_log(exc),
        )
        if llm_mode == "auto" and provider.name != "mock":
            fallback = BeatFillService(RuleBasedMockBeatFillProvider()).generate(fill_req)
            result = BeatFillResult(
                pattern_name=fallback.pattern_name,
                step_count=fallback.step_count,
                length_beats=fallback.length_beats,
                swing=fallback.swing,
                parts=fallback.parts,
                provider=fallback.provider,
                attempts=fallback.attempts,
                latency_ms=int((time.monotonic_ns() - start_ns) / 1_000_000),
                cost_estimate=0.0,
                warnings=[
                    *fallback.warnings,
                    f"Upstream AI provider ({provider.name}) unavailable; "
                    "used built-in fill generator.",
                ],
            )
        else:
            elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
            db.add(
                AiGeneration(
                    owner_id=user.id,
                    project_id=payload.project_id,
                    kind="fill",
                    provider=provider.name,
                    prompt=payload.prompt,
                    attempts=1,
                    valid=False,
                    latency_ms=elapsed_ms,
                    cost_estimate=0.0,
                    metadata_json={
                        "fill_mode": payload.fill_mode,
                        "error": "upstream_provider_error",
                    },
                )
            )
            db.flush()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI context fill provider request failed. Please retry shortly.",
            ) from exc
    except ValueError as exc:
        elapsed_ms = int((time.monotonic_ns() - start_ns) / 1_000_000)
        db.add(
            AiGeneration(
                owner_id=user.id,
                project_id=payload.project_id,
                kind="fill",
                provider=provider.name,
                prompt=payload.prompt,
                attempts=service.max_attempts,
                valid=False,
                latency_ms=elapsed_ms,
                cost_estimate=0.0,
                metadata_json={"fill_mode": payload.fill_mode, "error": str(exc)},
            )
        )
        db.flush()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    db.add(
        AiGeneration(
            owner_id=user.id,
            project_id=payload.project_id,
            kind="fill",
            provider=result.provider,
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
        attempts=result.attempts,
        latency_ms=result.latency_ms,
        cost_estimate=result.cost_estimate,
        warnings=result.warnings,
        context=_serialize_context(ctx),
        quota=QuotaRead(date=qs.date, used=qs.used, limit=qs.limit, remaining=qs.remaining),
    )
