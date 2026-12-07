import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import Clip, Project, Track
from musico_api.schemas import ProjectRead, TimelineRead, TimelineSaveRequest, TrackRead

router = APIRouter(prefix="/projects", tags=["timeline"])


def _load_owned_project_with_tracks(
    db: Session,
    project_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> Project:
    stmt = (
        select(Project)
        .options(selectinload(Project.tracks).selectinload(Track.clips))
        .where(Project.id == project_id, Project.owner_id == owner_id)
    )
    project = db.scalar(stmt)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return project


def _serialize_timeline(project: Project) -> TimelineRead:
    sorted_tracks = sorted(project.tracks, key=lambda t: (t.order, t.created_at))
    track_reads: list[TrackRead] = []
    for track in sorted_tracks:
        track.clips.sort(key=lambda c: (c.start_beat, c.created_at))
        track_reads.append(TrackRead.model_validate(track))
    return TimelineRead(
        project=ProjectRead.model_validate(project),
        tracks=track_reads,
    )


@router.get("/{project_id}/timeline", response_model=TimelineRead)
def get_timeline(
    project_id: uuid.UUID,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> TimelineRead:
    project = _load_owned_project_with_tracks(db, project_id=project_id, owner_id=current_user.id)
    return _serialize_timeline(project)


@router.put("/{project_id}/timeline", response_model=TimelineRead)
def save_timeline(
    project_id: uuid.UUID,
    payload: TimelineSaveRequest,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> TimelineRead:
    project = _load_owned_project_with_tracks(db, project_id=project_id, owner_id=current_user.id)
    now = datetime.now(UTC)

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
    if "lyrics" in payload.model_fields_set:
        project.lyrics = payload.lyrics
    if payload.swing is not None:
        project.swing = payload.swing
    if payload.playback_mode is not None:
        project.playback_mode = payload.playback_mode
    project.updated_at = now

    existing_tracks = {track.id: track for track in project.tracks}
    kept_track_ids: set[uuid.UUID] = set()

    for idx, track_in in enumerate(payload.tracks):
        track = existing_tracks.get(track_in.id) if track_in.id else None
        if track is None:
            track = Track(
                id=track_in.id or uuid.uuid4(),
                project_id=project.id,
                kind=track_in.kind,
                name=track_in.name,
                gain=track_in.gain,
                muted=track_in.muted,
                solo=track_in.solo,
                order=track_in.order if track_in.order is not None else idx,
            )
            project.tracks.append(track)
            existing_clips: dict[uuid.UUID, Clip] = {}
        else:
            track.kind = track_in.kind
            track.name = track_in.name
            track.gain = track_in.gain
            track.muted = track_in.muted
            track.solo = track_in.solo
            track.order = track_in.order if track_in.order is not None else idx
            track.updated_at = now
            existing_clips = {clip.id: clip for clip in track.clips}

        kept_track_ids.add(track.id)

        kept_clip_ids: set[uuid.UUID] = set()
        for clip_in in track_in.clips:
            midi_dump = (
                [note.model_dump() for note in clip_in.midi_json]
                if clip_in.midi_json is not None
                else None
            )
            clip = existing_clips.get(clip_in.id) if clip_in.id else None
            if clip is None:
                clip = Clip(
                    id=clip_in.id or uuid.uuid4(),
                    track_id=track.id,
                    name=clip_in.name,
                    start_beat=clip_in.start_beat,
                    length_beats=clip_in.length_beats,
                    midi_json=midi_dump,
                    storage_path=clip_in.storage_path,
                )
                track.clips.append(clip)
            else:
                clip.name = clip_in.name
                clip.start_beat = clip_in.start_beat
                clip.length_beats = clip_in.length_beats
                clip.midi_json = midi_dump
                clip.storage_path = clip_in.storage_path
                clip.updated_at = now
            kept_clip_ids.add(clip.id)

        for clip in list(track.clips):
            if clip.id not in kept_clip_ids:
                track.clips.remove(clip)

    for track in list(project.tracks):
        if track.id not in kept_track_ids:
            project.tracks.remove(track)

    db.flush()
    db.expire(project)
    reloaded = _load_owned_project_with_tracks(db, project_id=project_id, owner_id=current_user.id)
    return _serialize_timeline(reloaded)
