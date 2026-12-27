import json
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_WORKSPACE_JSON_BYTES = 1_000_000
MAX_INSTRUMENT_JSON_BYTES = 64_000
MAX_EFFECT_PARAMS_BYTES = 8_000
MAX_NOTES_PER_CLIP = 4096
MAX_AI_PROMPT_CHARS = 4000
MAX_LYRICS_CHARS = 10_000
_ALLOWED_URL_SCHEMES = {"http", "https", "blob", "local"}


def _json_size_cap(limit: int):
    def check(value: Any) -> Any:
        if value is not None and len(json.dumps(value, default=str)) > limit:
            raise ValueError(f"JSON payload exceeds {limit} bytes.")
        return value

    return check


def _check_storage_ref(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("storage_path must not contain control characters.")
    head = cleaned.split("/", 1)[0]
    if ":" in head:
        scheme = head.split(":", 1)[0].lower()
        if scheme not in _ALLOWED_URL_SCHEMES:
            raise ValueError(
                "storage_path must be a storage key or an http(s), blob, or local URL."
            )
    return cleaned


WorkspaceJson = Annotated[
    dict[str, object] | None, AfterValidator(_json_size_cap(MAX_WORKSPACE_JSON_BYTES))
]
InstrumentJson = Annotated[
    dict[str, object], AfterValidator(_json_size_cap(MAX_INSTRUMENT_JSON_BYTES))
]
EffectParams = Annotated[dict[str, Any], AfterValidator(_json_size_cap(MAX_EFFECT_PARAMS_BYTES))]
StorageRef = Annotated[
    str | None, Field(default=None, max_length=2048), AfterValidator(_check_storage_ref)
]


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
    lyrics: str | None = Field(default=None, max_length=MAX_LYRICS_CHARS)
    workspace_json: WorkspaceJson = None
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

    @field_validator("lyrics")
    @classmethod
    def normalize_lyrics(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()[:MAX_LYRICS_CHARS] or None


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    bpm: int
    key: str
    time_signature: str
    lyrics: str | None = None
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
    midi_json: list[MidiNote] | None = Field(default=None, max_length=MAX_NOTES_PER_CLIP)
    storage_path: StorageRef = None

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
    clips: list[ClipWrite] = Field(default_factory=list, max_length=512)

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
    lyrics: str | None = Field(default=None, max_length=MAX_LYRICS_CHARS)
    workspace_json: WorkspaceJson = None
    swing: float | None = Field(default=None, ge=0.0, le=1.0)
    playback_mode: Literal["pat", "song"] | None = None
    tracks: list[TrackWrite] = Field(default_factory=list, max_length=64)

    @field_validator("lyrics")
    @classmethod
    def normalize_timeline_lyrics(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()[:MAX_LYRICS_CHARS] or None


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


class TokenUsageRead(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int = 0


class AiProviderStatusItem(BaseModel):
    provider: Literal["openai", "openai_beat", "gemini", "lyria", "elevenlabs", "suno"]
    configured: bool
    model: str
    last_ok: bool | None = None
    last_latency_ms: int | None = None
    last_error: str | None = None
    last_checked_at: str | None = None


class AiStatusResponse(BaseModel):
    llm_provider: str
    music_provider: str = "auto"
    openai_configured: bool
    gemini_configured: bool
    lyria_configured: bool = False
    elevenlabs_configured: bool = False
    suno_configured: bool = False
    providers: list[AiProviderStatusItem]
    # Last real Generate Beat / beat-model probe (survives cheap Luna key tests).
    last_beat_ok: bool | None = None
    last_beat_error: str | None = None
    last_beat_model: str | None = None
    last_beat_model_requested: str | None = None
    last_beat_latency_ms: int | None = None
    last_beat_checked_at: str | None = None


class AiProviderTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["openai", "openai_beat", "gemini", "lyria", "elevenlabs", "suno", "all"] = (
        "all"
    )


class AiProviderTestItem(BaseModel):
    provider: Literal["openai", "openai_beat", "gemini", "lyria", "elevenlabs", "suno"]
    configured: bool
    ok: bool
    model: str
    latency_ms: int
    error: str | None = None
    http_status: int | None = None
    error_type: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    hint: str | None = None
    # OpenAI-focused diagnostics (safe; never includes the secret).
    failure_kind: str | None = None
    key_prefix: str | None = None
    key_length: int | None = None
    key_chars_removed: int | None = None
    key_well_formed: bool | None = None
    model_requested: str | None = None
    model_used: str | None = None
    model_fallback_used: bool = False
    models_list_ok: bool | None = None
    timeout_stage: str | None = None
    timeout_budget_s: float | None = None


class AiProviderTestResponse(BaseModel):
    results: list[AiProviderTestItem]


class MelodyGenerateResponse(BaseModel):
    notes: list[MidiNote]
    midi_base64: str
    provider: str
    model: str | None = None
    used_fallback: bool = False
    fallback_reason: str | None = None
    attempts: int
    warnings: list[str]
    usage: TokenUsageRead | None = None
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
    source: Literal["upload", "generated", "stem", "render", "vocal"]
    metadata_json: dict[str, object] | None = None
    created_at: datetime
    download_url: str | None = None


class TranscribeAudioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID
    project_id: uuid.UUID | None = None
    language: str | None = Field(default=None, min_length=2, max_length=16)


class TranscribeAudioResponse(BaseModel):
    text: str
    language: str | None = None
    provider: str
    model: str
    duration_s: float | None = None
    latency_ms: int
    cost_estimate: float
    available: bool = True
    quota: QuotaRead | None = None
    warnings: list[str] = Field(default_factory=list)


class StemJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID
    project_id: uuid.UUID | None = None
    model: str = Field(default="htdemucs", min_length=1, max_length=64)


class AudioToMidiJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID
    project_id: uuid.UUID | None = None
    bpm: int = Field(default=120, ge=20, le=300)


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
    type: Literal["stem_separation", "text_to_audio", "audio_to_midi"]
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


ChannelKind = Literal["synth", "fm_synth", "drum_kit", "sampler"]


class PatternStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool = False
    velocity: float = Field(default=0.85, ge=0.0, le=1.0)
    pitch_offset: int = Field(default=0, ge=-24, le=24)


class PatternChannelData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[PatternStep] = Field(default_factory=list, max_length=64)
    notes: list[MidiNote] = Field(default_factory=list, max_length=MAX_NOTES_PER_CLIP)


class ChannelWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    kind: ChannelKind = "sampler"
    color: str = Field(default="#38bdf8", min_length=4, max_length=16)
    instrument_json: InstrumentJson = Field(default_factory=dict)
    asset_id: uuid.UUID | None = None
    volume: float = Field(default=0.85, ge=0.0, le=2.0)
    pan: float = Field(default=0.0, ge=-1.0, le=1.0)
    muted: bool = False
    solo: bool = False
    mixer_insert_index: int = Field(default=0, ge=0, le=32)
    order: int = Field(default=0, ge=0)

    @field_validator("name")
    @classmethod
    def strip_channel_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Channel name must not be blank.")
        return cleaned


class ChannelRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    kind: ChannelKind
    color: str
    instrument_json: dict[str, object]
    asset_id: uuid.UUID | None
    volume: float
    pan: float
    muted: bool
    solo: bool
    mixer_insert_index: int
    order: int
    created_at: datetime
    updated_at: datetime


class PatternWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    color: str = Field(default="#2dd4bf", min_length=4, max_length=16)
    length_beats: float = Field(default=4.0, gt=0.0, le=64.0)
    step_count: Literal[16, 32, 64] = 16
    swing: float = Field(default=0.0, ge=0.0, le=1.0)
    channel_data: dict[str, PatternChannelData] = Field(default_factory=dict, max_length=128)
    order: int = Field(default=0, ge=0)

    @field_validator("name")
    @classmethod
    def strip_pattern_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Pattern name must not be blank.")
        return cleaned


class PatternRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    color: str
    length_beats: float
    step_count: Literal[16, 32, 64]
    swing: float
    channel_data: dict[str, PatternChannelData]
    order: int
    created_at: datetime
    updated_at: datetime


class DawSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120)
    bpm: int | None = Field(default=None, ge=20, le=300)
    key: str | None = Field(default=None, min_length=1, max_length=32)
    time_signature: str | None = Field(default=None, pattern=r"^\d{1,2}/\d{1,2}$")
    workspace_json: WorkspaceJson = None
    swing: float | None = Field(default=None, ge=0.0, le=1.0)
    playback_mode: Literal["pat", "song"] | None = None
    channels: list[ChannelWrite] = Field(default_factory=list, max_length=128)
    patterns: list[PatternWrite] = Field(default_factory=list, max_length=256)
    playlist_lanes: list["PlaylistLaneWrite"] | None = Field(default=None, max_length=128)
    mixer_inserts: list["MixerInsertWrite"] | None = Field(default=None, max_length=17)
    automation_clips: list["AutomationClipWrite"] | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_mixer_dag(self) -> "DawSaveRequest":
        if self.mixer_inserts:
            err = detect_mixer_send_cycle(self.mixer_inserts)
            if err:
                raise ValueError(err)
        return self


PlaylistItemKind = Literal["pattern", "audio", "automation"]


class PlaylistItemWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    kind: PlaylistItemKind
    name: str = Field(min_length=1, max_length=120)
    color: str = Field(default="#2dd4bf", min_length=4, max_length=16)
    start_beat: float = Field(default=0.0, ge=0.0)
    length_beats: float = Field(default=4.0, gt=0.0, le=1024.0)
    offset_beats: float = Field(default=0.0, ge=0.0)
    pattern_id: uuid.UUID | None = None
    asset_id: uuid.UUID | None = None
    automation_clip_id: uuid.UUID | None = None
    storage_path: StorageRef = None

    @field_validator("name")
    @classmethod
    def strip_item_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Playlist item name must not be blank.")
        return cleaned

    @model_validator(mode="after")
    def validate_kind_ref(self) -> "PlaylistItemWrite":
        if self.kind == "pattern" and self.pattern_id is None:
            raise ValueError("Pattern playlist items require pattern_id.")
        return self


class PlaylistItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lane_id: uuid.UUID
    kind: PlaylistItemKind
    name: str
    color: str
    start_beat: float
    length_beats: float
    offset_beats: float
    pattern_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    automation_clip_id: uuid.UUID | None
    storage_path: str | None
    created_at: datetime
    updated_at: datetime


class PlaylistLaneWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    color: str = Field(default="#2dd4bf", min_length=4, max_length=16)
    muted: bool = False
    solo: bool = False
    height_px: int = Field(default=64, ge=32, le=240)
    order: int = Field(default=0, ge=0)
    items: list[PlaylistItemWrite] = Field(default_factory=list, max_length=2048)

    @field_validator("name")
    @classmethod
    def strip_lane_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Playlist lane name must not be blank.")
        return cleaned


class PlaylistLaneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    color: str
    muted: bool
    solo: bool
    height_px: int
    order: int
    items: list[PlaylistItemRead]
    created_at: datetime
    updated_at: datetime


MixerEffectType = Literal[
    "eq3",
    "filter",
    "autofilter",
    "compressor",
    "limiter",
    "reverb",
    "delay",
    "chorus",
    "phaser",
    "tremolo",
    "distortion",
    "bitcrusher",
    "darktone",
]


class MixerEffectSlot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    type: MixerEffectType
    enabled: bool = True
    wet: float = Field(default=1.0, ge=0.0, le=1.0)
    params: EffectParams = Field(default_factory=dict)


class MixerSendRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_insert_index: int = Field(ge=0, le=16)
    amount: float = Field(default=0.35, ge=0.0, le=1.0)
    pre_fader: bool = False


class MixerInsertWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    insert_index: int = Field(ge=0, le=16)
    name: str = Field(min_length=1, max_length=80)
    color: str = Field(default="#2dd4bf", min_length=4, max_length=24)
    volume: float = Field(default=0.85, ge=0.0, le=2.0)
    pan: float = Field(default=0.0, ge=-1.0, le=1.0)
    stereo_width: float = Field(default=1.0, ge=0.0, le=2.0)
    muted: bool = False
    solo: bool = False
    effects_json: list[MixerEffectSlot] = Field(default_factory=list, max_length=6)
    sends_json: list[MixerSendRoute] = Field(default_factory=list, max_length=16)

    @field_validator("name")
    @classmethod
    def strip_insert_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Mixer insert name must not be blank.")
        return cleaned


class MixerInsertRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    insert_index: int
    name: str
    color: str
    volume: float
    pan: float
    stereo_width: float
    muted: bool
    solo: bool
    effects_json: list[dict[str, Any]]
    sends_json: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


def detect_mixer_send_cycle(inserts: list[MixerInsertWrite]) -> str | None:
    """Ensure mixer sends form an acyclic DAG with no self-sends or Master outgoing sends."""
    seen_indices: set[int] = set()
    adjacency: dict[int, list[int]] = {}
    for ins in inserts:
        if ins.insert_index in seen_indices:
            return f"Duplicate mixer insert_index {ins.insert_index}."
        seen_indices.add(ins.insert_index)
        targets: list[int] = []
        seen_targets: set[int] = set()
        for send in ins.sends_json:
            if ins.insert_index == 0:
                return "Master insert (0) cannot have outgoing sends."
            if send.target_insert_index == ins.insert_index:
                return f"Mixer insert {ins.insert_index} cannot send to itself."
            if send.target_insert_index in seen_targets:
                continue
            seen_targets.add(send.target_insert_index)
            targets.append(send.target_insert_index)
        adjacency[ins.insert_index] = targets

    color: dict[int, int] = {}

    def has_cycle(node: int) -> bool:
        color[node] = 1
        for nxt in adjacency.get(node, []):
            state = color.get(nxt, 0)
            if state == 1:
                return True
            if state == 0 and has_cycle(nxt):
                return True
        color[node] = 2
        return False

    for node in adjacency:
        if color.get(node, 0) == 0 and has_cycle(node):
            return "Mixer send routing contains a feedback cycle."
    return None


AutomationTargetType = Literal["mixer_insert", "fx_slot", "channel", "master"]
AutomationCurveType = Literal["linear", "smooth", "hold"]


class AutomationPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beat: float = Field(ge=0.0, le=1024.0)
    value: float
    curve: AutomationCurveType = "linear"
    tension: float = Field(default=0.0, ge=-1.0, le=1.0)


class AutomationClipWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    target_type: AutomationTargetType
    target_id: str = Field(min_length=1, max_length=64)
    param_path: str = Field(min_length=1, max_length=64)
    min_val: float = 0.0
    max_val: float = 1.0
    color: str = Field(default="#fb7185", min_length=4, max_length=24)
    points_json: list[AutomationPoint] = Field(default_factory=list, max_length=256)

    @field_validator("name", "target_id", "param_path")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Automation clip field must not be blank.")
        return cleaned

    @model_validator(mode="after")
    def validate_bounds_and_points(self) -> "AutomationClipWrite":
        if self.max_val <= self.min_val:
            raise ValueError("Automation clip max_val must be greater than min_val.")
        for pt in self.points_json:
            if pt.value < self.min_val or pt.value > self.max_val:
                raise ValueError(
                    f"Automation point value {pt.value} out of bounds "
                    f"[{self.min_val}, {self.max_val}]."
                )
        self.points_json = sorted(self.points_json, key=lambda p: p.beat)
        return self


class AutomationClipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    target_type: AutomationTargetType
    target_id: str
    param_path: str
    min_val: float
    max_val: float
    color: str
    points_json: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class DawProjectRead(BaseModel):
    project: ProjectRead
    channels: list[ChannelRead]
    patterns: list[PatternRead]
    playlist_lanes: list[PlaylistLaneRead] = Field(default_factory=list)
    mixer_inserts: list[MixerInsertRead] = Field(default_factory=list)
    automation_clips: list[AutomationClipRead] = Field(default_factory=list)


# ── DAW Phase 5: AI Studio (Beat Maker & Context-Aware Project Fill) ─────────

AiRole = Literal["drums", "bass", "chords", "lead", "arp", "pad"]
AiFillMode = Literal["vertical", "horizontal"]


class BarChordSummaryRead(BaseModel):
    bar: int
    symbol: str
    roman: str
    root_midi: int


class AnalyzedContextRead(BaseModel):
    key: str
    detected_key: str
    scale_pitch_classes: list[int]
    bpm: int
    time_signature: str
    beats_per_bar: float
    bar_start: int
    bar_end: int
    bar_chords: list[BarChordSummaryRead]
    rhythmic_density: str
    avg_onsets_per_bar: float
    existing_roles: list[str]
    total_notes_analyzed: int
    summary_text: str


class AiGeneratedPartRead(BaseModel):
    role: AiRole
    name: str
    kind: ChannelKind
    color: str
    instrument_json: dict[str, object]
    mixer_insert_index: int
    volume: float = 0.85
    pan: float = 0.0
    effects: list[dict[str, object]] = Field(default_factory=list)
    sends: list[dict[str, object]] = Field(default_factory=list)
    steps: list[PatternStep]
    notes: list[MidiNote]


class AiSectionPartDataRead(BaseModel):
    part_index: int
    part_name: str
    role: AiRole
    steps: list[PatternStep] = Field(default_factory=list)
    notes: list[MidiNote] = Field(default_factory=list)


class AiArrangementSectionRead(BaseModel):
    name: str
    section_kind: str
    bar_start: int
    bars: int
    pattern_bars: int
    step_count: int
    length_beats: float
    swing: float
    variation: str
    active_roles: list[str] = Field(default_factory=list)
    parts_data: list[AiSectionPartDataRead] = Field(default_factory=list)


class AiGeneratedAudioRead(BaseModel):
    audio_base64: str
    mime_type: str
    sample_rate_hz: int
    channels: int = 2
    duration_s: float
    provider: str
    model: str
    structure_notes: str | None = None
    external_song_id: str | None = None


class BeatGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None = None
    prompt: str = Field(min_length=2, max_length=MAX_AI_PROMPT_CHARS)
    genre: str = Field(default="hiphop", min_length=2, max_length=40)
    key: str = Field(default="A minor", min_length=1, max_length=32)
    bpm: int = Field(default=120, ge=20, le=300)
    bars: int = Field(default=4, ge=1, le=8)
    song_bars: int = Field(default=48, ge=1, le=64)
    auto_style_tempo_key: bool = True
    time_signature: str = Field(default="4/4", min_length=3, max_length=16)
    include_bass: bool = True
    include_melody: bool = True
    scale_lock: bool = True
    generate_audio: bool = True
    # Optional custom lyrics for vocal-aware music providers (Lyria / ElevenLabs / future Suno).
    lyrics: str | None = Field(default=None, max_length=MAX_LYRICS_CHARS)
    instrumental: bool = True

    @field_validator("prompt", "key", mode="before")
    @classmethod
    def strip_beat_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                raise ValueError("Must not be blank.")
            return cleaned
        return value

    @field_validator("lyrics")
    @classmethod
    def normalize_beat_lyrics(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned[:MAX_LYRICS_CHARS] or None

    @model_validator(mode="after")
    def lyrics_imply_vocals(self) -> "BeatGenerateRequest":
        if self.lyrics and self.instrumental:
            # Custom lyrics always request a vocal-capable generation path.
            self.instrumental = False
        return self


class BeatGenerateResponse(BaseModel):
    pattern_name: str
    step_count: int
    length_beats: float
    swing: float
    parts: list[AiGeneratedPartRead]
    arrangement_sections: list[AiArrangementSectionRead] = Field(default_factory=list)
    total_bars: int = 4
    suggested_bpm: int | None = None
    suggested_key: str | None = None
    style_profile: str | None = None
    generated_audio: AiGeneratedAudioRead | None = None
    provider: str
    model: str | None = None
    used_fallback: bool = False
    fallback_reason: str | None = None
    attempts: int
    latency_ms: int
    cost_estimate: float
    usage: TokenUsageRead | None = None
    warnings: list[str] = Field(default_factory=list)
    context: AnalyzedContextRead
    quota: QuotaRead


class FillGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None = None
    prompt: str = Field(min_length=2, max_length=MAX_AI_PROMPT_CHARS)
    genre: str = Field(default="modern", min_length=2, max_length=40)
    key: str = Field(default="C major", min_length=1, max_length=32)
    bpm: int = Field(default=120, ge=20, le=300)
    time_signature: str = Field(default="4/4", min_length=3, max_length=16)
    fill_mode: AiFillMode = "vertical"
    bar_start: int = Field(default=0, ge=0, le=128)
    bar_end: int = Field(default=2, ge=1, le=132)
    target_roles: list[AiRole] = Field(default_factory=lambda: ["drums", "bass"], min_length=1)
    scale_lock: bool = True
    # Optional serialized project DAW snapshot for instant in-memory context analysis
    channels: list[dict[str, object]] = Field(default_factory=list, max_length=128)
    patterns: list[dict[str, object]] = Field(default_factory=list, max_length=256)
    playlist_lanes: list[dict[str, object]] = Field(default_factory=list, max_length=128)

    @field_validator("prompt", "key", mode="before")
    @classmethod
    def strip_fill_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                raise ValueError("Must not be blank.")
            return cleaned
        return value

    @model_validator(mode="after")
    def validate_bar_range(self) -> "FillGenerateRequest":
        if self.bar_end <= self.bar_start:
            raise ValueError("bar_end must be greater than bar_start.")
        if self.bar_end - self.bar_start > 4:
            raise ValueError("Context fill supports up to 4 bars per generation.")
        return self


class FillGenerateResponse(BaseModel):
    pattern_name: str
    step_count: int
    length_beats: float
    swing: float
    bar_start: int
    bar_end: int
    fill_mode: AiFillMode
    parts: list[AiGeneratedPartRead]
    provider: str
    model: str | None = None
    used_fallback: bool = False
    fallback_reason: str | None = None
    attempts: int
    latency_ms: int
    cost_estimate: float
    usage: TokenUsageRead | None = None
    warnings: list[str] = Field(default_factory=list)
    context: AnalyzedContextRead
    quota: QuotaRead


DawSaveRequest.model_rebuild()
