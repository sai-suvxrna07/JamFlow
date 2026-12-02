from __future__ import annotations

import base64
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.config import Settings
from musico_api.providers.base import ChordRequest, MelodyRequest
from musico_api.providers.chords import Music21ChordProvider
from musico_api.providers.melody import MelodyGeneratorService, select_melody_provider
from musico_api.quota import consume_generation_quota, get_quota_status
from musico_api.schemas import (
    ChordItemRead,
    ChordSuggestRequest,
    ChordSuggestResponse,
    MelodyGenerateRequest,
    MelodyGenerateResponse,
    QuotaRead,
)

router = APIRouter(prefix="/ai", tags=["ai"])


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

    override_provider = getattr(request.app.state, "melody_provider_override", None)
    provider = override_provider or select_melody_provider(cfg)
    service = MelodyGeneratorService(provider)

    try:
        result = service.generate(
            MelodyRequest(
                prompt=payload.prompt,
                key=payload.key,
                bpm=payload.bpm,
                bars=payload.bars,
                time_signature=payload.time_signature,
            )
        )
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
