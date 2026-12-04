import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def test_daw_channels_and_patterns_crud_roundtrip(
    api_client: TestClient,
    jwt_factory,
) -> None:
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='producer@example.com')}"}

    create_resp = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "Channel Rack Beat", "bpm": 124, "key": "F minor", "time_signature": "4/4"},
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["id"]

    # Fresh project returns empty DAW channels & patterns
    initial = api_client.get(f"/api/projects/{project_id}/daw", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["channels"] == []
    assert initial.json()["patterns"] == []

    kick_id = str(uuid.uuid4())
    synth_id = str(uuid.uuid4())
    pat_id = str(uuid.uuid4())

    payload = {
        "bpm": 128,
        "swing": 0.2,
        "playback_mode": "pat",
        "channels": [
            {
                "id": kick_id,
                "name": "Punch Kick",
                "kind": "sampler",
                "color": "#f97316",
                "instrument_json": {"sampleUrl": "/samples/kick-punch.wav", "rootNote": 60},
                "volume": 0.9,
                "pan": 0.0,
                "muted": False,
                "solo": False,
                "mixer_insert_index": 1,
                "order": 0,
            },
            {
                "id": synth_id,
                "name": "FM Bass",
                "kind": "fm_synth",
                "color": "#38bdf8",
                "instrument_json": {"waveform": "sine", "harmonicity": 2.0, "rootNote": 48},
                "volume": 0.75,
                "pan": -0.15,
                "muted": False,
                "solo": False,
                "mixer_insert_index": 2,
                "order": 1,
            },
        ],
        "patterns": [
            {
                "id": pat_id,
                "name": "Pattern 1",
                "color": "#2dd4bf",
                "length_beats": 4.0,
                "step_count": 16,
                "swing": 0.25,
                "order": 0,
                "channel_data": {
                    kick_id: {
                        "steps": [
                            {"active": i % 4 == 0, "velocity": 0.95, "pitch_offset": 0}
                            for i in range(16)
                        ],
                        "notes": [],
                    },
                    synth_id: {
                        "steps": [
                            {"active": i in (0, 6, 12), "velocity": 0.8, "pitch_offset": 0}
                            for i in range(16)
                        ],
                        "notes": [
                            {"pitch": 41, "start": 0.0, "duration": 0.5, "velocity": 0.85},
                        ],
                    },
                },
            }
        ],
    }

    put_resp = api_client.put(f"/api/projects/{project_id}/daw", headers=headers, json=payload)
    assert put_resp.status_code == 200
    saved = put_resp.json()
    assert saved["project"]["bpm"] == 128
    assert saved["project"]["playback_mode"] == "pat"
    assert len(saved["channels"]) == 2
    assert saved["channels"][0]["id"] == kick_id
    assert saved["channels"][0]["mixer_insert_index"] == 1
    assert saved["channels"][1]["kind"] == "fm_synth"
    assert len(saved["patterns"]) == 1
    assert saved["patterns"][0]["id"] == pat_id
    assert saved["patterns"][0]["swing"] == 0.25
    assert saved["patterns"][0]["channel_data"][kick_id]["steps"][0]["active"] is True
    assert saved["patterns"][0]["channel_data"][kick_id]["steps"][1]["active"] is False

    # Update pattern + drop second channel
    updated_payload = {
        "channels": [
            {
                "id": kick_id,
                "name": "Kick Updated",
                "kind": "sampler",
                "color": "#f97316",
                "instrument_json": {"sampleUrl": "/samples/kick-808.wav", "rootNote": 60},
                "volume": 1.1,
                "pan": 0.1,
                "muted": True,
                "solo": False,
                "mixer_insert_index": 3,
                "order": 0,
            }
        ],
        "patterns": [
            {
                "id": pat_id,
                "name": "Pattern 1 (32)",
                "color": "#2dd4bf",
                "length_beats": 8.0,
                "step_count": 32,
                "swing": 0.1,
                "order": 0,
                "channel_data": {
                    kick_id: {
                        "steps": [
                            {"active": i % 4 == 0, "velocity": 0.9, "pitch_offset": 0}
                            for i in range(32)
                        ],
                        "notes": [],
                    }
                },
            }
        ],
    }
    put_resp2 = api_client.put(
        f"/api/projects/{project_id}/daw", headers=headers, json=updated_payload
    )
    assert put_resp2.status_code == 200
    reloaded = api_client.get(f"/api/projects/{project_id}/daw", headers=headers).json()
    assert len(reloaded["channels"]) == 1
    assert reloaded["channels"][0]["name"] == "Kick Updated"
    assert reloaded["channels"][0]["muted"] is True
    assert reloaded["patterns"][0]["step_count"] == 32
    assert reloaded["patterns"][0]["length_beats"] == 8.0


def test_daw_validation_constraints_and_asset_ownership(
    api_client: TestClient,
    jwt_factory,
    db_engine: Engine,
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='va@example.com')}"}

    project_id = api_client.post(
        "/api/projects",
        headers=headers_a,
        json={"title": "Validation Project", "bpm": 120, "key": "C major", "time_signature": "4/4"},
    ).json()["id"]

    # Invalid step_count (must be 16, 32, or 64)
    bad_steps = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers_a,
        json={
            "channels": [],
            "patterns": [{"name": "Bad Steps", "step_count": 24}],
        },
    )
    assert bad_steps.status_code == 422

    # Invalid volume (> 2.0) and pan (< -1.0) and mixer_insert_index (> 32)
    bad_volume = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers_a,
        json={
            "channels": [{"name": "Too Loud", "kind": "synth", "volume": 2.5}],
            "patterns": [],
        },
    )
    assert bad_volume.status_code == 422

    bad_pan = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers_a,
        json={
            "channels": [{"name": "Bad Pan", "kind": "synth", "pan": -1.5}],
            "patterns": [],
        },
    )
    assert bad_pan.status_code == 422

    bad_insert = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers_a,
        json={
            "channels": [{"name": "Bad Insert", "kind": "synth", "mixer_insert_index": 33}],
            "patterns": [],
        },
    )
    assert bad_insert.status_code == 422

    # Cross-user asset_id must be rejected with 400
    other_asset_id = uuid.uuid4()
    with db_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO assets (
                    id, owner_id, storage_path, type, size_bytes, duration_s, source
                )
                VALUES (:id, :owner_id, :path, 'audio/wav', 1024, 1.0, 'upload')
                """
            ),
            {
                "id": str(other_asset_id),
                "owner_id": str(user_b),
                "path": f"{user_b}/secret.wav",
            },
        )

    hijack_asset = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers_a,
        json={
            "channels": [
                {
                    "name": "Stolen Sample",
                    "kind": "sampler",
                    "asset_id": str(other_asset_id),
                }
            ],
            "patterns": [],
        },
    )
    assert hijack_asset.status_code == 400


def test_daw_channels_and_patterns_rls_isolation_api_and_db(
    api_client: TestClient,
    jwt_factory,
    db_engine: Engine,
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='rls_a@example.com')}"}
    headers_b = {"Authorization": f"Bearer {jwt_factory(user_b, email='rls_b@example.com')}"}

    project_id = api_client.post(
        "/api/projects",
        headers=headers_a,
        json={"title": "Private Rack", "bpm": 120, "key": "C major", "time_signature": "4/4"},
    ).json()["id"]

    channel_id = str(uuid.uuid4())
    pattern_id = str(uuid.uuid4())
    save_resp = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers_a,
        json={
            "channels": [{"id": channel_id, "name": "Secret Kick", "kind": "sampler"}],
            "patterns": [{"id": pattern_id, "name": "Secret Pattern", "step_count": 16}],
        },
    )
    assert save_resp.status_code == 200

    # API-level isolation: User B receives 404
    assert api_client.get(f"/api/projects/{project_id}/daw", headers=headers_b).status_code == 404
    assert (
        api_client.put(
            f"/api/projects/{project_id}/daw",
            headers=headers_b,
            json={"channels": [], "patterns": []},
        ).status_code
        == 404
    )

    # DB-level RLS isolation under role `authenticated`
    with db_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated;"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true);"),
            {"uid": str(user_b)},
        )
        ch_count = conn.execute(
            text("SELECT count(*) FROM channels WHERE id = :cid"), {"cid": channel_id}
        ).scalar_one()
        pat_count = conn.execute(
            text("SELECT count(*) FROM patterns WHERE id = :pid"), {"pid": pattern_id}
        ).scalar_one()
        assert ch_count == 0
        assert pat_count == 0

        # Attempted UPDATE/DELETE by User B affects 0 rows
        upd = conn.execute(
            text("UPDATE channels SET name = 'Pwned' WHERE id = :cid"), {"cid": channel_id}
        )
        assert upd.rowcount == 0
        del_pat = conn.execute(text("DELETE FROM patterns WHERE id = :pid"), {"pid": pattern_id})
        assert del_pat.rowcount == 0

    # Confirm User A still sees intact rows under role `authenticated`
    with db_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated;"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true);"),
            {"uid": str(user_a)},
        )
        owner_ch = conn.execute(
            text("SELECT name FROM channels WHERE id = :cid"), {"cid": channel_id}
        ).scalar_one()
        owner_pat = conn.execute(
            text("SELECT name FROM patterns WHERE id = :pid"), {"pid": pattern_id}
        ).scalar_one()
        assert owner_ch == "Secret Kick"
        assert owner_pat == "Secret Pattern"


def test_list_assets_scoped_to_owner(
    api_client: TestClient,
    jwt_factory,
    db_engine: Engine,
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='la@example.com')}"}
    headers_b = {"Authorization": f"Bearer {jwt_factory(user_b, email='lb@example.com')}"}

    asset_a = uuid.uuid4()
    asset_b = uuid.uuid4()
    with db_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO assets (
                    id, owner_id, storage_path, type, size_bytes, duration_s, source
                )
                VALUES
                  (:id_a, :ua, :path_a, 'audio/wav', 2048, 0.5, 'upload'),
                  (:id_b, :ub, :path_b, 'audio/wav', 2048, 0.5, 'stem')
                """
            ),
            {
                "id_a": str(asset_a),
                "ua": str(user_a),
                "path_a": f"{user_a}/kick.wav",
                "id_b": str(asset_b),
                "ub": str(user_b),
                "path_b": f"{user_b}/snare.wav",
            },
        )

    resp_a = api_client.get("/api/assets", headers=headers_a)
    assert resp_a.status_code == 200
    assert [row["id"] for row in resp_a.json()] == [str(asset_a)]
    assert resp_a.json()[0]["download_url"]

    resp_b = api_client.get("/api/assets", headers=headers_b)
    assert resp_b.status_code == 200
    assert [row["id"] for row in resp_b.json()] == [str(asset_b)]
