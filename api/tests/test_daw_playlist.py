import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def test_playlist_lanes_and_items_crud_and_constraints(
    api_client: TestClient,
    jwt_factory,
) -> None:
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='arrange@example.com')}"}

    project_id = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "Song Arrangement", "bpm": 124, "key": "D minor", "time_signature": "4/4"},
    ).json()["id"]

    ch_id = str(uuid.uuid4())
    pat_id = str(uuid.uuid4())
    lane_id = str(uuid.uuid4())
    item1_id = str(uuid.uuid4())
    item2_id = str(uuid.uuid4())

    payload = {
        "playback_mode": "song",
        "channels": [{"id": ch_id, "name": "Lead Synth", "kind": "synth", "order": 0}],
        "patterns": [
            {
                "id": pat_id,
                "name": "Pattern 1",
                "length_beats": 4.0,
                "step_count": 16,
                "order": 0,
                "channel_data": {
                    ch_id: {
                        "steps": [],
                        "notes": [
                            {"pitch": 62, "start": 0.0, "duration": 1.0, "velocity": 0.85},
                            {"pitch": 65, "start": 1.0, "duration": 1.0, "velocity": 0.85},
                        ],
                    }
                },
            }
        ],
        "playlist_lanes": [
            {
                "id": lane_id,
                "name": "Track 1",
                "color": "#2dd4bf",
                "order": 0,
                "items": [
                    {
                        "id": item1_id,
                        "kind": "pattern",
                        "name": "Pattern 1",
                        "color": "#2dd4bf",
                        "start_beat": 0.0,
                        "length_beats": 4.0,
                        "offset_beats": 0.0,
                        "pattern_id": pat_id,
                    },
                    {
                        "id": item2_id,
                        "kind": "pattern",
                        "name": "Pattern 1",
                        "color": "#2dd4bf",
                        "start_beat": 4.0,
                        "length_beats": 4.0,
                        "offset_beats": 0.0,
                        "pattern_id": pat_id,
                    },
                ],
            },
            {
                "name": "Audio Vocals",
                "color": "#f97316",
                "order": 1,
                "items": [
                    {
                        "kind": "audio",
                        "name": "Vocal Hook",
                        "color": "#f97316",
                        "start_beat": 8.0,
                        "length_beats": 8.0,
                        "storage_path": "/samples/pluck-c4.wav",
                    }
                ],
            },
        ],
    }

    resp = api_client.put(f"/api/projects/{project_id}/daw", headers=headers, json=payload)
    assert resp.status_code == 200
    saved = resp.json()
    assert len(saved["playlist_lanes"]) == 2
    assert len(saved["playlist_lanes"][0]["items"]) == 2
    assert saved["playlist_lanes"][0]["items"][1]["start_beat"] == 4.0
    assert saved["playlist_lanes"][1]["items"][0]["kind"] == "audio"

    # Pattern item without pattern_id is rejected with 422
    bad_pat_ref = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers,
        json={
            "channels": [],
            "patterns": [],
            "playlist_lanes": [
                {
                    "name": "Lane 1",
                    "items": [
                        {
                            "kind": "pattern",
                            "name": "Missing Pattern",
                            "start_beat": 0.0,
                            "length_beats": 4.0,
                        }
                    ],
                }
            ],
        },
    )
    assert bad_pat_ref.status_code == 422

    # Pattern item referencing unknown pattern_id is rejected with 400
    missing_pat = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers,
        json={
            "channels": [],
            "patterns": [],
            "playlist_lanes": [
                {
                    "name": "Lane 1",
                    "items": [
                        {
                            "kind": "pattern",
                            "name": "Ghost Pattern",
                            "start_beat": 0.0,
                            "length_beats": 4.0,
                            "pattern_id": str(uuid.uuid4()),
                        }
                    ],
                }
            ],
        },
    )
    assert missing_pat.status_code == 400


def test_legacy_timeline_project_upgrades_into_daw_on_get(
    api_client: TestClient,
    jwt_factory,
) -> None:
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='legacy@example.com')}"}

    project_id = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "Legacy MVP Song", "bpm": 118, "key": "C major", "time_signature": "4/4"},
    ).json()["id"]

    # Save legacy Phase 2 tracks & clips via /timeline
    tl_resp = api_client.put(
        f"/api/projects/{project_id}/timeline",
        headers=headers,
        json={
            "tracks": [
                {
                    "kind": "midi",
                    "name": "Legacy Keys",
                    "gain": 0.9,
                    "muted": False,
                    "solo": False,
                    "order": 0,
                    "clips": [
                        {
                            "name": "Intro Chords",
                            "start_beat": 0.0,
                            "length_beats": 4.0,
                            "midi_json": [
                                {"pitch": 60, "start": 0.0, "duration": 2.0, "velocity": 0.8},
                                {"pitch": 64, "start": 0.0, "duration": 2.0, "velocity": 0.8},
                            ],
                            "storage_path": None,
                        }
                    ],
                },
                {
                    "kind": "audio",
                    "name": "Legacy Stem",
                    "gain": 1.0,
                    "muted": False,
                    "solo": False,
                    "order": 1,
                    "clips": [
                        {
                            "name": "Drums Stem",
                            "start_beat": 4.0,
                            "length_beats": 8.0,
                            "midi_json": None,
                            "storage_path": "stems/drums.wav",
                        }
                    ],
                },
            ]
        },
    )
    assert tl_resp.status_code == 200

    # Opening in DAW upgrades non-destructively into channels, patterns, and playlist lanes
    daw_resp = api_client.get(f"/api/projects/{project_id}/daw", headers=headers)
    assert daw_resp.status_code == 200
    daw = daw_resp.json()
    assert len(daw["channels"]) == 1
    assert daw["channels"][0]["name"] == "Legacy Keys"
    assert len(daw["patterns"]) == 1
    assert daw["patterns"][0]["name"] == "Intro Chords"
    ch_id = daw["channels"][0]["id"]
    assert len(daw["patterns"][0]["channel_data"][ch_id]["notes"]) == 2
    assert len(daw["playlist_lanes"]) == 2
    assert daw["playlist_lanes"][0]["items"][0]["kind"] == "pattern"
    assert daw["playlist_lanes"][0]["items"][0]["pattern_id"] == daw["patterns"][0]["id"]
    assert daw["playlist_lanes"][1]["items"][0]["kind"] == "audio"
    assert daw["playlist_lanes"][1]["items"][0]["storage_path"] == "stems/drums.wav"


def test_playlist_lanes_and_items_rls_isolation_db_level(
    api_client: TestClient,
    jwt_factory,
    db_engine: Engine,
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='pl_a@example.com')}"}

    project_id = api_client.post(
        "/api/projects",
        headers=headers_a,
        json={"title": "Private Playlist", "bpm": 120, "key": "C major", "time_signature": "4/4"},
    ).json()["id"]

    pat_id = str(uuid.uuid4())
    lane_id = str(uuid.uuid4())
    item_id = str(uuid.uuid4())
    save_resp = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers_a,
        json={
            "channels": [],
            "patterns": [{"id": pat_id, "name": "Secret Pat", "step_count": 16}],
            "playlist_lanes": [
                {
                    "id": lane_id,
                    "name": "Secret Lane",
                    "items": [
                        {
                            "id": item_id,
                            "kind": "pattern",
                            "name": "Secret Pat",
                            "start_beat": 0.0,
                            "length_beats": 4.0,
                            "pattern_id": pat_id,
                        }
                    ],
                }
            ],
        },
    )
    assert save_resp.status_code == 200

    with db_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated;"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true);"),
            {"uid": str(user_b)},
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM playlist_lanes WHERE id = :lid"), {"lid": lane_id}
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM playlist_items WHERE id = :iid"), {"iid": item_id}
            ).scalar_one()
            == 0
        )

    with db_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated;"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true);"),
            {"uid": str(user_a)},
        )
        assert (
            conn.execute(
                text("SELECT name FROM playlist_lanes WHERE id = :lid"), {"lid": lane_id}
            ).scalar_one()
            == "Secret Lane"
        )
        assert (
            conn.execute(
                text("SELECT name FROM playlist_items WHERE id = :iid"), {"iid": item_id}
            ).scalar_one()
            == "Secret Pat"
        )
