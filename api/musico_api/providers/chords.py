from __future__ import annotations

import json
import re
from typing import Any

from music21 import key as m21_key
from music21 import roman as m21_roman

from musico_api.config import Settings
from musico_api.providers.base import ChordItemData, ChordRequest, ChordResult
from musico_api.providers.provider_status import (
    build_gemini_generation_config,
    build_openai_chat_payload,
    build_provider_client,
    extract_gemini_response_text,
    openai_chat_completion_with_fallback,
    read_bounded_json,
)

# Diatonic Roman numeral templates by mode and mood.
MAJOR_PROGRESSIONS: dict[str, tuple[list[str], str]] = {
    "uplifting": (
        ["I", "V", "vi", "IV"],
        "Classic pop I-V-vi-IV progression with strong tonic-dominant lift and warm cadence.",
    ),
    "melancholic": (
        ["vi", "IV", "I", "V"],
        "Relative-minor vi-IV-I-V opening gives bittersweet lift before resolving to the key.",
    ),
    "jazzy": (
        ["ii7", "V7", "Imaj7", "vi7"],
        "Diatonic jazz ii7-V7-Imaj7-vi7 turnaround with smooth voice-leading guide tones.",
    ),
    "driving": (
        ["I", "IV", "V", "IV"],
        "Energetic I-IV-V-IV rock/synth movement emphasizing strong subdominant and dominant push.",
    ),
    "ambient": (
        ["Imaj7", "IVmaj7", "vi7", "IVmaj7"],
        "Open major-seventh voicings Imaj7-IVmaj7-vi7-IVmaj7 for floating harmonic color.",
    ),
}

MINOR_PROGRESSIONS: dict[str, tuple[list[str], str]] = {
    "uplifting": (
        ["i", "VI", "III", "VII"],
        "Anthemic minor i-VI-III-VII balancing minor gravity with major-chord brightness.",
    ),
    "melancholic": (
        ["i", "iv", "VI", "v"],
        "Introspective i-iv-VI-v natural-minor progression staying strictly diatonic.",
    ),
    "jazzy": (
        ["iiø7", "v7", "i7", "VI7"],
        "Smooth minor-jazz iiø7-v7-i7-VI7 cadence built from natural minor seventh chords.",
    ),
    "driving": (
        ["i", "VII", "VI", "VII"],
        "Andalusian-inspired i-VII-VI-VII minor drive ideal for synthwave and electronic grooves.",
    ),
    "ambient": (
        ["i7", "iv7", "VI", "III"],
        "Lush minor-seventh i7-iv7-VI-III progression with gentle modal lift.",
    ),
}

MAJOR_VARIATIONS: dict[str, tuple[list[str], str]] = {
    "uplifting": (["I", "iii", "vi", "IV"], "Swaps V for iii to soften the transition into vi."),
    "melancholic": (
        ["vi", "iii", "IV", "I"],
        "Introduces mediant iii for a nostalgic descending bass contour.",
    ),
    "jazzy": (
        ["Imaj7", "vi7", "ii7", "V7"],
        "Reorders into a classic rhythm-changes Imaj7-vi7-ii7-V7 turnaround.",
    ),
    "driving": (
        ["I", "V", "IV", "V"],
        "Doubles dominant V tension for stronger forward momentum.",
    ),
    "ambient": (
        ["IVmaj7", "Imaj7", "ii7", "Imaj7"],
        "Opens on the IVmaj7 lydian shimmer before settling on tonic Imaj7.",
    ),
}

MINOR_VARIATIONS: dict[str, tuple[list[str], str]] = {
    "uplifting": (
        ["VI", "VII", "i", "III"],
        "Starts on VI-VII for an anthemic climb into the tonic minor chord.",
    ),
    "melancholic": (
        ["i", "VI", "iv", "v"],
        "Delays the subdominant iv after VI for deeper emotional pull.",
    ),
    "jazzy": (
        ["i7", "iv7", "iiø7", "v7"],
        "Builds gradually from tonic i7 through iv7 into the iiø7-v7 turnaround.",
    ),
    "driving": (
        ["i", "III", "VII", "iv"],
        "Alternates relative-major brightness with punchy subdominant iv resolution.",
    ),
    "ambient": (
        ["VI", "i7", "III", "VII"],
        "Floats on VI before touching tonic i7 for a wide cinematic bed.",
    ),
}


def parse_music21_key(key_str: str) -> m21_key.Key:
    """Parse user key strings like 'Bb major', 'F# minor', 'C minor', 'D' into a music21 Key."""
    cleaned = key_str.strip()
    match = re.match(r"^([A-Ga-g])([#b]?)\s*(major|minor|maj|min|m)?$", cleaned, re.IGNORECASE)
    if not match:
        raise ValueError(f"Unsupported key signature: {key_str!r}")

    letter = match.group(1).upper()
    accidental = match.group(2)
    raw_mode = (match.group(3) or "major").lower()
    mode = "minor" if raw_mode in ("minor", "min", "m") else "major"
    m21_tonic = f"{letter}{'-' if accidental == 'b' else accidental}"
    return m21_key.Key(m21_tonic, mode)


def _format_chord_symbol(rn: m21_roman.RomanNumeral) -> str:
    root = rn.root().name.replace("-", "b")
    quality = rn.quality
    is_seventh = len(rn.pitches) >= 4
    if quality == "minor":
        suffix = "m7" if is_seventh else "m"
    elif quality == "diminished":
        suffix = "m7b5" if is_seventh else "dim"
    elif quality == "half-diminished":
        suffix = "m7b5"
    elif quality == "augmented":
        suffix = "aug"
    else:
        if is_seventh and rn.figure.endswith("7") and "maj7" not in rn.figure.lower():
            suffix = "7"
        elif is_seventh:
            suffix = "maj7"
        else:
            suffix = ""
    return f"{root}{suffix}"


def _build_chord_items(
    k: m21_key.Key,
    numerals: list[str],
    bars: int,
) -> list[ChordItemData]:
    beats_per_bar = 4.0
    total_beats = max(4.0, bars * beats_per_bar)
    chord_duration = total_beats / len(numerals)

    items: list[ChordItemData] = []
    for idx, numeral in enumerate(numerals):
        rn = m21_roman.RomanNumeral(numeral, k)
        # Keep voicings in comfortable keyboard middle register (C3=48 .. B4=71).
        midi_notes: list[int] = []
        for p in rn.pitches:
            midi_val = int(p.midi)
            while midi_val < 48:
                midi_val += 12
            while midi_val > 72:
                midi_val -= 12
            midi_notes.append(midi_val)
        midi_notes = sorted(set(midi_notes))
        pitch_classes = [p.name.replace("-", "b") for p in rn.pitches]

        items.append(
            ChordItemData(
                roman=numeral,
                symbol=_format_chord_symbol(rn),
                pitch_classes=pitch_classes,
                midi_notes=midi_notes,
                start_beat=round(idx * chord_duration, 4),
                duration_beats=round(chord_duration, 4),
            )
        )
    return items


class Music21ChordProvider:
    """Deterministic rule-based chord progression suggester powered by music21."""

    name = "music21"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    def suggest_chords(self, req: ChordRequest) -> ChordResult:
        parsed_key = parse_music21_key(req.key)
        canonical_key = f"{parsed_key.tonic.name.replace('-', 'b')} {parsed_key.mode}"
        mood = req.mood.strip().lower() or "uplifting"

        table = MINOR_PROGRESSIONS if parsed_key.mode == "minor" else MAJOR_PROGRESSIONS
        if mood not in table:
            mood = "uplifting"

        numerals, explanation = table[mood]
        chords = _build_chord_items(parsed_key, numerals, req.bars)

        variation_chords: list[ChordItemData] | None = None
        variation_explanation: str | None = None
        llm_used = False

        if req.vary_with_llm:
            llm_result = self._try_llm_variation(
                canonical_key, mood, numerals, parsed_key, req.bars
            )
            if llm_result is not None:
                variation_chords, variation_explanation = llm_result
                llm_used = True
            else:
                var_table = MINOR_VARIATIONS if parsed_key.mode == "minor" else MAJOR_VARIATIONS
                var_numerals, var_note = var_table[mood]
                variation_chords = _build_chord_items(parsed_key, var_numerals, req.bars)
                variation_explanation = (
                    f"{var_note} (Rule-based music21 variation; configure OPENAI_API_KEY "
                    "or GEMINI_API_KEY for LLM explanations.)"
                )

        return ChordResult(
            key=canonical_key,
            mood=mood,
            chords=chords,
            explanation=explanation,
            variation_chords=variation_chords,
            variation_explanation=variation_explanation,
            provider="music21+llm" if llm_used else "music21",
            llm_used=llm_used,
        )

    def _try_llm_variation(
        self,
        canonical_key: str,
        mood: str,
        base_numerals: list[str],
        parsed_key: m21_key.Key,
        bars: int,
    ) -> tuple[list[ChordItemData], str] | None:
        cfg = self.settings
        if cfg is None or cfg.llm_provider == "mock":
            return None

        prompt = (
            f"Given the chord progression {base_numerals} in {canonical_key} for a '{mood}' mood, "
            "return strict JSON with keys 'numerals' (array of 4 diatonic Roman numerals in key) "
            "and 'explanation' (1-2 concise sentences). Stay diatonic, voice-lead smoothly, "
            "and avoid repeating the exact input numerals."
        )

        raw_text: str | None = None
        mode = cfg.llm_provider.strip().lower()
        # OpenAI first, Gemini only if OpenAI is unavailable/fails (never parallel).
        if cfg.openai_api_key and mode in ("auto", "openai"):
            raw_text = _call_openai_json(prompt, cfg)
        if raw_text is None and cfg.gemini_api_key and mode in ("auto", "gemini"):
            raw_text = _call_gemini_json(prompt, cfg)

        if not raw_text:
            return None

        try:
            data: dict[str, Any] = json.loads(raw_text)
            numerals = data.get("numerals")
            explanation = str(data.get("explanation") or "").strip()
            if not isinstance(numerals, list) or not (2 <= len(numerals) <= 8):
                return None
            cleaned_numerals = [str(n).strip() for n in numerals if str(n).strip()]
            built = _build_chord_items(parsed_key, cleaned_numerals, bars)
            return built, explanation or "LLM harmonic variation."
        except Exception:
            return None


def _call_openai_json(prompt: str, cfg: Settings) -> str | None:
    if not cfg.openai_api_key:
        return None
    try:
        with build_provider_client(cfg.openai_llm_timeout_s, max_timeout_s=45.0) as client:

            def _payload(model: str) -> dict:
                return build_openai_chat_payload(
                    model,
                    messages=[
                        {
                            "role": "system",
                            "content": "Music theory assistant. Output strict valid JSON only.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=256,
                    temperature=0.6,
                    response_format={"type": "json_object"},
                )

            resp, _model_used, _used_fallback = openai_chat_completion_with_fallback(
                client,
                api_key=cfg.openai_api_key,
                primary_model=cfg.openai_model,
                make_payload=_payload,
                fallback_model=cfg.openai_fallback_model,
                org_id=cfg.openai_org_id,
                project_id=cfg.openai_project_id,
                timeout_retries=1,
                primary_read_timeout_s=cfg.openai_llm_timeout_s,
                fallback_read_timeout_s=min(15.0, cfg.openai_llm_timeout_s),
            )
            data = read_bounded_json(resp)
            return str(data["choices"][0]["message"]["content"])
    except Exception:
        return None


def _call_gemini_json(prompt: str, cfg: Settings) -> str | None:
    try:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{cfg.gemini_model}:generateContent"
        )
        with build_provider_client(cfg.external_request_timeout_s) as client:
            resp = client.post(
                url,
                params={"key": cfg.gemini_api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": build_gemini_generation_config(
                        cfg.gemini_model,
                        max_output_tokens=256,
                        temperature=0.6,
                        response_mime_type="application/json",
                    ),
                },
            )
            resp.raise_for_status()
            data = read_bounded_json(resp)
            return extract_gemini_response_text(data, require_complete=True)
    except Exception:
        return None
