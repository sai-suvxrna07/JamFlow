import base64
import io
import json
import uuid

import mido
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from musico_api.config import Settings
from musico_api.db import reset_engine
from musico_api.main import create_app
from musico_api.providers.base import ChordRequest, MelodyRequest
from musico_api.providers.chords import Music21ChordProvider, parse_music21_key
from musico_api.providers.melody import MelodyGeneratorService, RuleBasedMockMelodyProvider

VARIED_PROMPTS = [
    ("bright synthwave arpeggio lead", "A minor", 124, 4),
    ("chill lofi Rhodes melody", "F major", 84, 4),
    ("driving techno hook", "D minor", 132, 4),
    ("nostalgic acoustic folk motif", "G major", 104, 4),
    ("playful jazz swing solo", "Bb major", 118, 4),
    ("cinematic ambient strings theme", "E minor", 72, 4),
    ("bouncy funk clavinet riff", "E minor", 110, 4),
    ("dreamy bedroom pop chorus", "D major", 96, 4),
    ("upbeat house piano topline", "C minor", 126, 4),
    ("melancholic piano ballad", "F# minor", 76, 4),
    ("energetic chiptune lead", "C major", 140, 4),
    ("warm neo-soul vocal melody", "Eb major", 88, 4),
    ("dark trap bell pattern", "G minor", 142, 4),
    ("minimalist marimba ostinato", "A major", 116, 4),
    ("uplifting indie guitar riff", "E major", 122, 4),
    ("slow meditative flute phrase", "D minor", 68, 4),
    ("syncopated latin brass line", "G minor", 112, 4),
    ("airy synth pad arpeggio", "Bb major", 92, 4),
    ("punchy bassline groove", "C# minor", 120, 4),
    ("gentle lullaby music box", "C major", 80, 4),
]


class FlakyThenValidMelodyProvider:
    """Mock LLM that emits invalid JSON on attempt 1 and valid JSON on attempt 2."""

    name = "mock-flaky"

    def __init__(self) -> None:
        self.calls: list[str | None] = []

    def generate_raw_json(self, req: MelodyRequest, retry_feedback: str | None = None) -> str:
        self.calls.append(retry_feedback)
        if len(self.calls) == 1:
            return '{"notes": [{"pitch": 200, "start": -1, "duration": 0}]}'
        return json.dumps(
            {
                "notes": [
                    {"pitch": 60, "start": 0.0, "duration": 1.0, "velocity": 0.85},
                    {"pitch": 64, "start": 1.0, "duration": 1.0, "velocity": 0.8},
                    {"pitch": 67, "start": 2.0, "duration": 2.0, "velocity": 0.9},
                ]
            }
        )


def test_20_varied_prompts_produce_valid_midi_above_95_percent() -> None:
    service = MelodyGeneratorService(RuleBasedMockMelodyProvider())
    valid_count = 0

    for prompt, key_name, bpm, bars in VARIED_PROMPTS:
        result = service.generate(MelodyRequest(prompt=prompt, key=key_name, bpm=bpm, bars=bars))
        parsed_mid = mido.MidiFile(file=io.BytesIO(result.midi_bytes))
        note_ons = [
            msg
            for track in parsed_mid.tracks
            for msg in track
            if msg.type == "note_on" and msg.velocity > 0
        ]
        if len(result.notes) >= 4 and len(note_ons) == len(result.notes):
            valid_count += 1

    validity_rate = valid_count / len(VARIED_PROMPTS)
    assert valid_count == 20
    assert validity_rate >= 0.95


def test_melody_service_retries_on_invalid_json_with_feedback() -> None:
    flaky = FlakyThenValidMelodyProvider()
    service = MelodyGeneratorService(flaky, max_retries=2)

    result = service.generate(MelodyRequest(prompt="test retry", key="C major", bpm=120, bars=2))
    assert result.attempts == 2
    assert len(flaky.calls) == 2
    assert flaky.calls[0] is None
    assert flaky.calls[1] is not None and "Invalid note schema" in flaky.calls[1]
    assert [n.pitch for n in result.notes] == [60, 64, 67]


@pytest.mark.parametrize(
    ("key_name", "mood"),
    [
        ("C major", "uplifting"),
        ("G major", "jazzy"),
        ("Bb major", "melancholic"),
        ("Eb major", "ambient"),
        ("D major", "driving"),
        ("A minor", "uplifting"),
        ("D minor", "melancholic"),
        ("F# minor", "jazzy"),
        ("C minor", "driving"),
        ("G minor", "ambient"),
    ],
)
def test_music21_chords_are_diatonic_in_requested_key(key_name: str, mood: str) -> None:
    provider = Music21ChordProvider()
    res = provider.suggest_chords(ChordRequest(key=key_name, mood=mood, bars=4, vary_with_llm=True))

    parsed_key = parse_music21_key(key_name)
    scale_pcs = {p.pitchClass for p in parsed_key.getScale().getPitches()}

    assert len(res.chords) == 4
    assert res.variation_chords is not None and len(res.variation_chords) == 4

    for chord in [*res.chords, *res.variation_chords]:
        assert chord.midi_notes
        for midi_note in chord.midi_notes:
            assert (midi_note % 12) in scale_pcs, (
                f"Chord {chord.symbol} ({chord.roman}) pitch {midi_note} not in {key_name}"
            )


def test_ai_endpoints_and_daily_quota_enforcement_and_rls(
    test_database_url: str,
    clean_db: Engine,
    jwt_factory,
) -> None:
    reset_engine()
    settings = Settings(
        app_env="test",
        database_url=test_database_url,
        db_rls_role="authenticated",
        supabase_jwt_secret="musico-phase1-test-jwt-secret-32bytes!",
        supabase_jwt_audience="authenticated",
        daily_generation_limit=3,
        llm_provider="mock",
    )
    app = create_app(settings=settings)
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='a@example.com')}"}
    headers_b = {"Authorization": f"Bearer {jwt_factory(user_b, email='b@example.com')}"}

    with TestClient(app) as client:
        # Initial quota for User A is 0/3.
        q0 = client.get("/api/ai/quota", headers=headers_a)
        assert q0.status_code == 200
        assert q0.json()["used"] == 0
        assert q0.json()["remaining"] == 3

        # Deterministic music21 chords without vary_with_llm do not consume quota.
        chords_resp = client.post(
            "/api/ai/chords",
            json={"key": "A minor", "mood": "melancholic", "bars": 4, "vary_with_llm": False},
            headers=headers_a,
        )
        assert chords_resp.status_code == 200
        assert len(chords_resp.json()["chords"]) == 4

        # 3 melody generations consume User A's quota (1, 2, 3).
        for i in range(1, 4):
            resp = client.post(
                "/api/ai/melody",
                json={
                    "prompt": f"melody sketch {i}",
                    "key": "C major",
                    "bpm": 120,
                    "bars": 4,
                },
                headers=headers_a,
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["quota"]["used"] == i
            assert body["quota"]["remaining"] == 3 - i
            raw_mid = base64.b64decode(body["midi_base64"])
            assert raw_mid[:4] == b"MThd"

        # 4th generation is blocked by daily quota (HTTP 429).
        blocked = client.post(
            "/api/ai/melody",
            json={"prompt": "over limit", "key": "C major", "bpm": 120, "bars": 4},
            headers=headers_a,
        )
        assert blocked.status_code == 429

        # User B still has full independent quota (0/3 -> 1/3).
        resp_b = client.post(
            "/api/ai/melody",
            json={"prompt": "user b melody", "key": "G major", "bpm": 115, "bars": 4},
            headers=headers_b,
        )
        assert resp_b.status_code == 200
        assert resp_b.json()["quota"]["used"] == 1

    # Verify DB-level RLS isolates usage_quota rows between User A and User B.
    with clean_db.begin() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true)"),
            {"uid": str(user_a)},
        )
        rows = conn.execute(text("SELECT owner_id, generations_used FROM usage_quota")).all()
        assert len(rows) == 1
        assert str(rows[0][0]) == str(user_a)
        assert rows[0][1] == 3

    reset_engine()
