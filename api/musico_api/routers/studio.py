from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import Project
from musico_api.routers.daw import save_daw_project
from musico_api.schemas import DawSaveRequest, ProjectRead
from musico_api.starter_tracks import STARTER_TRACKS, starter_daw_payload

router = APIRouter(prefix="/studio", tags=["studio"])


class StarterTrackRead(BaseModel):
    id: str
    title: str
    bpm: int
    key: str
    time_signature: str
    blurb: str


class MusicXmlNote(BaseModel):
    pitch: int = Field(ge=0, le=127)
    start: float = Field(ge=0.0)
    duration: float = Field(gt=0.0)
    velocity: float = Field(default=0.85, ge=0.0, le=1.0)


class MusicXmlExportRequest(BaseModel):
    title: str = "Musicly Sketch"
    bpm: int = Field(default=120, ge=20, le=300)
    key: str = "C major"
    time_signature: str = "4/4"
    notes: list[MusicXmlNote] = Field(default_factory=list, max_length=4096)


class MusicXmlExportResponse(BaseModel):
    filename: str
    musicxml: str
    provider: str = "music21"


@router.get("/starters", response_model=list[StarterTrackRead])
def list_starters() -> list[StarterTrackRead]:
    return [StarterTrackRead.model_validate(item) for item in STARTER_TRACKS]


def _create_from_preset(
    preset_id: str,
    current_user: AuthenticatedUser,
    db: Session,
) -> Project:
    try:
        payload = starter_daw_payload(preset_id, uuid.uuid4())
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Unknown starter track."
        ) from exc

    project = Project(
        owner_id=current_user.id,
        title=payload["title"],
        bpm=payload["bpm"],
        key=payload["key"],
        time_signature=payload["time_signature"],
        swing=payload["swing"],
        playback_mode="song",
    )
    db.add(project)
    db.flush()
    db.refresh(project)

    save_payload = DawSaveRequest.model_validate(
        {
            "title": payload["title"],
            "bpm": payload["bpm"],
            "key": payload["key"],
            "time_signature": payload["time_signature"],
            "swing": payload["swing"],
            "playback_mode": "song",
            "channels": payload["channels"],
            "patterns": payload["patterns"],
            "playlist_lanes": payload["playlist_lanes"],
            "mixer_inserts": payload.get("mixer_inserts"),
            "automation_clips": payload.get("automation_clips"),
        }
    )
    save_daw_project(project.id, save_payload, current_user, db)
    db.refresh(project)
    return project


@router.post(
    "/starters/{preset_id}",
    response_model=ProjectRead,
    status_code=status.HTTP_201_CREATED,
)
def create_starter_project(
    preset_id: str,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> Project:
    return _create_from_preset(preset_id, current_user, db)


@router.post("/seed", response_model=list[ProjectRead])
def seed_starters_if_empty(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> list[Project]:
    existing = list(db.scalars(select(Project).where(Project.owner_id == current_user.id)).all())
    if existing:
        return existing
    created = [_create_from_preset(item["id"], current_user, db) for item in STARTER_TRACKS]
    return created


@router.post("/export/musicxml", response_model=MusicXmlExportResponse)
def export_musicxml(
    payload: MusicXmlExportRequest,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> MusicXmlExportResponse:
    from music21 import metadata, meter, note, stream, tempo

    def snap_quarters(value: float) -> float:
        return max(0.25, round(value * 4.0) / 4.0)

    score = stream.Score()
    score.metadata = metadata.Metadata(title=payload.title)
    part = stream.Part()
    part.append(tempo.MetronomeMark(number=payload.bpm))
    try:
        numerator, denominator = payload.time_signature.split("/", 1)
        part.append(meter.TimeSignature(f"{int(numerator)}/{int(denominator)}"))
    except ValueError:
        part.append(meter.TimeSignature("4/4"))

    if not payload.notes:
        rest = note.Rest()
        rest.quarterLength = 4
        part.append(rest)
    else:
        for item in payload.notes:
            n = note.Note(int(item.pitch))
            n.quarterLength = snap_quarters(item.duration)
            n.volume.velocity = int(max(1, min(127, round(item.velocity * 127))))
            part.insert(max(0.0, item.start), n)
        part.makeNotation(inPlace=True)

    score.append(part)
    try:
        xml_text = score.write("musicxml")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not export MusicXML for this arrangement.",
        ) from exc
    if hasattr(xml_text, "read_text"):
        musicxml = xml_text.read_text(encoding="utf-8")
        xml_text.unlink(missing_ok=True)
    else:
        musicxml = str(xml_text)
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in payload.title).strip(
        "-"
    )
    return MusicXmlExportResponse(
        filename=f"{safe or 'musicly-sketch'}.musicxml",
        musicxml=musicxml,
    )
