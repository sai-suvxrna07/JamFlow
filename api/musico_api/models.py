import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from musico_api.db import Base


class Profile(Base):
    __tablename__ = "profiles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("bpm >= 20 AND bpm <= 300", name="ck_projects_bpm_range"),
        CheckConstraint("swing >= 0.0 AND swing <= 1.0", name="ck_projects_swing_range"),
        CheckConstraint("playback_mode IN ('pat', 'song')", name="ck_projects_playback_mode"),
        CheckConstraint(
            "lyrics IS NULL OR char_length(lyrics) <= 10000",
            name="ck_projects_lyrics_length",
        ),
        Index("ix_projects_owner_updated", "owner_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    bpm: Mapped[int] = mapped_column(Integer, nullable=False, default=120, server_default="120")
    key: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="C major",
        server_default="'C major'",
    )
    time_signature: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="4/4",
        server_default="'4/4'",
    )
    lyrics: Mapped[str | None] = mapped_column(Text, nullable=True)
    workspace_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    swing: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0.0")
    playback_mode: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default="song",
        server_default=text("'song'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    tracks: Mapped[list["Track"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="Track.order",
    )
    channels: Mapped[list["Channel"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="Channel.order",
    )
    patterns: Mapped[list["Pattern"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="Pattern.order",
    )
    playlist_lanes: Mapped[list["PlaylistLane"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="PlaylistLane.order",
    )
    mixer_inserts: Mapped[list["MixerInsert"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="MixerInsert.insert_index",
    )
    automation_clips: Mapped[list["AutomationClip"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="AutomationClip.created_at",
    )


class Track(Base):
    __tablename__ = "tracks"
    __table_args__ = (
        CheckConstraint("kind IN ('midi', 'audio')", name="ck_tracks_kind"),
        CheckConstraint("gain >= 0.0 AND gain <= 2.0", name="ck_tracks_gain_range"),
        Index("ix_tracks_project_order", "project_id", "order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    gain: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=1.0,
        server_default="1.0",
    )
    muted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    solo: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    order: Mapped[int] = mapped_column(
        "order",
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    project: Mapped[Project] = relationship(back_populates="tracks")
    clips: Mapped[list["Clip"]] = relationship(
        back_populates="track",
        cascade="all, delete-orphan",
        order_by="Clip.start_beat",
    )


class Clip(Base):
    __tablename__ = "clips"
    __table_args__ = (
        CheckConstraint("start_beat >= 0.0", name="ck_clips_start_non_negative"),
        CheckConstraint("length_beats > 0.0", name="ck_clips_length_positive"),
        Index("ix_clips_track_start", "track_id", "start_beat"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    track_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tracks.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        default="Clip",
        server_default="'Clip'",
    )
    start_beat: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        server_default="0.0",
    )
    length_beats: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=4.0,
        server_default="4.0",
    )
    midi_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    track: Mapped[Track] = relationship(back_populates="clips")


class UsageQuota(Base):
    __tablename__ = "usage_quota"
    __table_args__ = (CheckConstraint("generations_used >= 0", name="ck_usage_quota_non_negative"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    generations_used: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint(
            "source IN ('upload', 'generated', 'stem', 'render', 'vocal')",
            name="ck_assets_source",
        ),
        CheckConstraint(
            "size_bytes > 0 AND size_bytes <= 20971520",
            name="ck_assets_size_limit",
        ),
        CheckConstraint(
            "duration_s >= 0.0 AND duration_s <= 300.0",
            name="ck_assets_duration_limit",
        ),
        Index("ix_assets_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_s: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "type IN ('stem_separation', 'text_to_audio', 'audio_to_midi')",
            name="ck_jobs_type",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="ck_jobs_status",
        ),
        Index("ix_jobs_status_created", "status", "created_at"),
        Index("ix_jobs_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="queued",
        server_default="'queued'",
    )
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cost_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Channel(Base):
    __tablename__ = "channels"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('synth', 'fm_synth', 'drum_kit', 'sampler')",
            name="ck_channels_kind",
        ),
        CheckConstraint("volume >= 0.0 AND volume <= 2.0", name="ck_channels_volume_range"),
        CheckConstraint("pan >= -1.0 AND pan <= 1.0", name="ck_channels_pan_range"),
        CheckConstraint(
            "mixer_insert_index >= 0 AND mixer_insert_index <= 32",
            name="ck_channels_mixer_insert_range",
        ),
        Index("ix_channels_project_order", "project_id", "order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    color: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="#38bdf8",
        server_default=text("'#38bdf8'"),
    )
    instrument_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    volume: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.85,
        server_default=text("0.85"),
    )
    pan: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        server_default=text("0.0"),
    )
    muted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    solo: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    mixer_insert_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    order: Mapped[int] = mapped_column(
        "order",
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    project: Mapped[Project] = relationship(back_populates="channels")


class Pattern(Base):
    __tablename__ = "patterns"
    __table_args__ = (
        CheckConstraint("length_beats > 0.0", name="ck_patterns_length_positive"),
        CheckConstraint("step_count IN (16, 32, 64)", name="ck_patterns_step_count"),
        CheckConstraint("swing >= 0.0 AND swing <= 1.0", name="ck_patterns_swing_range"),
        Index("ix_patterns_project_order", "project_id", "order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    color: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="#2dd4bf",
        server_default=text("'#2dd4bf'"),
    )
    length_beats: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=4.0,
        server_default=text("4.0"),
    )
    step_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=16,
        server_default=text("16"),
    )
    swing: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        server_default=text("0.0"),
    )
    channel_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    order: Mapped[int] = mapped_column(
        "order",
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    project: Mapped[Project] = relationship(back_populates="patterns")


class PlaylistLane(Base):
    __tablename__ = "playlist_lanes"
    __table_args__ = (
        CheckConstraint(
            "height_px >= 32 AND height_px <= 240",
            name="ck_playlist_lanes_height_range",
        ),
        Index("ix_playlist_lanes_project_order", "project_id", "order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    color: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="#2dd4bf",
        server_default=text("'#2dd4bf'"),
    )
    muted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    solo: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    height_px: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=64,
        server_default=text("64"),
    )
    order: Mapped[int] = mapped_column(
        "order",
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    project: Mapped[Project] = relationship(back_populates="playlist_lanes")
    items: Mapped[list["PlaylistItem"]] = relationship(
        back_populates="lane",
        cascade="all, delete-orphan",
        order_by="PlaylistItem.start_beat",
    )


class PlaylistItem(Base):
    __tablename__ = "playlist_items"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('pattern', 'audio', 'automation')",
            name="ck_playlist_items_kind",
        ),
        CheckConstraint("start_beat >= 0.0", name="ck_playlist_items_start_non_negative"),
        CheckConstraint("length_beats > 0.0", name="ck_playlist_items_length_positive"),
        CheckConstraint("offset_beats >= 0.0", name="ck_playlist_items_offset_non_negative"),
        CheckConstraint(
            "(kind = 'pattern' AND pattern_id IS NOT NULL) "
            "OR kind = 'audio' OR kind = 'automation'",
            name="ck_playlist_items_kind_ref",
        ),
        Index("ix_playlist_items_lane_start", "lane_id", "start_beat"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    lane_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("playlist_lanes.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    color: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="#2dd4bf",
        server_default=text("'#2dd4bf'"),
    )
    start_beat: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        server_default=text("0.0"),
    )
    length_beats: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=4.0,
        server_default=text("4.0"),
    )
    offset_beats: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        server_default=text("0.0"),
    )
    pattern_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patterns.id", ondelete="CASCADE"),
        nullable=True,
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    automation_clip_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("automation_clips.id", ondelete="CASCADE"),
        nullable=True,
    )
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    lane: Mapped[PlaylistLane] = relationship(back_populates="items")


class MixerInsert(Base):
    __tablename__ = "mixer_inserts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    insert_index: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    color: Mapped[str] = mapped_column(String(24), nullable=False, default="#2dd4bf")
    volume: Mapped[float] = mapped_column(Float, nullable=False, default=0.85)
    pan: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stereo_width: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    muted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    solo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    effects_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    sends_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    project: Mapped[Project] = relationship(back_populates="mixer_inserts")


class AutomationClip(Base):
    __tablename__ = "automation_clips"
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('mixer_insert', 'fx_slot', 'channel', 'master')",
            name="ck_automation_clips_target_type",
        ),
        CheckConstraint(
            "max_val > min_val",
            name="ck_automation_clips_value_bounds",
        ),
        Index("ix_automation_clips_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    param_path: Mapped[str] = mapped_column(String(64), nullable=False)
    min_val: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0.0")
    max_val: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1.0")
    color: Mapped[str] = mapped_column(
        String(24), nullable=False, default="#fb7185", server_default="'#fb7185'"
    )
    points_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    project: Mapped[Project] = relationship(back_populates="automation_clips")


class AiGeneration(Base):
    __tablename__ = "ai_generations"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('melody', 'chords', 'beat', 'fill', 'transcribe')",
            name="ck_ai_generations_kind",
        ),
        CheckConstraint("attempts >= 1", name="ck_ai_generations_attempts"),
        CheckConstraint("latency_ms >= 0", name="ck_ai_generations_latency"),
        CheckConstraint("cost_estimate >= 0.0", name="ck_ai_generations_cost"),
        Index("ix_ai_generations_owner_created", "owner_id", "created_at"),
        Index("ix_ai_generations_kind_created", "kind", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="''")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    valid: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    cost_estimate: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0.0"
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
