import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    display_name: str | None
    created_at: datetime
    updated_at: datetime


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    bpm: int = Field(default=120, ge=20, le=300)
    key: str = Field(default="C major", min_length=1, max_length=32)
    time_signature: str = Field(default="4/4", pattern=r"^\d{1,2}/\d{1,2}$")

    @field_validator("title", "key")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Must not be blank.")
        return cleaned


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120)
    bpm: int | None = Field(default=None, ge=20, le=300)
    key: str | None = Field(default=None, min_length=1, max_length=32)
    time_signature: str | None = Field(default=None, pattern=r"^\d{1,2}/\d{1,2}$")
    workspace_json: dict[str, object] | None = None
    swing: float | None = Field(default=None, ge=0.0, le=1.0)
    playback_mode: Literal["pat", "song"] | None = None

    @field_validator("title", "key")
    @classmethod
    def strip_optional_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Must not be blank.")
        return cleaned


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    bpm: int
    key: str
    time_signature: str
    workspace_json: dict[str, object] | None = None
    swing: float = 0.0
    playback_mode: Literal["pat", "song"] = "song"
    created_at: datetime
    updated_at: datetime


class MidiNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pitch: int = Field(ge=0, le=127)
    start: float = Field(ge=0.0)
    duration: float = Field(gt=0.0, le=64.0)
    velocity: float = Field(default=0.8, gt=0.0, le=1.0)


class ClipWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(default="Clip", min_length=1, max_length=120)
    start_beat: float = Field(default=0.0, ge=0.0)
    length_beats: float = Field(default=4.0, gt=0.0, le=1024.0)
    midi_json: list[MidiNote] | None = None
    storage_path: str | None = None

    @field_validator("name")
    @classmethod
    def strip_clip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Clip name must not be blank.")
        return cleaned


class ClipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    track_id: uuid.UUID
    name: str
    start_beat: float
    length_beats: float
    midi_json: list[MidiNote] | None
    storage_path: str | None
    created_at: datetime
    updated_at: datetime


class TrackWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    kind: Literal["midi", "audio"]
    name: str = Field(min_length=1, max_length=120)
    gain: float = Field(default=1.0, ge=0.0, le=2.0)
    muted: bool = False
    solo: bool = False
    order: int = Field(default=0, ge=0)
    clips: list[ClipWrite] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def strip_track_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Track name must not be blank.")
        return cleaned


class TrackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    kind: Literal["midi", "audio"]
    name: str
    gain: float
    muted: bool
    solo: bool
    order: int
    clips: list[ClipRead]
    created_at: datetime
    updated_at: datetime


class TimelineSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120)
    bpm: int | None = Field(default=None, ge=20, le=300)
    key: str | None = Field(default=None, min_length=1, max_length=32)
    time_signature: str | None = Field(default=None, pattern=r"^\d{1,2}/\d{1,2}$")
    workspace_json: dict[str, object] | None = None
    swing: float | None = Field(default=None, ge=0.0, le=1.0)
    playback_mode: Literal["pat", "song"] | None = None
    tracks: list[TrackWrite] = Field(default_factory=list)


class TimelineRead(BaseModel):
    project: ProjectRead
    tracks: list[TrackRead]


class QuotaRead(BaseModel):
    date: date
    used: int
    limit: int
    remaining: int


class MelodyGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=2, max_length=300)
    key: str = Field(default="C major", min_length=1, max_length=32)
    bpm: int = Field(default=120, ge=20, le=300)
    bars: int = Field(default=4, ge=1, le=16)
    time_signature: str = Field(default="4/4", pattern=r"^\d{1,2}/\d{1,2}$")

    @field_validator("prompt", "key")
    @classmethod
    def strip_ai_strings(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Must not be blank.")
        return cleaned


class MelodyGenerateResponse(BaseModel):
    notes: list[MidiNote]
    midi_base64: str
    provider: str
    attempts: int
    warnings: list[str]
    quota: QuotaRead


class ChordItemRead(BaseModel):
    roman: str
    symbol: str
    pitch_classes: list[str]
    midi_notes: list[int]
    start_beat: float
    duration_beats: float


class ChordSuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(default="C major", min_length=1, max_length=32)
    mood: str = Field(default="uplifting", min_length=1, max_length=32)
    bars: int = Field(default=4, ge=2, le=16)
    vary_with_llm: bool = False


class ChordSuggestResponse(BaseModel):
    key: str
    mood: str
    chords: list[ChordItemRead]
    explanation: str
    variation_chords: list[ChordItemRead] | None = None
    variation_explanation: str | None = None
    provider: str
    llm_used: bool
    quota: QuotaRead | None = None


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None
    storage_path: str
    type: str
    size_bytes: int
    duration_s: float
    source: Literal["upload", "generated", "stem"]
    created_at: datetime
    download_url: str | None = None


class StemJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID
    project_id: uuid.UUID | None = None
    model: str = Field(default="htdemucs", min_length=1, max_length=64)


class TextToAudioJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=2, max_length=300)
    project_id: uuid.UUID | None = None
    duration_s: int = Field(default=10, ge=2, le=30)


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None
    type: Literal["stem_separation", "text_to_audio"]
    status: Literal["queued", "running", "succeeded", "failed"]
    input: dict[str, object]
    output: dict[str, object] | None
    error: str | None
    provider: str | None
    cost_estimate: float | None
    latency_ms: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
