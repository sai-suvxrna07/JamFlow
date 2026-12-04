from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Presets that are explicitly chiptune/arcade — NEVER chosen unless the user asks for them.
CHIPTUNE_PRESET_IDS: frozenset[str] = frozenset({"chiptune-square"})

_CHIPTUNE_KEYWORDS = (
    "chiptune",
    "8-bit",
    "8bit",
    "8 bit",
    "retro game",
    "arcade",
    "nes",
    "gameboy",
    "game boy",
    "geometry dash",
    "square lead",
    "square wave",
    "pixel",
)

_HEAVY_808_KEYWORDS = (
    "hard",
    "heavy",
    "knocking",
    "knock",
    "bass-heavy",
    "bass heavy",
    "slapping",
    "slap",
    "distorted",
    "distortion",
    "dirty 808",
    "aggressive",
    "booming",
    "rattling",
    "trunk",
    "sub heavy",
    "heavy 808",
    "hard 808",
    "loud 808",
    "crazy 808",
    "punchy 808",
)

_GLIDE_808_KEYWORDS = (
    "glide",
    "slide",
    "sliding",
    "drill",
    "portamento",
    "bend",
)

# Genres where a synth lead is stylistically idiomatic when no acoustic instrument is named.
SYNTH_LEAD_FRIENDLY_STYLES: frozenset[str] = frozenset({"edm", "house"})


@dataclass(frozen=True)
class StyleTemplate:
    id: str
    label: str
    genre_family: str  # trap | lofi | house | boom_bap | pop | rnb | edm
    suggested_bpm: int
    bpm_range: tuple[int, int]
    suggested_key: str
    swing: float
    sparse_hats: bool
    heavy_808_default: bool
    preferred_808_preset: str
    default_chords_preset: str
    default_lead_preset: str
    default_pad_preset: str
    default_fx_preset: str | None
    keys_lowpass_hz: int | None
    lead_reverb_send: float
    lead_delay_send: float
    pad_reverb_send: float
    keys_reverb_send: float
    groove_hint: str
    chord_progression_minor: list[tuple[int, str]]  # (scale_degree_0_based, quality_hint)
    chord_progression_major: list[tuple[int, str]]


STYLE_TEMPLATES: dict[str, StyleTemplate] = {
    "ovo_late_night": StyleTemplate(
        id="ovo_late_night",
        label="OVO / Late-Night Nocturnal",
        genre_family="rnb",
        suggested_bpm=78,
        bpm_range=(70, 85),
        suggested_key="F minor",
        swing=0.14,
        sparse_hats=True,
        heavy_808_default=True,
        preferred_808_preset="glide-808",
        default_chords_preset="electric-rhodes",
        default_lead_preset="lofi-felt-piano",
        default_pad_preset="dark-atmospheric-pad",
        default_fx_preset="fx-vinyl-crackle",
        keys_lowpass_hz=1150,
        lead_reverb_send=0.42,
        lead_delay_send=0.24,
        pad_reverb_send=0.52,
        keys_reverb_send=0.30,
        groove_hint=(
            "70-85BPM nocturnal half-time pocket; deep warm kick with space; "
            "soft rim/snare on 4&12 + subtle ghosts; SPARSE hi-hats with generous silence "
            "and occasional bar-end 16th/32nd roll; sliding sub 808; filtered lowpass Rhodes/felt "
            "piano 9th/7th chords; wide dark reverb pad; expressive solo phrasing with rests."
        ),
        chord_progression_minor=[(0, "m9"), (5, "maj7"), (3, "m9"), (4, "m7")],
        chord_progression_major=[(5, "m9"), (3, "maj7"), (0, "maj9"), (4, "7")],
    ),
    "drill": StyleTemplate(
        id="drill",
        label="Dark Drill",
        genre_family="trap",
        suggested_bpm=142,
        bpm_range=(136, 148),
        suggested_key="C minor",
        swing=0.06,
        sparse_hats=False,
        heavy_808_default=True,
        preferred_808_preset="glide-808",
        default_chords_preset="grand-piano",
        default_lead_preset="solo-violin",
        default_pad_preset="dark-atmospheric-pad",
        default_fx_preset="fx-riser",
        keys_lowpass_hz=2400,
        lead_reverb_send=0.36,
        lead_delay_send=0.22,
        pad_reverb_send=0.45,
        keys_reverb_send=0.25,
        groove_hint=(
            "140-145BPM drill; syncopated kick; snare on beat 3 and bar-2 beat 4.5; "
            "skipping 3-3-2 hi-hat cadence; heavy gliding 808 with octave slides; "
            "haunting minor piano/strings chords; dark cinematic space."
        ),
        chord_progression_minor=[(0, "m7"), (0, "m9"), (5, "maj7"), (4, "m7")],
        chord_progression_major=[(5, "m7"), (3, "maj7"), (0, "maj7"), (4, "7")],
    ),
    "trap": StyleTemplate(
        id="trap",
        label="Modern Dark Trap",
        genre_family="trap",
        suggested_bpm=140,
        bpm_range=(130, 152),
        suggested_key="C minor",
        swing=0.08,
        sparse_hats=False,
        heavy_808_default=True,
        preferred_808_preset="trap-808",
        default_chords_preset="lofi-felt-piano",
        default_lead_preset="glass-bell-kalimba",
        default_pad_preset="dark-atmospheric-pad",
        default_fx_preset="fx-riser",
        keys_lowpass_hz=2600,
        lead_reverb_send=0.34,
        lead_delay_send=0.22,
        pad_reverb_send=0.44,
        keys_reverb_send=0.24,
        groove_hint=(
            "Half-time snare/clap on beat 3 (steps 8,24)+ghosts; punchy syncopated kick; "
            "dynamic 16th hi-hats with pitch-dip rolls (pitchOff -2/-3) & open-hat accents; "
            "hard kick-locked 808 in MIDI 36-50; moody minor keys; sparse memorable hook w/ rests."
        ),
        chord_progression_minor=[(0, "m7"), (5, "maj7"), (6, "7"), (4, "m7")],
        chord_progression_major=[(0, "maj7"), (4, "7"), (5, "m7"), (3, "maj7")],
    ),
    "lofi": StyleTemplate(
        id="lofi",
        label="Dusty Lo-Fi Hip-Hop",
        genre_family="lofi",
        suggested_bpm=82,
        bpm_range=(72, 92),
        suggested_key="A minor",
        swing=0.24,
        sparse_hats=True,
        heavy_808_default=False,
        preferred_808_preset="moog-analog-sub",
        default_chords_preset="lofi-felt-piano",
        default_lead_preset="electric-rhodes",
        default_pad_preset="warm-analog-pad",
        default_fx_preset="fx-vinyl-crackle",
        keys_lowpass_hz=1750,
        lead_reverb_send=0.34,
        lead_delay_send=0.18,
        pad_reverb_send=0.42,
        keys_reverb_send=0.26,
        groove_hint=(
            "Swung dusty 75-90BPM groove (swing 0.22-0.28); off-grid boom-bap kick+ghosts; "
            "soft snare 4&12 + wood rim; gentle humanized hats; warm rounded sub; "
            "jazzy lowpass felt piano / Rhodes 7th-9th chords; unhurried melody w/ space."
        ),
        chord_progression_minor=[(0, "m9"), (3, "m9"), (6, "maj7"), (5, "maj7")],
        chord_progression_major=[(1, "m9"), (4, "9"), (0, "maj9"), (5, "m7")],
    ),
    "boom_bap": StyleTemplate(
        id="boom_bap",
        label="90s Boom Bap",
        genre_family="boom_bap",
        suggested_bpm=90,
        bpm_range=(84, 98),
        suggested_key="D minor",
        swing=0.22,
        sparse_hats=False,
        heavy_808_default=False,
        preferred_808_preset="picked-electric-bass",
        default_chords_preset="wurlitzer",
        default_lead_preset="solo-violin",
        default_pad_preset="lush-string-ensemble",
        default_fx_preset="fx-vinyl-crackle",
        keys_lowpass_hz=2200,
        lead_reverb_send=0.28,
        lead_delay_send=0.16,
        pad_reverb_send=0.36,
        keys_reverb_send=0.20,
        groove_hint=(
            "Heavy 90s swing (0.18-0.24); gritty syncopated kick (0,2,7,10); cracking snare 4&12 "
            "+ ghost snares; swung hats + open-hat lift on 14; warm electric/moog bass; "
            "soulful Wurlitzer/Rhodes chords; expressive sparse lead."
        ),
        chord_progression_minor=[(0, "m7"), (3, "m7"), (5, "maj7"), (4, "7")],
        chord_progression_major=[(0, "maj7"), (5, "m7"), (1, "m7"), (4, "7")],
    ),
    "rnb": StyleTemplate(
        id="rnb",
        label="Silky Modern R&B",
        genre_family="rnb",
        suggested_bpm=90,
        bpm_range=(76, 102),
        suggested_key="F minor",
        swing=0.18,
        sparse_hats=True,
        heavy_808_default=False,
        preferred_808_preset="pure-sine-sub",
        default_chords_preset="electric-rhodes",
        default_lead_preset="acoustic-guitar-pluck",
        default_pad_preset="warm-analog-pad",
        default_fx_preset=None,
        keys_lowpass_hz=1850,
        lead_reverb_send=0.38,
        lead_delay_send=0.22,
        pad_reverb_send=0.46,
        keys_reverb_send=0.28,
        groove_hint=(
            "Silky R&B pocket (swing 0.16-0.22); deep sparse kick; crisp rim/snare on 4&12 "
            "+ delicate ghosts; airy hats with space; smooth sub bass; lush Rhodes 9th chords; "
            "intimate melodic phrases with breathing room."
        ),
        chord_progression_minor=[(0, "m9"), (5, "maj7"), (3, "m9"), (4, "7")],
        chord_progression_major=[(0, "maj9"), (5, "m9"), (1, "m9"), (4, "9")],
    ),
    "house": StyleTemplate(
        id="house",
        label="Deep / Classic House",
        genre_family="house",
        suggested_bpm=124,
        bpm_range=(118, 128),
        suggested_key="F minor",
        swing=0.12,
        sparse_hats=False,
        heavy_808_default=False,
        preferred_808_preset="moog-analog-sub",
        default_chords_preset="electric-rhodes",
        default_lead_preset="arp-synth-pluck",
        default_pad_preset="warm-analog-pad",
        default_fx_preset="fx-riser",
        keys_lowpass_hz=3200,
        lead_reverb_send=0.28,
        lead_delay_send=0.26,
        pad_reverb_send=0.40,
        keys_reverb_send=0.24,
        groove_hint=(
            "4-on-the-floor kick (0,4,8,12); crisp clap on 4&12; offbeat open hat (2,6,10,14) "
            "+ quiet 16th closed-hat shuffle + Latin conga; pumping offbeat bassline; "
            "syncopated organ/Rhodes stabs; bouncy pluck hook."
        ),
        chord_progression_minor=[(0, "m9"), (5, "maj7"), (3, "m7"), (6, "maj7")],
        chord_progression_major=[(0, "maj7"), (5, "m7"), (3, "maj7"), (4, "7")],
    ),
    "pop": StyleTemplate(
        id="pop",
        label="Modern Pop",
        genre_family="pop",
        suggested_bpm=116,
        bpm_range=(104, 126),
        suggested_key="G major",
        swing=0.05,
        sparse_hats=False,
        heavy_808_default=False,
        preferred_808_preset="pluck-synth-bass",
        default_chords_preset="bright-pop-piano",
        default_lead_preset="acoustic-guitar-pluck",
        default_pad_preset="warm-analog-pad",
        default_fx_preset=None,
        keys_lowpass_hz=None,
        lead_reverb_send=0.28,
        lead_delay_send=0.20,
        pad_reverb_send=0.38,
        keys_reverb_send=0.20,
        groove_hint=(
            "Tight polished pocket; punchy kick (0,6,8,14); crisp snare/clap on 4&12; "
            "clean 8th hats w/ 16th turnaround; melodic pluck bass locked to kick; "
            "bright piano chords; catchy singable hook w/ clear rests."
        ),
        chord_progression_minor=[(0, "m7"), (5, "maj7"), (2, "maj7"), (6, "7")],
        chord_progression_major=[(0, "maj7"), (4, "7"), (5, "m7"), (3, "maj7")],
    ),
    "edm": StyleTemplate(
        id="edm",
        label="Anthemic EDM / Dance",
        genre_family="edm",
        suggested_bpm=128,
        bpm_range=(124, 136),
        suggested_key="F# minor",
        swing=0.04,
        sparse_hats=False,
        heavy_808_default=False,
        preferred_808_preset="dark-reese-bass",
        default_chords_preset="supersaw-lead",
        default_lead_preset="supersaw-lead",
        default_pad_preset="ethereal-choir-pad",
        default_fx_preset="fx-riser",
        keys_lowpass_hz=None,
        lead_reverb_send=0.36,
        lead_delay_send=0.28,
        pad_reverb_send=0.46,
        keys_reverb_send=0.26,
        groove_hint=(
            "Driving 4x4 kick; layered clap/snare 4&12 + bar-end build; "
            "pumping offbeat open hats + 16th hats; wide reese/FM bass pumping on offbeats; "
            "big supersaw chords; anthemic rhythmic lead hook + sweep FX."
        ),
        chord_progression_minor=[(0, "m7"), (5, "maj7"), (2, "maj7"), (6, "7")],
        chord_progression_major=[(0, "maj7"), (4, "7"), (5, "m7"), (3, "maj7")],
    ),
}

# Artist / reference / mood keyword detectors mapped to style template IDs
_STYLE_CUE_TABLE: list[tuple[str, tuple[str, ...]]] = [
    (
        "ovo_late_night",
        (
            "drake",
            "ovo",
            "4pm",
            "5am",
            "6pm",
            "calabasas",
            "calabassas",
            "toronto",
            "late night",
            "late-night",
            "midnight",
            "after hours",
            "nocturnal",
            "marvins room",
            "marvin's room",
            "tuscan",
            "partynextdoor",
            "pnd",
            "the weeknd",
            "weeknd",
            "bryson tiller",
            "trapsoul",
            "trap soul",
            "40 style",
            "noah 40",
            "underwater",
            "dark rnb",
            "dark r&b",
            "moody rnb",
        ),
    ),
    (
        "drill",
        (
            "drill",
            "uk drill",
            "ny drill",
            "pop smoke",
            "central cee",
            "fivio",
            "headie",
        ),
    ),
    (
        "lofi",
        (
            "lofi",
            "lo-fi",
            "lo fi",
            "study",
            "nujabes",
            "j dilla",
            "dilla",
            "dusty",
            "rainy",
            "coffee",
            "vinyl chill",
            "jazzhop",
            "chillhop",
        ),
    ),
    (
        "boom_bap",
        (
            "boom bap",
            "boom-bap",
            "boombap",
            "90s hip",
            "old school",
            "old-school",
            "dj premier",
            "nas ",
            "mf doom",
            "griselda",
            "alchemist",
            "east coast",
            "j cole",
            "joey badass",
        ),
    ),
    (
        "rnb",
        (
            "rnb",
            "r&b",
            "neo soul",
            "neo-soul",
            "sza",
            "frank ocean",
            "brent faiyaz",
            "daniel caesar",
            "giveon",
            "summer walker",
            "silky",
            "sensual",
            "slow jam",
        ),
    ),
    (
        "house",
        (
            "house",
            "deep house",
            "tech house",
            "uk garage",
            "2-step",
            "kaytranada",
            "fred again",
            "disclosure",
            "club groove",
            "four on the floor",
        ),
    ),
    (
        "edm",
        (
            "edm",
            "festival",
            "future bass",
            "dubstep",
            "trance",
            "techno",
            "rave",
            "progressive house",
            "avicii",
            "skrillex",
            "illenium",
        ),
    ),
    (
        "trap",
        (
            "trap",
            "metro boomin",
            "future type",
            "travis scott",
            "21 savage",
            "lil baby",
            "gunna",
            "playboi carti",
            "hard beat",
            "808",
        ),
    ),
    (
        "pop",
        (
            "pop",
            "radio",
            "dua lipa",
            "billie",
            "taylor",
            "synth pop",
            "upbeat pop",
        ),
    ),
]


@dataclass
class PromptMusicPlan:
    """Resolved musical intent parsed from user prompt + genre + context."""

    style: StyleTemplate
    style_explicitly_matched: bool
    named_instruments: dict[str, str] = field(default_factory=dict)  # role -> preset_id
    required_roles: list[str] = field(default_factory=list)
    heavy_808: bool = False
    glide_808: bool = False
    allow_chiptune: bool = False
    mood_tags: list[str] = field(default_factory=list)
    suggested_bpm: int = 120
    suggested_key: str = "C minor"


def parse_prompt_music_plan(prompt: str, genre: str = "trap") -> PromptMusicPlan:
    """Parse prompt for artist/style cues, explicitly named instruments, heavy 808s, and mood."""
    raw = (prompt or "").strip()
    lower = f" {raw.lower()} "
    genre_norm = (genre or "").strip().lower().replace("-", "_").replace(" ", "_")

    # 1. Match artist / reference / mood style cue first (overrides generic genre chip!)
    matched_style_id: str | None = None
    for style_id, cues in _STYLE_CUE_TABLE:
        if any(cue in lower for cue in cues):
            matched_style_id = style_id
            break

    style_explicitly_matched = matched_style_id is not None
    if matched_style_id is None:
        if genre_norm in STYLE_TEMPLATES:
            matched_style_id = genre_norm
        elif genre_norm in ("hiphop", "hip_hop"):
            matched_style_id = "trap"
        elif genre_norm in ("lo_fi",):
            matched_style_id = "lofi"
        else:
            matched_style_id = "trap"

    style = STYLE_TEMPLATES[matched_style_id]

    # 2. Detect chiptune opt-in (blocked by default unless explicitly requested)
    allow_chiptune = any(kw in lower for kw in _CHIPTUNE_KEYWORDS)

    # 3. Detect heavy / gliding 808 cues
    glide_808 = any(kw in lower for kw in _GLIDE_808_KEYWORDS) or style.id in (
        "drill",
        "ovo_late_night",
    )
    heavy_prompt = any(kw in lower for kw in _HEAVY_808_KEYWORDS)
    heavy_808 = heavy_prompt or style.heavy_808_default

    # 4. Extract explicitly named instruments (these ALWAYS override generic defaults!)
    named: dict[str, str] = {}
    required_roles: list[str] = []

    def _lock(role: str, preset_id: str, *, require: bool = True) -> None:
        named[role] = preset_id
        if require and role not in required_roles:
            required_roles.append(role)

    # Lead / solo instrument cues
    if any(w in lower for w in ("violin solo", "solo violin", "violin", "fiddle")):
        _lock("lead", "solo-violin")
    elif any(w in lower for w in ("pizzicato",)):
        _lock("lead", "pizzicato-strings")
    elif any(w in lower for w in ("cello",)):
        _lock("pad", "cello-section")
        if "lead" not in named:
            _lock("lead", "cello-section")
    elif any(w in lower for w in ("guitar solo", "acoustic guitar", "nylon guitar", "guitar")):
        if "funk" in lower or "muted" in lower:
            _lock("lead", "muted-funk-guitar")
        else:
            _lock("lead", "acoustic-guitar-pluck")
    elif any(w in lower for w in ("harp",)):
        _lock("lead", "harp-pluck")
    elif any(w in lower for w in ("kalimba", "bell", "bells", "glockenspiel")):
        _lock("lead", "glass-bell-kalimba")
    elif any(w in lower for w in ("brass", "horn", "horns", "trumpet")):
        _lock("lead", "cinematic-brass")
    elif any(w in lower for w in ("supersaw",)):
        _lock("lead", "supersaw-lead")
    elif allow_chiptune:
        _lock("lead", "chiptune-square")

    # Strings ensemble / pad cues
    if any(w in lower for w in ("string ensemble", "strings", "orchestral", "cinematic strings")):
        _lock("pad", "lush-string-ensemble")
    elif any(w in lower for w in ("choir", "vocal pad", "vocals", "angelic")):
        _lock("pad", "ethereal-choir-pad")
    elif any(
        w in lower
        for w in (
            "reverb pad",
            "dark pad",
            "ambient pad",
            "atmosphere",
            "late night",
            "ovo",
            "drake",
        )
    ):
        _lock("pad", "dark-atmospheric-pad")

    # Piano / Keys / Chords cues (named "piano" ALWAYS picks a piano preset!)
    if any(w in lower for w in ("rhodes", "electric piano", "e-piano")):
        _lock("chords", "electric-rhodes")
    elif any(w in lower for w in ("wurlitzer", "wurli")):
        _lock("chords", "wurlitzer")
    elif any(w in lower for w in ("felt piano", "lofi piano", "lo-fi piano", "soft piano")):
        _lock("chords", "lofi-felt-piano")
    elif any(w in lower for w in ("grand piano", "dark piano", "piano")):
        if style.id in ("ovo_late_night", "lofi", "rnb") or any(
            w in lower for w in ("soft", "warm", "chill", "late night", "moody", "sad")
        ):
            _lock("chords", "lofi-felt-piano")
        elif style.id == "pop" or any(w in lower for w in ("bright", "upbeat", "happy")):
            _lock("chords", "bright-pop-piano")
        else:
            _lock("chords", "grand-piano")
        # If user asked specifically for piano and no other solo lead is named, keep piano prominent
        if "piano solo" in lower and "lead" not in named:
            _lock("lead", named["chords"])
    elif any(w in lower for w in ("organ", "hammond")):
        _lock("chords", "warm-organ")
    elif any(w in lower for w in ("clav", "harpsichord")):
        _lock("chords", "clav-harpsichord")

    # Bass / 808 cues
    if "reese" in lower:
        _lock("bass", "dark-reese-bass")
    elif "303" in lower or "acid" in lower:
        _lock("bass", "acid-303-bass")
    elif "moog" in lower:
        _lock("bass", "moog-analog-sub")
    elif heavy_prompt and not any(w in lower for w in ("glide", "slide", "sliding", "drill")):
        # "hard trap, heavy 808s", "knocking", "bass-heavy", "distorted" -> Saturated 808!
        _lock("bass", "saturated-808")
    elif glide_808 and (heavy_808 or style.id in ("drill", "ovo_late_night")):
        _lock("bass", "glide-808")
    elif heavy_808 and style.id == "trap":
        _lock("bass", "saturated-808" if heavy_prompt else "trap-808")
    elif "808" in lower:
        _lock("bass", "glide-808" if glide_808 else "trap-808")

    # Mood tags for prompt context & dynamics
    mood_tags: list[str] = []
    for tag, words in (
        ("dark", ("dark", "moody", "eerie", "menacing", "haunting", "sinister")),
        (
            "late-night",
            ("late night", "late-night", "midnight", "4pm", "5am", "nocturnal", "ovo", "drake"),
        ),
        ("sad", ("sad", "melancholic", "emotional", "heartbreak", "lonely")),
        ("hard", ("hard", "heavy", "knocking", "aggressive", "rage", "bass-heavy")),
        ("chill", ("chill", "warm", "smooth", "silky", "dreamy", "lofi", "lo-fi")),
        ("cinematic", ("cinematic", "orchestral", "epic", "violin", "strings")),
    ):
        if any(w in lower for w in words):
            mood_tags.append(tag)

    return PromptMusicPlan(
        style=style,
        style_explicitly_matched=style_explicitly_matched,
        named_instruments=named,
        required_roles=required_roles,
        heavy_808=heavy_808,
        glide_808=glide_808,
        allow_chiptune=allow_chiptune,
        mood_tags=mood_tags,
        suggested_bpm=style.suggested_bpm,
        suggested_key=style.suggested_key,
    )


def build_part_mix_spec(
    *,
    role: str,
    part_name: str,
    preset_id: str | None,
    plan: PromptMusicPlan,
) -> tuple[float, float, list[dict[str, Any]], list[dict[str, Any]]]:
    """Return producer-calibrated (volume, pan, effects_json, sends_json) for a generated part.

    Uses the merged PR #17 Mixer FX types (filter, eq3, compressor, limiter, distortion,
    chorus, reverb, delay) and default send buses (Insert 15 = Reverb Send, Insert 16 = Delay Send).
    """
    style = plan.style
    tok = f"{part_name} {preset_id or ''}".lower()
    effects: list[dict[str, Any]] = []
    sends: list[dict[str, Any]] = []

    if role == "drums":
        if "kick" in tok:
            volume = 0.92 if plan.heavy_808 else 0.88
            pan = 0.0
            effects.append(
                {
                    "id": "fx-kick-comp",
                    "type": "compressor",
                    "enabled": True,
                    "wet": 1.0,
                    "params": {"threshold": -14, "ratio": 3.5, "attack": 0.008, "release": 0.14},
                }
            )
        elif "snare" in tok or "clap" in tok or "rim" in tok:
            volume = 0.82 if style.id == "ovo_late_night" else 0.85
            pan = -0.06 if "rim" in tok else 0.0
            effects.append(
                {
                    "id": "fx-snare-comp",
                    "type": "compressor",
                    "enabled": True,
                    "wet": 1.0,
                    "params": {"threshold": -16, "ratio": 3.0, "attack": 0.01, "release": 0.16},
                }
            )
            if style.id in ("ovo_late_night", "lofi", "rnb"):
                sends.append({"target_insert_index": 15, "amount": 0.18})
        elif "open" in tok:
            volume = 0.62 if style.sparse_hats else 0.68
            pan = -0.22
            sends.append({"target_insert_index": 15, "amount": 0.12})
        elif "hat" in tok or "hi-hat" in tok:
            volume = 0.56 if style.sparse_hats else 0.64
            pan = 0.2
        elif "riser" in tok or "vinyl" in tok or "crackle" in tok or "fx" in tok:
            volume = 0.34 if "vinyl" in tok or "crackle" in tok else 0.52
            pan = 0.0
            sends.append({"target_insert_index": 15, "amount": 0.38})
        else:
            volume = 0.72
            pan = -0.18
        return volume, pan, effects, sends

    if role == "bass":
        is_heavy = plan.heavy_808 or preset_id in ("saturated-808", "glide-808")
        volume = 0.94 if is_heavy else 0.86
        pan = 0.0
        if is_heavy:
            is_saturated = preset_id == "saturated-808"
            effects.extend(
                [
                    {
                        "id": "fx-808-sat",
                        "type": "distortion",
                        "enabled": True,
                        "wet": 0.50 if is_saturated else 0.34,
                        "params": {"distortion": 0.46 if is_saturated else 0.28},
                    },
                    {
                        "id": "fx-808-eq",
                        "type": "eq3",
                        "enabled": True,
                        "wet": 1.0,
                        "params": {"low": 3.5, "mid": -1.5, "high": -4.0},
                    },
                    {
                        "id": "fx-808-lim",
                        "type": "limiter",
                        "enabled": True,
                        "wet": 1.0,
                        "params": {"threshold": -1.5},
                    },
                ]
            )
        else:
            effects.extend(
                [
                    {
                        "id": "fx-bass-comp",
                        "type": "compressor",
                        "enabled": True,
                        "wet": 1.0,
                        "params": {"threshold": -18, "ratio": 3.5, "attack": 0.015, "release": 0.2},
                    },
                    {
                        "id": "fx-bass-lim",
                        "type": "limiter",
                        "enabled": True,
                        "wet": 1.0,
                        "params": {"threshold": -1.5},
                    },
                ]
            )
        return volume, pan, effects, sends

    if role == "chords":
        volume = 0.74 if style.id == "ovo_late_night" else 0.76
        pan = -0.14
        if style.keys_lowpass_hz is not None:
            effects.append(
                {
                    "id": "fx-keys-lp",
                    "type": "filter",
                    "enabled": True,
                    "wet": 1.0,
                    "params": {
                        "filterType": "lowpass",
                        "frequency": style.keys_lowpass_hz,
                        "Q": 1.1,
                    },
                }
            )
        if style.id in ("ovo_late_night", "lofi", "rnb"):
            effects.append(
                {
                    "id": "fx-keys-chorus",
                    "type": "chorus",
                    "enabled": True,
                    "wet": 0.26,
                    "params": {"frequency": 1.4, "depth": 0.55, "delayTime": 3.5},
                }
            )
        if style.keys_reverb_send > 0:
            sends.append({"target_insert_index": 15, "amount": style.keys_reverb_send})
        return volume, pan, effects, sends

    if role == "pad":
        volume = 0.62
        pan = 0.16
        effects.append(
            {
                "id": "fx-pad-lp",
                "type": "filter",
                "enabled": True,
                "wet": 1.0,
                "params": {"filterType": "lowpass", "frequency": 2600, "Q": 0.9},
            }
        )
        effects.append(
            {
                "id": "fx-pad-chorus",
                "type": "chorus",
                "enabled": True,
                "wet": 0.34,
                "params": {"frequency": 1.1, "depth": 0.65, "delayTime": 4.2},
            }
        )
        if style.pad_reverb_send > 0:
            sends.append({"target_insert_index": 15, "amount": style.pad_reverb_send})
        return volume, pan, effects, sends

    # lead / arp
    is_solo_violin = preset_id == "solo-violin"
    volume = 0.86 if is_solo_violin else 0.78
    pan = 0.05 if role == "lead" else 0.22
    effects.append(
        {
            "id": "fx-lead-eq",
            "type": "eq3",
            "enabled": True,
            "wet": 1.0,
            "params": (
                {"low": -4.0, "mid": 1.5, "high": 2.0}
                if is_solo_violin
                else {"low": -3.0, "mid": 1.0, "high": 0.5}
            ),
        }
    )
    effects.append(
        {
            "id": "fx-lead-comp",
            "type": "compressor",
            "enabled": True,
            "wet": 1.0,
            "params": {"threshold": -18, "ratio": 2.5, "attack": 0.015, "release": 0.2},
        }
    )
    if style.lead_reverb_send > 0:
        sends.append({"target_insert_index": 15, "amount": style.lead_reverb_send})
    if style.lead_delay_send > 0:
        sends.append({"target_insert_index": 16, "amount": style.lead_delay_send})
    return volume, pan, effects, sends
