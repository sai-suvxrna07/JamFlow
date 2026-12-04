from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

ChannelKindStr = Literal["synth", "fm_synth", "drum_kit", "sampler"]


@dataclass(frozen=True)
class PresetMeta:
    id: str
    name: str
    category: str
    kind: ChannelKindStr
    root_note: int
    color: str
    fallback_instrument_json: dict[str, Any]


# Complete catalog mirroring web/src/lib/audio/presets.ts (PR #17) with safe
# legacy fallback fields so audio works both before and after PR #17 merges.
PRESET_CATALOG: dict[str, PresetMeta] = {
    # ── Pianos & Keys ────────────────────────────────────────────────────────
    "grand-piano": PresetMeta(
        id="grand-piano",
        name="Grand Piano",
        category="pianos_keys",
        kind="synth",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "electric-rhodes": PresetMeta(
        id="electric-rhodes",
        name="Electric Rhodes",
        category="pianos_keys",
        kind="fm_synth",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"harmonicity": 2.0, "modulationIndex": 3.2},
    ),
    "wurlitzer": PresetMeta(
        id="wurlitzer",
        name="Wurlitzer EP",
        category="pianos_keys",
        kind="fm_synth",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"harmonicity": 2.5, "modulationIndex": 4.2},
    ),
    "lofi-felt-piano": PresetMeta(
        id="lofi-felt-piano",
        name="Lo-Fi Felt Piano",
        category="pianos_keys",
        kind="synth",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "bright-pop-piano": PresetMeta(
        id="bright-pop-piano",
        name="Bright Pop Piano",
        category="pianos_keys",
        kind="synth",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "clav-harpsichord": PresetMeta(
        id="clav-harpsichord",
        name="Clav / Harpsichord",
        category="pianos_keys",
        kind="synth",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "warm-organ": PresetMeta(
        id="warm-organ",
        name="Warm Organ",
        category="pianos_keys",
        kind="synth",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"waveform": "sine"},
    ),
    # ── Bass & 808s ──────────────────────────────────────────────────────────
    "pure-sine-sub": PresetMeta(
        id="pure-sine-sub",
        name="Deep Pure Sine Sub",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "sine"},
    ),
    "trap-808": PresetMeta(
        id="trap-808",
        name="Trap 808",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "saturated-808": PresetMeta(
        id="saturated-808",
        name="Saturated 808",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "glide-808": PresetMeta(
        id="glide-808",
        name="Glide 808",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "dark-reese-bass": PresetMeta(
        id="dark-reese-bass",
        name="Dark Reese Bass",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "moog-analog-sub": PresetMeta(
        id="moog-analog-sub",
        name="Moog Analog Sub",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "acid-303-bass": PresetMeta(
        id="acid-303-bass",
        name="Acid 303 Bass",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "punchy-fm-bass": PresetMeta(
        id="punchy-fm-bass",
        name="Punchy FM Bass",
        category="bass_808",
        kind="fm_synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"harmonicity": 1.0, "modulationIndex": 5.0},
    ),
    "pluck-synth-bass": PresetMeta(
        id="pluck-synth-bass",
        name="Pluck Synth Bass",
        category="bass_808",
        kind="synth",
        root_note=36,
        color="#a78bfa",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "picked-electric-bass": PresetMeta(
        id="picked-electric-bass",
        name="Picked Electric Bass",
        category="bass_808",
        kind="fm_synth",
        root_note=40,
        color="#a78bfa",
        fallback_instrument_json={"harmonicity": 2.0, "modulationIndex": 2.4},
    ),
    # ── Strings & Orchestral ─────────────────────────────────────────────────
    "solo-violin": PresetMeta(
        id="solo-violin",
        name="Solo Violin",
        category="strings_orchestral",
        kind="synth",
        root_note=64,
        color="#38bdf8",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "lush-string-ensemble": PresetMeta(
        id="lush-string-ensemble",
        name="Lush String Ensemble",
        category="strings_orchestral",
        kind="synth",
        root_note=60,
        color="#fb7185",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "deep-cello": PresetMeta(
        id="deep-cello",
        name="Deep Cello",
        category="strings_orchestral",
        kind="synth",
        root_note=48,
        color="#fb7185",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "pizzicato-strings": PresetMeta(
        id="pizzicato-strings",
        name="Pizzicato Strings",
        category="strings_orchestral",
        kind="synth",
        root_note=60,
        color="#facc15",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "harp-pluck": PresetMeta(
        id="harp-pluck",
        name="Harp Pluck",
        category="strings_orchestral",
        kind="fm_synth",
        root_note=60,
        color="#facc15",
        fallback_instrument_json={"harmonicity": 3.0, "modulationIndex": 2.2},
    ),
    "cinematic-brass": PresetMeta(
        id="cinematic-brass",
        name="Cinematic Brass",
        category="strings_orchestral",
        kind="synth",
        root_note=55,
        color="#fb7185",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "ethereal-choir-pad": PresetMeta(
        id="ethereal-choir-pad",
        name="Ethereal Choir Pad",
        category="strings_orchestral",
        kind="synth",
        root_note=60,
        color="#fb7185",
        fallback_instrument_json={"waveform": "sine"},
    ),
    # ── Synths & Guitars ─────────────────────────────────────────────────────
    "supersaw-lead": PresetMeta(
        id="supersaw-lead",
        name="Supersaw Lead",
        category="synths_guitars",
        kind="synth",
        root_note=60,
        color="#38bdf8",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "detuned-analog-lead": PresetMeta(
        id="detuned-analog-lead",
        name="Detuned Analog Lead",
        category="synths_guitars",
        kind="synth",
        root_note=64,
        color="#38bdf8",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "warm-analog-pad": PresetMeta(
        id="warm-analog-pad",
        name="Warm Analog Pad",
        category="synths_guitars",
        kind="synth",
        root_note=60,
        color="#fb7185",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    "dark-atmospheric-pad": PresetMeta(
        id="dark-atmospheric-pad",
        name="Dark Atmospheric Pad",
        category="synths_guitars",
        kind="fm_synth",
        root_note=55,
        color="#fb7185",
        fallback_instrument_json={"harmonicity": 1.5, "modulationIndex": 2.5},
    ),
    "glass-bell-kalimba": PresetMeta(
        id="glass-bell-kalimba",
        name="Glass Bell / Kalimba",
        category="synths_guitars",
        kind="fm_synth",
        root_note=67,
        color="#38bdf8",
        fallback_instrument_json={"harmonicity": 3.5, "modulationIndex": 4.0},
    ),
    "acoustic-guitar-pluck": PresetMeta(
        id="acoustic-guitar-pluck",
        name="Acoustic Guitar Pluck",
        category="synths_guitars",
        kind="fm_synth",
        root_note=57,
        color="#38bdf8",
        fallback_instrument_json={"harmonicity": 2.0, "modulationIndex": 2.8},
    ),
    "muted-funk-guitar": PresetMeta(
        id="muted-funk-guitar",
        name="Muted Funk Guitar",
        category="synths_guitars",
        kind="synth",
        root_note=60,
        color="#facc15",
        fallback_instrument_json={"waveform": "square"},
    ),
    "arp-synth-pluck": PresetMeta(
        id="arp-synth-pluck",
        name="Arp Synth Pluck",
        category="synths_guitars",
        kind="synth",
        root_note=60,
        color="#facc15",
        fallback_instrument_json={"waveform": "triangle"},
    ),
    # ── Drums & Percussion ───────────────────────────────────────────────────
    "kick-trap": PresetMeta(
        id="kick-trap",
        name="Trap Kick",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#f97316",
        fallback_instrument_json={"sampleUrl": "/samples/kick-808.wav"},
    ),
    "kick-boombap": PresetMeta(
        id="kick-boombap",
        name="Boom Bap Kick",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#f97316",
        fallback_instrument_json={"sampleUrl": "/samples/kick-punch.wav"},
    ),
    "kick-house": PresetMeta(
        id="kick-house",
        name="House 4x4 Kick",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#f97316",
        fallback_instrument_json={"sampleUrl": "/samples/kick-punch.wav"},
    ),
    "kick-lofi": PresetMeta(
        id="kick-lofi",
        name="Lo-Fi Kick",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#f97316",
        fallback_instrument_json={"sampleUrl": "/samples/kick-punch.wav"},
    ),
    "kick-drill": PresetMeta(
        id="kick-drill",
        name="Drill Kick",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#f97316",
        fallback_instrument_json={"sampleUrl": "/samples/kick-808.wav"},
    ),
    "snare-trap": PresetMeta(
        id="snare-trap",
        name="Trap Snare",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"sampleUrl": "/samples/snare-crisp.wav"},
    ),
    "snare-boombap": PresetMeta(
        id="snare-boombap",
        name="Boom Bap Snare",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"sampleUrl": "/samples/snare-crisp.wav"},
    ),
    "snare-lofi": PresetMeta(
        id="snare-lofi",
        name="Lo-Fi Snare",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#2dd4bf",
        fallback_instrument_json={"sampleUrl": "/samples/snare-crisp.wav"},
    ),
    "clap-house": PresetMeta(
        id="clap-house",
        name="House Clap",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#fb7185",
        fallback_instrument_json={"sampleUrl": "/samples/clap-tight.wav"},
    ),
    "clap-trap": PresetMeta(
        id="clap-trap",
        name="Trap Clap",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#fb7185",
        fallback_instrument_json={"sampleUrl": "/samples/clap-tight.wav"},
    ),
    "hat-trap-closed": PresetMeta(
        id="hat-trap-closed",
        name="Closed Hi-Hat",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#facc15",
        fallback_instrument_json={"sampleUrl": "/samples/hat-closed.wav"},
    ),
    "hat-drill-open": PresetMeta(
        id="hat-drill-open",
        name="Open Hi-Hat",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#fde047",
        fallback_instrument_json={"sampleUrl": "/samples/hat-open.wav"},
    ),
    "perc-rim-wood": PresetMeta(
        id="perc-rim-wood",
        name="Rimshot / Wood Perc",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#84cc16",
        fallback_instrument_json={"sampleUrl": "/samples/perc-rim.wav"},
    ),
    "perc-conga-latin": PresetMeta(
        id="perc-conga-latin",
        name="Tuned Conga",
        category="drums_perc",
        kind="drum_kit",
        root_note=60,
        color="#84cc16",
        fallback_instrument_json={"sampleUrl": "/samples/tom-low.wav"},
    ),
    # ── FX & Textures ────────────────────────────────────────────────────────
    "fx-riser": PresetMeta(
        id="fx-riser",
        name="Synth Riser",
        category="fx_textures",
        kind="synth",
        root_note=60,
        color="#c084fc",
        fallback_instrument_json={"waveform": "sawtooth"},
    ),
    "fx-downlifter": PresetMeta(
        id="fx-downlifter",
        name="Downlifter Sweep",
        category="fx_textures",
        kind="synth",
        root_note=60,
        color="#c084fc",
        fallback_instrument_json={"waveform": "sine"},
    ),
    "fx-sub-impact": PresetMeta(
        id="fx-sub-impact",
        name="Sub Impact",
        category="fx_textures",
        kind="drum_kit",
        root_note=36,
        color="#c084fc",
        fallback_instrument_json={"sampleUrl": "/samples/kick-808.wav"},
    ),
    "fx-vinyl-crackle": PresetMeta(
        id="fx-vinyl-crackle",
        name="Vinyl Crackle",
        category="fx_textures",
        kind="synth",
        root_note=60,
        color="#facc15",
        fallback_instrument_json={"waveform": "sine"},
    ),
}

VALID_STARTER_SAMPLE_URLS = frozenset(
    {
        "/samples/kick-punch.wav",
        "/samples/kick-808.wav",
        "/samples/snare-crisp.wav",
        "/samples/clap-tight.wav",
        "/samples/hat-closed.wav",
        "/samples/hat-open.wav",
        "/samples/perc-rim.wav",
        "/samples/tom-low.wav",
        "/samples/bass-808-c2.wav",
        "/samples/pluck-c4.wav",
    }
)


def normalize_genre(genre: str, prompt: str = "") -> str:
    """Normalize arbitrary genre/prompt strings into one of the 7 core producer genres."""
    g = genre.strip().lower().replace("-", "_").replace(" ", "_")
    text = f"{g} {prompt.lower()}"
    if g in ("trap", "lofi", "house", "boom_bap", "pop", "rnb", "edm"):
        return g
    if any(w in text for w in ("boom_bap", "boombap", "boom bap", "old school", "90s")):
        return "boom_bap"
    if any(w in text for w in ("trap", "drill", "808", "hiphop", "hip_hop", "hip hop")):
        return "trap"
    if any(w in text for w in ("lofi", "lo_fi", "lo-fi", "chill", "study", "jazzhop")):
        return "lofi"
    if any(w in text for w in ("rnb", "r&b", "neo_soul", "neo soul", "soul")):
        return "rnb"
    if any(w in text for w in ("house", "deep house", "tech house", "garage", "club")):
        return "house"
    if any(w in text for w in ("edm", "techno", "dubstep", "future bass", "trance", "dance")):
        return "edm"
    if "pop" in text:
        return "pop"
    return "trap"


# Genre-curated preset palettes so LLM prompts stay tiny (~40 tokens) yet
# pick authentic instruments for every genre.
GENRE_PRESET_PALETTES: dict[str, dict[str, list[str]]] = {
    "trap": {
        "drums": [
            "kick-trap",
            "kick-drill",
            "snare-trap",
            "clap-trap",
            "hat-trap-closed",
            "hat-drill-open",
        ],
        "bass": ["trap-808", "glide-808", "saturated-808", "dark-reese-bass"],
        "chords": ["lofi-felt-piano", "grand-piano", "dark-atmospheric-pad"],
        "lead": ["glass-bell-kalimba", "solo-violin", "grand-piano", "arp-synth-pluck"],
        "arp": ["harp-pluck", "glass-bell-kalimba", "arp-synth-pluck"],
        "pad": ["dark-atmospheric-pad", "lush-string-ensemble", "ethereal-choir-pad"],
    },
    "lofi": {
        "drums": ["kick-lofi", "snare-lofi", "hat-trap-closed", "perc-rim-wood"],
        "bass": ["moog-analog-sub", "pure-sine-sub", "picked-electric-bass"],
        "chords": ["lofi-felt-piano", "electric-rhodes", "wurlitzer"],
        "lead": ["electric-rhodes", "acoustic-guitar-pluck", "glass-bell-kalimba"],
        "arp": ["acoustic-guitar-pluck", "harp-pluck", "glass-bell-kalimba"],
        "pad": ["warm-analog-pad", "ethereal-choir-pad"],
    },
    "house": {
        "drums": [
            "kick-house",
            "clap-house",
            "hat-trap-closed",
            "hat-drill-open",
            "perc-conga-latin",
        ],
        "bass": ["moog-analog-sub", "punchy-fm-bass", "pluck-synth-bass", "acid-303-bass"],
        "chords": ["electric-rhodes", "warm-organ", "bright-pop-piano"],
        "lead": ["arp-synth-pluck", "detuned-analog-lead", "muted-funk-guitar"],
        "arp": ["arp-synth-pluck", "clav-harpsichord"],
        "pad": ["warm-analog-pad", "lush-string-ensemble"],
    },
    "boom_bap": {
        "drums": [
            "kick-boombap",
            "snare-boombap",
            "hat-trap-closed",
            "hat-drill-open",
            "perc-rim-wood",
        ],
        "bass": ["picked-electric-bass", "moog-analog-sub", "pure-sine-sub"],
        "chords": ["wurlitzer", "electric-rhodes", "lofi-felt-piano"],
        "lead": ["solo-violin", "muted-funk-guitar", "electric-rhodes"],
        "arp": ["pizzicato-strings", "acoustic-guitar-pluck"],
        "pad": ["lush-string-ensemble", "warm-analog-pad"],
    },
    "pop": {
        "drums": ["kick-house", "snare-trap", "clap-house", "hat-trap-closed", "perc-rim-wood"],
        "bass": ["pluck-synth-bass", "punchy-fm-bass", "moog-analog-sub"],
        "chords": ["bright-pop-piano", "electric-rhodes", "acoustic-guitar-pluck"],
        "lead": ["detuned-analog-lead", "arp-synth-pluck", "bright-pop-piano"],
        "arp": ["arp-synth-pluck", "acoustic-guitar-pluck"],
        "pad": ["warm-analog-pad", "ethereal-choir-pad"],
    },
    "rnb": {
        "drums": ["kick-lofi", "snare-lofi", "perc-rim-wood", "hat-trap-closed", "hat-drill-open"],
        "bass": ["pure-sine-sub", "moog-analog-sub", "picked-electric-bass"],
        "chords": ["electric-rhodes", "wurlitzer", "lofi-felt-piano"],
        "lead": ["acoustic-guitar-pluck", "glass-bell-kalimba", "solo-violin"],
        "arp": ["harp-pluck", "acoustic-guitar-pluck"],
        "pad": ["warm-analog-pad", "lush-string-ensemble"],
    },
    "edm": {
        "drums": ["kick-house", "clap-house", "snare-trap", "hat-trap-closed", "hat-drill-open"],
        "bass": ["dark-reese-bass", "moog-analog-sub", "punchy-fm-bass", "acid-303-bass"],
        "chords": ["supersaw-lead", "bright-pop-piano", "warm-analog-pad"],
        "lead": ["supersaw-lead", "detuned-analog-lead", "arp-synth-pluck"],
        "arp": ["arp-synth-pluck", "supersaw-lead"],
        "pad": ["ethereal-choir-pad", "cinematic-brass", "warm-analog-pad"],
    },
}

GENRE_GROOVE_HINTS: dict[str, str] = {
    "trap": (
        "Half-time snare/clap on beat 3 (steps 8,24)+ghosts; syncopated kick; "
        "16th hat groove w/ pitch-dip rolls (pitchOff -2/-3) & open-hat accents; "
        "808 locked to kick in MIDI 36-50; moody chords; sparse phrased hook w/ rests."
    ),
    "lofi": (
        "Swung dusty groove (swing 0.22-0.28); boom-bap kick (0,7,10)+ghosts; "
        "soft snare on 4,12+ghost rim/snare; varied hat velocities; warm sub locked to kick; "
        "jazzy 7th felt-piano/rhodes chords; laid-back phrased melody w/ space."
    ),
    "house": (
        "4-on-the-floor kick (0,4,8,12); crisp clap on 4,12; offbeat open hat (2,6,10,14) "
        "+ quiet 16th closed-hat shuffle; pumping offbeat bassline; syncopated organ/rhodes stabs; "
        "bouncy pluck hook."
    ),
    "boom_bap": (
        "Heavy 90s swing (0.18-0.24); punchy syncopated kick (0,2,7,10); crisp snare 4,12 "
        "+ low-vel ghost snares (9,15); swung hats + open-hat lift on 14; warm electric/moog bass; "
        "soulful wurlitzer/rhodes 7th chords; expressive sparse lead."
    ),
    "pop": (
        "Tight polished pocket (swing 0.05); punchy kick (0,6,8,14); snare/clap on 4,12; "
        "crisp 8th hats w/ 16th turnaround; melodic pluck bass locked to kick; "
        "bright piano chords; catchy singable hook w/ clear rests."
    ),
    "rnb": (
        "Silky pocket (swing 0.16-0.22); deep sparse kick (0,6,10); crisp rim/snare on 4,12 "
        "+ delicate ghosts; airy open hat; warm sine/moog sub; lush Rhodes 7th/9th chords; "
        "intimate melodic phrases w/ breathing room."
    ),
    "edm": (
        "Driving 4x4 kick (0,4,8,12); layered clap/snare 4,12 + bar-end fill; "
        "pumping offbeat open hats + 16th hats; wide reese/FM bass pumping on offbeats; "
        "big supersaw/piano chords; anthemic rhythmic lead hook."
    ),
}


def build_preset_instrument_json(
    preset_id: str,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build instrument_json carrying PR #17 presetId + safe pre-PR #17 fallback fields."""
    meta = PRESET_CATALOG.get(preset_id)
    base: dict[str, Any] = dict(existing or {})
    if meta is None:
        return base
    out: dict[str, Any] = {
        **meta.fallback_instrument_json,
        **base,
        "presetId": meta.id,
        "presetCategory": meta.category,
        "rootNote": int(base.get("rootNote") or meta.root_note),
    }
    # Sanitize hallucinated sampleUrl values if present
    sample_url = out.get("sampleUrl")
    if isinstance(sample_url, str) and sample_url not in VALID_STARTER_SAMPLE_URLS:
        fallback_url = meta.fallback_instrument_json.get("sampleUrl")
        if fallback_url:
            out["sampleUrl"] = fallback_url
        else:
            out.pop("sampleUrl", None)
    return out


def pick_preset_for_role(
    genre: str,
    role: str,
    prompt: str = "",
    part_name: str = "",
) -> PresetMeta:
    """Pick the most authentic PR #17 preset for a genre/role + prompt keywords."""
    g = normalize_genre(genre, prompt)
    text = f"{prompt} {part_name}".lower()

    if role == "drums":
        if any(w in text for w in ("open hat", "open hi-hat", "oh", "open_hat")):
            return PRESET_CATALOG["hat-drill-open"]
        if any(w in text for w in ("hat", "hi-hat", "hihat", "hh")):
            return PRESET_CATALOG["hat-trap-closed"]
        if any(w in text for w in ("clap",)):
            return PRESET_CATALOG["clap-trap" if g in ("trap", "boom_bap") else "clap-house"]
        if any(w in text for w in ("conga", "tom", "latin", "afro")):
            return PRESET_CATALOG["perc-conga-latin"]
        if any(w in text for w in ("rim", "perc", "wood", "shaker")):
            return PRESET_CATALOG["perc-rim-wood"]
        if any(w in text for w in ("snare", "snr")):
            if g == "boom_bap":
                return PRESET_CATALOG["snare-boombap"]
            if g in ("lofi", "rnb"):
                return PRESET_CATALOG["snare-lofi"]
            return PRESET_CATALOG["snare-trap"]
        # Default drum piece: genre-matched kick
        kick_map = {
            "trap": "kick-drill" if "drill" in text else "kick-trap",
            "lofi": "kick-lofi",
            "rnb": "kick-lofi",
            "house": "kick-house",
            "edm": "kick-house",
            "pop": "kick-house",
            "boom_bap": "kick-boombap",
        }
        return PRESET_CATALOG[kick_map.get(g, "kick-trap")]

    if role == "bass":
        if any(w in text for w in ("glide", "slide", "drill")):
            return PRESET_CATALOG["glide-808"]
        if any(w in text for w in ("distort", "hard", "aggressive", "saturat", "heavy")):
            return PRESET_CATALOG["saturated-808"]
        if any(w in text for w in ("reese", "cinematic")):
            return PRESET_CATALOG["dark-reese-bass"]
        if any(w in text for w in ("acid", "303", "squelch")):
            return PRESET_CATALOG["acid-303-bass"]
        if any(w in text for w in ("electric bass", "picked", "funk")):
            return PRESET_CATALOG["picked-electric-bass"]
        if any(w in text for w in ("moog", "analog")):
            return PRESET_CATALOG["moog-analog-sub"]
        if any(w in text for w in ("sine", "deep sub")):
            return PRESET_CATALOG["pure-sine-sub"]

    if role == "chords":
        if any(w in text for w in ("rhodes", "ep", "electric piano")):
            return PRESET_CATALOG["electric-rhodes"]
        if any(w in text for w in ("wurli", "wurlitzer")):
            return PRESET_CATALOG["wurlitzer"]
        if any(w in text for w in ("felt", "lofi", "dusty", "chill")):
            return PRESET_CATALOG["lofi-felt-piano"]
        if any(w in text for w in ("grand", "dark piano", "cinematic")):
            return PRESET_CATALOG["grand-piano"]
        if any(w in text for w in ("organ",)):
            return PRESET_CATALOG["warm-organ"]
        if any(w in text for w in ("guitar", "acoustic")):
            return PRESET_CATALOG["acoustic-guitar-pluck"]
        if any(w in text for w in ("supersaw", "saw")):
            return PRESET_CATALOG["supersaw-lead"]

    if role == "lead":
        if any(w in text for w in ("violin", "fiddle", "orchestral", "cinematic", "strings")):
            return PRESET_CATALOG["solo-violin"]
        if any(w in text for w in ("bell", "kalimba", "dark", "eerie", "haunting")):
            return PRESET_CATALOG["glass-bell-kalimba"]
        if any(w in text for w in ("guitar", "acoustic")):
            return PRESET_CATALOG["acoustic-guitar-pluck"]
        if any(w in text for w in ("funk", "muted")):
            return PRESET_CATALOG["muted-funk-guitar"]
        if any(w in text for w in ("piano", "keys")):
            return PRESET_CATALOG["grand-piano" if "dark" in text else "bright-pop-piano"]
        if any(w in text for w in ("supersaw", "anthem", "festival")):
            return PRESET_CATALOG["supersaw-lead"]
        if any(w in text for w in ("brass", "horn")):
            return PRESET_CATALOG["cinematic-brass"]

    if role == "pad":
        if any(w in text for w in ("string", "violin", "orchestral", "cinematic")):
            return PRESET_CATALOG["lush-string-ensemble"]
        if any(w in text for w in ("choir", "vocal", "ethereal", "heaven")):
            return PRESET_CATALOG["ethereal-choir-pad"]
        if any(w in text for w in ("dark", "moody", "trap", "drill")):
            return PRESET_CATALOG["dark-atmospheric-pad"]

    palette = GENRE_PRESET_PALETTES.get(g, GENRE_PRESET_PALETTES["trap"])
    choices = palette.get(role) or palette["lead"]
    return PRESET_CATALOG[choices[0]]


def infer_mixer_insert(role: str, part_name: str = "", preset_id: str | None = None) -> int:
    """Assign sensible DAW mixer inserts (1-14), preserving Insert 15 (Reverb) & 16 (Delay)."""
    if role == "drums":
        tok = f"{part_name} {preset_id or ''}".lower()
        if "kick" in tok:
            return 1
        if "snare" in tok or "snr" in tok:
            return 2
        if "clap" in tok or "rim" in tok:
            return 3
        if any(
            w in tok for w in ("riser", "impact", "vinyl", "crackle", "fx", "sweep", "sub-drop")
        ):
            return 10
        return 4
    return {
        "bass": 5,
        "chords": 6,
        "lead": 7,
        "arp": 8,
        "pad": 9,
    }.get(role, 7)


def format_genre_preset_prompt_line(genre: str, roles: list[str], prompt: str = "") -> str:
    """Return a compact single-line preset list scoped ONLY to requested roles & genre."""
    g = normalize_genre(genre, prompt)
    palette = GENRE_PRESET_PALETTES.get(g, GENRE_PRESET_PALETTES["trap"])
    chunks: list[str] = []
    seen_roles: set[str] = set()
    for r in roles:
        if r in seen_roles:
            continue
        seen_roles.add(r)
        ids = palette.get(r)
        if ids:
            chunks.append(f"{r}=[{','.join(ids)}]")
    return "Presets: " + " ".join(chunks)


def format_full_preset_catalog_compact(*, allow_chiptune: bool = False) -> str:
    """Compact grouped catalog of all 50 PR #17 preset IDs (~130 tokens)."""
    by_cat: dict[str, list[str]] = {
        "keys": [],
        "bass": [],
        "strings": [],
        "synths": [],
        "drums": [],
        "fx": [],
    }
    cat_map = {
        "pianos_keys": "keys",
        "bass_808": "bass",
        "strings_orchestral": "strings",
        "synths_guitars": "synths",
        "drums_perc": "drums",
        "fx_textures": "fx",
    }
    for pid, meta in PRESET_CATALOG.items():
        if not allow_chiptune and pid == "chiptune-square":
            continue
        bucket = cat_map.get(meta.category, "synths")
        by_cat[bucket].append(pid)
    return "Catalog(" + " | ".join(f"{k}:{','.join(v)}" for k, v in by_cat.items() if v) + ")"
