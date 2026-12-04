import json
import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import ProgrammingError


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _as_authenticated_user(conn: Connection, user_id: uuid.UUID) -> None:
    sub = str(user_id)
    claims = json.dumps({"sub": sub, "role": "authenticated"})
    conn.execute(
        text(
            "SELECT set_config('request.jwt.claim.sub', :sub, true), "
            "set_config('request.jwt.claims', :claims, true)"
        ),
        {"sub": sub, "claims": claims},
    )
    conn.execute(text("SET LOCAL ROLE authenticated"))
    conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))


def test_saved_timeline_reloads_identically(
    api_client: TestClient,
    jwt_factory: Callable[..., str],
) -> None:
    user_id = uuid.uuid4()
    headers = _auth_headers(jwt_factory(user_id, email="producer@example.com"))

    created = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "Sync Studio Test", "bpm": 120, "key": "C major", "time_signature": "4/4"},
    )
    assert created.status_code == 201
    project_id = created.json()["id"]

    timeline_payload = {
        "bpm": 124,
        "key": "A minor",
        "time_signature": "4/4",
        "tracks": [
            {
                "kind": "midi",
                "name": "Lead Synth",
                "gain": 0.85,
                "muted": False,
                "solo": True,
                "order": 0,
                "clips": [
                    {
                        "name": "Melody A",
                        "start_beat": 0.0,
                        "length_beats": 16.0,
                        "midi_json": [
                            {"pitch": 69, "start": 0.0, "duration": 1.0, "velocity": 0.85},
                            {"pitch": 72, "start": 1.0, "duration": 0.5, "velocity": 0.75},
                            {"pitch": 76, "start": 2.0, "duration": 2.0, "velocity": 0.9},
                        ],
                    }
                ],
            },
            {
                "kind": "midi",
                "name": "Bassline",
                "gain": 1.15,
                "muted": True,
                "solo": False,
                "order": 1,
                "clips": [
                    {
                        "name": "Bass Groove",
                        "start_beat": 4.0,
                        "length_beats": 8.0,
                        "midi_json": [
                            {"pitch": 45, "start": 0.0, "duration": 2.0, "velocity": 0.95},
                            {"pitch": 48, "start": 2.0, "duration": 2.0, "velocity": 0.9},
                        ],
                    }
                ],
            },
            {
                "kind": "audio",
                "name": "Drum Loop",
                "gain": 0.9,
                "muted": False,
                "solo": False,
                "order": 2,
                "clips": [
                    {
                        "name": "Breakbeat 60s",
                        "start_beat": 0.0,
                        "length_beats": 120.0,
                        "storage_path": "uploads/demo-drums.wav",
                    }
                ],
            },
        ],
    }

    saved_resp = api_client.put(
        f"/api/projects/{project_id}/timeline",
        headers=headers,
        json=timeline_payload,
    )
    assert saved_resp.status_code == 200
    saved = saved_resp.json()

    reloaded_resp = api_client.get(f"/api/projects/{project_id}/timeline", headers=headers)
    assert reloaded_resp.status_code == 200
    reloaded = reloaded_resp.json()

    # Exact reload parity across project metadata, tracks, mixer state, clips, and MIDI notes.
    assert reloaded == saved
    assert reloaded["project"]["bpm"] == 124
    assert reloaded["project"]["key"] == "A minor"
    assert len(reloaded["tracks"]) == 3
    assert [t["name"] for t in reloaded["tracks"]] == ["Lead Synth", "Bassline", "Drum Loop"]
    assert reloaded["tracks"][0]["solo"] is True
    assert reloaded["tracks"][1]["muted"] is True
    assert (
        reloaded["tracks"][0]["clips"][0]["midi_json"]
        == (timeline_payload["tracks"][0]["clips"][0]["midi_json"])
    )
    assert reloaded["tracks"][2]["clips"][0]["storage_path"] == "uploads/demo-drums.wav"


def test_timeline_and_rls_isolate_tracks_and_clips_across_users(
    api_client: TestClient,
    clean_db: Engine,
    jwt_factory: Callable[..., str],
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = _auth_headers(jwt_factory(user_a, email="a@example.com"))
    headers_b = _auth_headers(jwt_factory(user_b, email="b@example.com"))

    proj = api_client.post(
        "/api/projects",
        headers=headers_a,
        json={"title": "Private Arrangement"},
    ).json()
    project_id = proj["id"]

    saved = api_client.put(
        f"/api/projects/{project_id}/timeline",
        headers=headers_a,
        json={
            "tracks": [
                {
                    "kind": "midi",
                    "name": "Keys",
                    "clips": [
                        {
                            "name": "Intro",
                            "start_beat": 0.0,
                            "length_beats": 4.0,
                            "midi_json": [
                                {"pitch": 60, "start": 0.0, "duration": 1.0, "velocity": 0.8}
                            ],
                        }
                    ],
                }
            ]
        },
    ).json()
    track_id = saved["tracks"][0]["id"]

    # API isolation.
    assert (
        api_client.get(f"/api/projects/{project_id}/timeline", headers=headers_b).status_code == 404
    )
    assert (
        api_client.put(
            f"/api/projects/{project_id}/timeline",
            headers=headers_b,
            json={"tracks": []},
        ).status_code
        == 404
    )

    # DB-level RLS isolation on tracks and clips.
    with clean_db.begin() as conn:
        _as_authenticated_user(conn, user_b)
        assert conn.scalars(text("SELECT id FROM tracks")).all() == []
        assert conn.scalars(text("SELECT id FROM clips")).all() == []

    with pytest.raises(ProgrammingError):
        with clean_db.begin() as conn:
            _as_authenticated_user(conn, user_b)
            conn.execute(
                text("INSERT INTO tracks (project_id, kind, name) VALUES (:pid, 'midi', 'Hack')"),
                {"pid": project_id},
            )

    with pytest.raises(ProgrammingError):
        with clean_db.begin() as conn:
            _as_authenticated_user(conn, user_b)
            conn.execute(
                text("INSERT INTO clips (track_id, name) VALUES (:tid, 'Hack Clip')"),
                {"tid": track_id},
            )
