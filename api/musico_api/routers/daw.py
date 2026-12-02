import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import Asset, Channel, Pattern, Project
from musico_api.schemas import (
    ChannelRead,
    DawProjectRead,
    DawSaveRequest,
    PatternRead,
    ProjectRead,
)

router = APIRouter(prefix="/projects", tags=["daw"])


def _load_owned_daw_project(
    db: Session,
    project_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> Project:
    stmt = (
        select(Project)
        .options(
            selectinload(Project.channels),
            selectinload(Project.patterns),
        )
        .where(Project.id == project_id, Project.owner_id == owner_id)
    )
    project = db.scalar(stmt)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return project


def _serialize_daw(project: Project) -> DawProjectRead:
    sorted_channels = sorted(project.channels, key=lambda c: (c.order, c.created_at))
    sorted_patterns = sorted(project.patterns, key=lambda p: (p.order, p.created_at))
    return DawProjectRead(
        project=ProjectRead.model_validate(project),
        channels=[ChannelRead.model_validate(ch) for ch in sorted_channels],
        patterns=[PatternRead.model_validate(pat) for pat in sorted_patterns],
    )


def _verify_owned_assets(
    db: Session,
    owner_id: uuid.UUID,
    asset_ids: set[uuid.UUID],
) -> None:
    if not asset_ids:
        return
    rows = db.scalars(
        select(Asset.id).where(Asset.id.in_(asset_ids), Asset.owner_id == owner_id)
    ).all()
    if len(set(rows)) != len(asset_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more referenced assets were not found or are not owned by this user.",
        )


@router.get("/{project_id}/daw", response_model=DawProjectRead)
def get_daw_project(
    project_id: uuid.UUID,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> DawProjectRead:
    project = _load_owned_daw_project(db, project_id=project_id, owner_id=current_user.id)
    return _serialize_daw(project)


@router.put("/{project_id}/daw", response_model=DawProjectRead)
def save_daw_project(
    project_id: uuid.UUID,
    payload: DawSaveRequest,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> DawProjectRead:
    project = _load_owned_daw_project(db, project_id=project_id, owner_id=current_user.id)
    now = datetime.now(UTC)

    referenced_asset_ids = {ch.asset_id for ch in payload.channels if ch.asset_id is not None}
    _verify_owned_assets(db, owner_id=current_user.id, asset_ids=referenced_asset_ids)

    if payload.title is not None:
        project.title = payload.title.strip()
    if payload.bpm is not None:
        project.bpm = payload.bpm
    if payload.key is not None:
        project.key = payload.key.strip()
    if payload.time_signature is not None:
        project.time_signature = payload.time_signature
    if payload.workspace_json is not None:
        project.workspace_json = payload.workspace_json
    if payload.swing is not None:
        project.swing = payload.swing
    if payload.playback_mode is not None:
        project.playback_mode = payload.playback_mode
    project.updated_at = now

    existing_channels = {ch.id: ch for ch in project.channels}
    kept_channel_ids: set[uuid.UUID] = set()
    for idx, ch_in in enumerate(payload.channels):
        channel = existing_channels.get(ch_in.id) if ch_in.id else None
        if channel is None:
            channel = Channel(
                id=ch_in.id or uuid.uuid4(),
                project_id=project.id,
                name=ch_in.name,
                kind=ch_in.kind,
                color=ch_in.color,
                instrument_json=dict(ch_in.instrument_json),
                asset_id=ch_in.asset_id,
                volume=ch_in.volume,
                pan=ch_in.pan,
                muted=ch_in.muted,
                solo=ch_in.solo,
                mixer_insert_index=ch_in.mixer_insert_index,
                order=ch_in.order if ch_in.order is not None else idx,
            )
            project.channels.append(channel)
        else:
            channel.name = ch_in.name
            channel.kind = ch_in.kind
            channel.color = ch_in.color
            channel.instrument_json = dict(ch_in.instrument_json)
            channel.asset_id = ch_in.asset_id
            channel.volume = ch_in.volume
            channel.pan = ch_in.pan
            channel.muted = ch_in.muted
            channel.solo = ch_in.solo
            channel.mixer_insert_index = ch_in.mixer_insert_index
            channel.order = ch_in.order if ch_in.order is not None else idx
            channel.updated_at = now
        kept_channel_ids.add(channel.id)

    for channel in list(project.channels):
        if channel.id not in kept_channel_ids:
            project.channels.remove(channel)

    existing_patterns = {pat.id: pat for pat in project.patterns}
    kept_pattern_ids: set[uuid.UUID] = set()
    for idx, pat_in in enumerate(payload.patterns):
        serialized_data = {
            ch_id: ch_data.model_dump() for ch_id, ch_data in pat_in.channel_data.items()
        }
        pattern = existing_patterns.get(pat_in.id) if pat_in.id else None
        if pattern is None:
            pattern = Pattern(
                id=pat_in.id or uuid.uuid4(),
                project_id=project.id,
                name=pat_in.name,
                color=pat_in.color,
                length_beats=pat_in.length_beats,
                step_count=pat_in.step_count,
                swing=pat_in.swing,
                channel_data=serialized_data,
                order=pat_in.order if pat_in.order is not None else idx,
            )
            project.patterns.append(pattern)
        else:
            pattern.name = pat_in.name
            pattern.color = pat_in.color
            pattern.length_beats = pat_in.length_beats
            pattern.step_count = pat_in.step_count
            pattern.swing = pat_in.swing
            pattern.channel_data = serialized_data
            pattern.order = pat_in.order if pat_in.order is not None else idx
            pattern.updated_at = now
        kept_pattern_ids.add(pattern.id)

    for pattern in list(project.patterns):
        if pattern.id not in kept_pattern_ids:
            project.patterns.remove(pattern)

    db.flush()
    db.expire(project)
    reloaded = _load_owned_daw_project(db, project_id=project_id, owner_id=current_user.id)
    return _serialize_daw(reloaded)
