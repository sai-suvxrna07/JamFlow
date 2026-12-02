import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import (
    Asset,
    AutomationClip,
    Channel,
    MixerInsert,
    Pattern,
    PlaylistItem,
    PlaylistLane,
    Project,
    Track,
)
from musico_api.schemas import (
    AutomationClipRead,
    ChannelRead,
    DawProjectRead,
    DawSaveRequest,
    MixerInsertRead,
    PatternChannelData,
    PatternRead,
    PlaylistItemRead,
    PlaylistLaneRead,
    ProjectRead,
)

router = APIRouter(prefix="/projects", tags=["daw"])

LEGACY_COLORS = ("#38bdf8", "#2dd4bf", "#f59e0b", "#a78bfa", "#fb7185", "#84cc16")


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
            selectinload(Project.playlist_lanes).selectinload(PlaylistLane.items),
            selectinload(Project.mixer_inserts),
            selectinload(Project.automation_clips),
            selectinload(Project.tracks).selectinload(Track.clips),
        )
        .where(Project.id == project_id, Project.owner_id == owner_id)
    )
    project = db.scalar(stmt)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return project


def _build_legacy_daw_projection(project: Project) -> DawProjectRead:
    """Deterministically upgrade a Phase 2-4 tracks/clips project into DAW channels, patterns,
    and playlist lanes on read without mutating or losing legacy tracks/clips."""
    now = project.updated_at
    sorted_tracks = sorted(project.tracks, key=lambda t: (t.order, t.created_at))

    channels: list[ChannelRead] = []
    patterns: list[PatternRead] = []
    lanes: list[PlaylistLaneRead] = []

    for idx, track in enumerate(sorted_tracks):
        color = LEGACY_COLORS[idx % len(LEGACY_COLORS)]
        lane_id = uuid.uuid5(project.id, f"legacy-lane-{track.id}")
        lane_items: list[PlaylistItemRead] = []

        if track.kind == "midi":
            channel_id = uuid.uuid5(project.id, f"legacy-channel-{track.id}")
            channels.append(
                ChannelRead(
                    id=channel_id,
                    project_id=project.id,
                    name=track.name,
                    kind="synth",
                    color=color,
                    instrument_json={"waveform": "triangle", "rootNote": 60},
                    asset_id=None,
                    volume=min(2.0, max(0.0, track.gain)),
                    pan=0.0,
                    muted=track.muted,
                    solo=track.solo,
                    mixer_insert_index=min(16, idx + 1),
                    order=len(channels),
                    created_at=track.created_at,
                    updated_at=now,
                )
            )
            for clip in sorted(track.clips, key=lambda c: (c.start_beat, c.created_at)):
                pat_id = uuid.uuid5(project.id, f"legacy-pattern-{clip.id}")
                length_beats = max(1.0, float(clip.length_beats))
                step_count: int = 16 if length_beats <= 4.0 else (32 if length_beats <= 8.0 else 64)
                notes = clip.midi_json or []
                patterns.append(
                    PatternRead(
                        id=pat_id,
                        project_id=project.id,
                        name=clip.name,
                        color=color,
                        length_beats=min(64.0, length_beats),
                        step_count=step_count,  # type: ignore[arg-type]
                        swing=0.0,
                        channel_data={
                            str(channel_id): PatternChannelData.model_validate(
                                {"steps": [], "notes": notes}
                            )
                        },
                        order=len(patterns),
                        created_at=clip.created_at,
                        updated_at=clip.updated_at,
                    )
                )
                lane_items.append(
                    PlaylistItemRead(
                        id=uuid.uuid5(project.id, f"legacy-item-{clip.id}"),
                        lane_id=lane_id,
                        kind="pattern",
                        name=clip.name,
                        color=color,
                        start_beat=clip.start_beat,
                        length_beats=clip.length_beats,
                        offset_beats=0.0,
                        pattern_id=pat_id,
                        asset_id=None,
                        automation_clip_id=None,
                        storage_path=None,
                        created_at=clip.created_at,
                        updated_at=clip.updated_at,
                    )
                )
        else:
            for clip in sorted(track.clips, key=lambda c: (c.start_beat, c.created_at)):
                lane_items.append(
                    PlaylistItemRead(
                        id=uuid.uuid5(project.id, f"legacy-item-{clip.id}"),
                        lane_id=lane_id,
                        kind="audio",
                        name=clip.name,
                        color=color,
                        start_beat=clip.start_beat,
                        length_beats=clip.length_beats,
                        offset_beats=0.0,
                        pattern_id=None,
                        asset_id=None,
                        automation_clip_id=None,
                        storage_path=clip.storage_path,
                        created_at=clip.created_at,
                        updated_at=clip.updated_at,
                    )
                )

        lanes.append(
            PlaylistLaneRead(
                id=lane_id,
                project_id=project.id,
                name=track.name,
                color=color,
                muted=track.muted,
                solo=track.solo,
                height_px=64,
                order=idx,
                items=lane_items,
                created_at=track.created_at,
                updated_at=now,
            )
        )

    return DawProjectRead(
        project=ProjectRead.model_validate(project),
        channels=channels,
        patterns=patterns,
        playlist_lanes=lanes,
    )


def _serialize_daw(project: Project) -> DawProjectRead:
    if (
        not project.channels
        and not project.patterns
        and not project.playlist_lanes
        and project.tracks
    ):
        return _build_legacy_daw_projection(project)

    sorted_channels = sorted(project.channels, key=lambda c: (c.order, c.created_at))
    sorted_patterns = sorted(project.patterns, key=lambda p: (p.order, p.created_at))
    sorted_lanes = sorted(project.playlist_lanes, key=lambda lane: (lane.order, lane.created_at))
    sorted_inserts = sorted(project.mixer_inserts, key=lambda ins: ins.insert_index)
    sorted_auto = sorted(project.automation_clips, key=lambda clip: (clip.created_at, str(clip.id)))
    lane_reads: list[PlaylistLaneRead] = []
    for lane in sorted_lanes:
        lane.items.sort(key=lambda item: (item.start_beat, item.created_at))
        lane_reads.append(PlaylistLaneRead.model_validate(lane))

    return DawProjectRead(
        project=ProjectRead.model_validate(project),
        channels=[ChannelRead.model_validate(ch) for ch in sorted_channels],
        patterns=[PatternRead.model_validate(pat) for pat in sorted_patterns],
        playlist_lanes=lane_reads,
        mixer_inserts=[MixerInsertRead.model_validate(ins) for ins in sorted_inserts],
        automation_clips=[AutomationClipRead.model_validate(clip) for clip in sorted_auto],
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
    if payload.playlist_lanes is not None:
        for lane_in in payload.playlist_lanes:
            for item_in in lane_in.items:
                if item_in.asset_id is not None:
                    referenced_asset_ids.add(item_in.asset_id)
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

    # Flush patterns first so playlist_items FK references are valid
    db.flush()

    kept_auto_ids: set[uuid.UUID] = {clip.id for clip in project.automation_clips}
    if payload.automation_clips is not None:
        existing_auto = {clip.id: clip for clip in project.automation_clips}
        kept_auto_ids = set()
        for clip_in in payload.automation_clips:
            points_data = [pt.model_dump(mode="json") for pt in clip_in.points_json]
            clip = existing_auto.get(clip_in.id) if clip_in.id else None
            if clip is None:
                clip = AutomationClip(
                    id=clip_in.id or uuid.uuid4(),
                    project_id=project.id,
                    name=clip_in.name,
                    target_type=clip_in.target_type,
                    target_id=clip_in.target_id,
                    param_path=clip_in.param_path,
                    min_val=clip_in.min_val,
                    max_val=clip_in.max_val,
                    color=clip_in.color,
                    points_json=points_data,
                )
                project.automation_clips.append(clip)
            else:
                clip.name = clip_in.name
                clip.target_type = clip_in.target_type
                clip.target_id = clip_in.target_id
                clip.param_path = clip_in.param_path
                clip.min_val = clip_in.min_val
                clip.max_val = clip_in.max_val
                clip.color = clip_in.color
                clip.points_json = points_data
                clip.updated_at = now
            kept_auto_ids.add(clip.id)

        for clip in list(project.automation_clips):
            if clip.id not in kept_auto_ids:
                project.automation_clips.remove(clip)
        db.flush()

    if payload.playlist_lanes is not None:
        for lane_in in payload.playlist_lanes:
            for item_in in lane_in.items:
                if item_in.kind == "pattern" and item_in.pattern_id not in kept_pattern_ids:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            "Playlist pattern item references a pattern that does not exist "
                            "in this project."
                        ),
                    )
                if (
                    item_in.kind == "automation"
                    and item_in.automation_clip_id is not None
                    and item_in.automation_clip_id not in kept_auto_ids
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            "Playlist automation item references an automation clip that does "
                            "not exist in this project."
                        ),
                    )

        existing_lanes = {lane.id: lane for lane in project.playlist_lanes}
        kept_lane_ids: set[uuid.UUID] = set()
        for idx, lane_in in enumerate(payload.playlist_lanes):
            lane = existing_lanes.get(lane_in.id) if lane_in.id else None
            if lane is None:
                lane = PlaylistLane(
                    id=lane_in.id or uuid.uuid4(),
                    project_id=project.id,
                    name=lane_in.name,
                    color=lane_in.color,
                    muted=lane_in.muted,
                    solo=lane_in.solo,
                    height_px=lane_in.height_px,
                    order=lane_in.order if lane_in.order is not None else idx,
                )
                project.playlist_lanes.append(lane)
                existing_items: dict[uuid.UUID, PlaylistItem] = {}
            else:
                lane.name = lane_in.name
                lane.color = lane_in.color
                lane.muted = lane_in.muted
                lane.solo = lane_in.solo
                lane.height_px = lane_in.height_px
                lane.order = lane_in.order if lane_in.order is not None else idx
                lane.updated_at = now
                existing_items = {item.id: item for item in lane.items}
            kept_lane_ids.add(lane.id)

            kept_item_ids: set[uuid.UUID] = set()
            for item_in in lane_in.items:
                item = existing_items.get(item_in.id) if item_in.id else None
                if item is None:
                    item = PlaylistItem(
                        id=item_in.id or uuid.uuid4(),
                        lane_id=lane.id,
                        kind=item_in.kind,
                        name=item_in.name,
                        color=item_in.color,
                        start_beat=item_in.start_beat,
                        length_beats=item_in.length_beats,
                        offset_beats=item_in.offset_beats,
                        pattern_id=item_in.pattern_id,
                        asset_id=item_in.asset_id,
                        automation_clip_id=item_in.automation_clip_id,
                        storage_path=item_in.storage_path,
                    )
                    lane.items.append(item)
                else:
                    item.kind = item_in.kind
                    item.name = item_in.name
                    item.color = item_in.color
                    item.start_beat = item_in.start_beat
                    item.length_beats = item_in.length_beats
                    item.offset_beats = item_in.offset_beats
                    item.pattern_id = item_in.pattern_id
                    item.asset_id = item_in.asset_id
                    item.automation_clip_id = item_in.automation_clip_id
                    item.storage_path = item_in.storage_path
                    item.updated_at = now
                kept_item_ids.add(item.id)

            for item in list(lane.items):
                if item.id not in kept_item_ids:
                    lane.items.remove(item)

        for lane in list(project.playlist_lanes):
            if lane.id not in kept_lane_ids:
                project.playlist_lanes.remove(lane)

    if payload.mixer_inserts is not None:
        existing_by_idx = {ins.insert_index: ins for ins in project.mixer_inserts}
        kept_indices: set[int] = set()
        for ins_in in payload.mixer_inserts:
            effects_data = [slot.model_dump(mode="json") for slot in ins_in.effects_json]
            sends_data = [send.model_dump(mode="json") for send in ins_in.sends_json]
            ins = existing_by_idx.get(ins_in.insert_index)
            if ins is None:
                ins = MixerInsert(
                    id=ins_in.id or uuid.uuid4(),
                    project_id=project.id,
                    insert_index=ins_in.insert_index,
                    name=ins_in.name,
                    color=ins_in.color,
                    volume=ins_in.volume,
                    pan=ins_in.pan,
                    stereo_width=ins_in.stereo_width,
                    muted=ins_in.muted,
                    solo=ins_in.solo,
                    effects_json=effects_data,
                    sends_json=sends_data,
                )
                project.mixer_inserts.append(ins)
            else:
                ins.name = ins_in.name
                ins.color = ins_in.color
                ins.volume = ins_in.volume
                ins.pan = ins_in.pan
                ins.stereo_width = ins_in.stereo_width
                ins.muted = ins_in.muted
                ins.solo = ins_in.solo
                ins.effects_json = effects_data
                ins.sends_json = sends_data
                ins.updated_at = now
            kept_indices.add(ins_in.insert_index)

        for ins in list(project.mixer_inserts):
            if ins.insert_index not in kept_indices:
                project.mixer_inserts.remove(ins)

    db.flush()
    db.expire(project)
    reloaded = _load_owned_daw_project(db, project_id=project_id, owner_id=current_user.id)
    return _serialize_daw(reloaded)
