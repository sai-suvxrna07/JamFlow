from dataclasses import dataclass, field
from typing import Protocol

from musico_api.schemas import MidiNote


@dataclass(frozen=True)
class MelodyRequest:
    prompt: str
    key: str = "C major"
    bpm: int = 120
    bars: int = 4
    time_signature: str = "4/4"


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int = 0

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
        )


@dataclass(frozen=True)
class MelodyResult:
    notes: list[MidiNote]
    midi_bytes: bytes
    provider: str
    attempts: int
    warnings: list[str] = field(default_factory=list)
    token_usage: TokenUsage | None = None


@dataclass(frozen=True)
class ChordRequest:
    key: str = "C major"
    mood: str = "uplifting"
    bars: int = 4
    vary_with_llm: bool = False


@dataclass(frozen=True)
class ChordItemData:
    roman: str
    symbol: str
    pitch_classes: list[str]
    midi_notes: list[int]
    start_beat: float
    duration_beats: float


@dataclass(frozen=True)
class ChordResult:
    key: str
    mood: str
    chords: list[ChordItemData]
    explanation: str
    variation_chords: list[ChordItemData] | None = None
    variation_explanation: str | None = None
    provider: str = "music21"
    llm_used: bool = False


@dataclass(frozen=True)
class StemRequest:
    audio_path: str
    model: str = "htdemucs"


@dataclass(frozen=True)
class StemResult:
    stems: dict[str, str]
    provider: str
    cost_estimate: float = 0.0


class MelodyProvider(Protocol):
    name: str

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str: ...


class ChordProvider(Protocol):
    name: str

    def suggest_chords(self, req: ChordRequest) -> ChordResult: ...


class StemProvider(Protocol):
    name: str

    def separate_stems(self, req: StemRequest) -> StemResult: ...
