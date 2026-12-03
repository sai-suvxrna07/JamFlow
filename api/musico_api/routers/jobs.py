from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import Asset, Job, Project
from musico_api.quota import consume_generation_quota
from musico_api.schemas import (
    AudioToMidiJobCreate,
    JobRead,
    StemJobCreate,
    TextToAudioJobCreate,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=list[JobRead])
def list_jobs(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
    project_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[JobRead]:
    stmt = select(Job).where(Job.owner_id == user.id).order_by(Job.created_at.desc()).limit(50)
    if project_id is not None:
        stmt = stmt.where(Job.project_id == project_id)
    jobs = db.scalars(stmt).all()
    return [JobRead.model_validate(job) for job in jobs]


@router.get("/{job_id}", response_model=JobRead)
def get_job(
    job_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> JobRead:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.owner_id == user.id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return JobRead.model_validate(job)


@router.post("/stems", response_model=JobRead, status_code=status.HTTP_202_ACCEPTED)
def create_stem_separation_job(
    payload: StemJobCreate,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> JobRead:
    asset = db.scalar(select(Asset).where(Asset.id == payload.asset_id, Asset.owner_id == user.id))
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio asset not found.")

    project_id = payload.project_id or asset.project_id
    if project_id is not None:
        owned_proj = db.scalar(
            select(Project.id).where(Project.id == project_id, Project.owner_id == user.id)
        )
        if owned_proj is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    cfg = request.app.state.settings
    consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)

    job = Job(
        owner_id=user.id,
        project_id=project_id,
        type="stem_separation",
        status="queued",
        input={
            "asset_id": str(asset.id),
            "storage_path": asset.storage_path,
            "duration_s": asset.duration_s,
            "model": payload.model,
        },
    )
    db.add(job)
    db.flush()
    db.refresh(job)
    return JobRead.model_validate(job)


@router.post("/text-to-audio", response_model=JobRead, status_code=status.HTTP_202_ACCEPTED)
def create_text_to_audio_job(
    payload: TextToAudioJobCreate,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> JobRead:
    cfg = request.app.state.settings
    if not cfg.enable_musicgen:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Text-to-audio (Meta MusicGen, CC-BY-NC 4.0 non-commercial only) is disabled "
                "until ENABLE_MUSICGEN=true, REPLICATE_API_TOKEN, and MONTHLY_GPU_BUDGET_USD "
                "are explicitly configured."
            ),
        )

    if payload.project_id is not None:
        owned_proj = db.scalar(
            select(Project.id).where(Project.id == payload.project_id, Project.owner_id == user.id)
        )
        if owned_proj is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)

    job = Job(
        owner_id=user.id,
        project_id=payload.project_id,
        type="text_to_audio",
        status="queued",
        input={
            "prompt": payload.prompt,
            "duration_s": payload.duration_s,
            "model": "facebook/musicgen-small",
            "license": "CC-BY-NC-4.0 (non-commercial only)",
        },
    )
    db.add(job)
    db.flush()
    db.refresh(job)
    return JobRead.model_validate(job)


@router.post("/audio-to-midi", response_model=JobRead, status_code=status.HTTP_202_ACCEPTED)
def create_audio_to_midi_job(
    payload: AudioToMidiJobCreate,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> JobRead:
    asset = db.scalar(select(Asset).where(Asset.id == payload.asset_id, Asset.owner_id == user.id))
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio asset not found.")

    project_id = payload.project_id or asset.project_id
    if project_id is not None:
        owned_proj = db.scalar(
            select(Project.id).where(Project.id == project_id, Project.owner_id == user.id)
        )
        if owned_proj is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    cfg = request.app.state.settings
    consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)

    job = Job(
        owner_id=user.id,
        project_id=project_id,
        type="audio_to_midi",
        status="queued",
        input={
            "asset_id": str(asset.id),
            "storage_path": asset.storage_path,
            "duration_s": asset.duration_s,
            "bpm": payload.bpm,
        },
    )
    db.add(job)
    db.flush()
    db.refresh(job)
    return JobRead.model_validate(job)


@router.post("/{job_id}/retry", response_model=JobRead)
def retry_failed_job(
    job_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> JobRead:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.owner_id == user.id).with_for_update())
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job.status != "failed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only failed jobs can be retried (current status: {job.status}).",
        )

    cfg = request.app.state.settings
    retries = int((job.input or {}).get("retry_count", 0) or 0)
    if retries >= cfg.max_job_retries:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This job has already been retried {retries} times. Create a new job.",
        )
    consume_generation_quota(db, user.id, daily_limit=cfg.daily_generation_limit)

    job.input = {**(job.input or {}), "retry_count": retries + 1}
    job.status = "queued"
    job.error = None
    job.started_at = None
    job.finished_at = None
    db.flush()
    db.refresh(job)
    return JobRead.model_validate(job)
