from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _create_project(client: TestClient, token: str, title: str = "Mixer Test") -> str:
    resp = client.post(
        "/api/projects",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": title, "bpm": 124, "key": "A minor", "time_signature": "4/4"},
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def test_mixer_inserts_fx_sends_crud_and_validation(
    api_client: TestClient,
    jwt_factory,
    clean_db: Engine,
) -> None:
    user_id = uuid.uuid4()
    token = jwt_factory(user_id, email="mixer@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    project_id = _create_project(api_client, token)

    payload = {
        "channels": [],
        "patterns": [],
        "mixer_inserts": [
            {
                "insert_index": 0,
                "name": "Master",
                "color": "#f97316",
                "volume": 0.92,
                "pan": 0.0,
                "stereo_width": 1.0,
                "muted": False,
                "solo": False,
                "effects_json": [
                    {
                        "id": "fx-lim-1",
                        "type": "limiter",
                        "enabled": True,
                        "wet": 1.0,
                        "params": {"threshold": -1.0},
                    }
                ],
                "sends_json": [],
            },
            {
                "insert_index": 1,
                "name": "Drums",
                "color": "#2dd4bf",
                "volume": 0.88,
                "pan": -0.05,
                "stereo_width": 1.1,
                "muted": False,
                "solo": False,
                "effects_json": [
                    {
                        "id": "fx-eq-1",
                        "type": "eq3",
                        "enabled": True,
                        "wet": 1.0,
                        "params": {"low": 2.0, "mid": -1.0, "high": 1.5},
                    },
                    {
                        "id": "fx-filt-1",
                        "type": "filter",
                        "enabled": True,
                        "wet": 0.8,
                        "params": {"frequency": 3200, "Q": 1.2, "type": "lowpass"},
                    },
                ],
                "sends_json": [
                    {"target_insert_index": 15, "amount": 0.42, "pre_fader": False},
                ],
            },
            {
                "insert_index": 15,
                "name": "Reverb Send",
                "color": "#a78bfa",
                "volume": 0.75,
                "pan": 0.0,
                "stereo_width": 1.4,
                "muted": False,
                "solo": False,
                "effects_json": [
                    {
                        "id": "fx-rev-1",
                        "type": "reverb",
                        "enabled": True,
                        "wet": 1.0,
                        "params": {"decay": 2.6, "preDelay": 0.02},
                    }
                ],
                "sends_json": [],
            },
        ],
    }

    put_resp = api_client.put(f"/api/projects/{project_id}/daw", headers=headers, json=payload)
    assert put_resp.status_code == 200, put_resp.text
    data = put_resp.json()
    assert len(data["mixer_inserts"]) == 3
    assert [ins["insert_index"] for ins in data["mixer_inserts"]] == [0, 1, 15]
    assert data["mixer_inserts"][1]["effects_json"][0]["type"] == "eq3"
    assert data["mixer_inserts"][1]["sends_json"][0]["target_insert_index"] == 15

    # Reload via GET
    get_resp = api_client.get(f"/api/projects/{project_id}/daw", headers=headers)
    assert get_resp.status_code == 200
    reloaded = get_resp.json()["mixer_inserts"]
    assert len(reloaded) == 3
    assert reloaded[2]["name"] == "Reverb Send"

    # Reject >6 FX slots
    too_many_fx = {
        "channels": [],
        "patterns": [],
        "mixer_inserts": [
            {
                "insert_index": 1,
                "name": "Overloaded",
                "effects_json": [
                    {"id": f"fx-{i}", "type": "eq3", "enabled": True, "wet": 1.0, "params": {}}
                    for i in range(7)
                ],
                "sends_json": [],
            }
        ],
    }
    resp_fx = api_client.put(f"/api/projects/{project_id}/daw", headers=headers, json=too_many_fx)
    assert resp_fx.status_code == 422

    # Reject direct feedback cycle (1 -> 2 -> 1)
    cycle_2 = {
        "channels": [],
        "patterns": [],
        "mixer_inserts": [
            {
                "insert_index": 1,
                "name": "Ins 1",
                "sends_json": [{"target_insert_index": 2, "amount": 0.5, "pre_fader": False}],
            },
            {
                "insert_index": 2,
                "name": "Ins 2",
                "sends_json": [{"target_insert_index": 1, "amount": 0.5, "pre_fader": False}],
            },
        ],
    }
    resp_cycle = api_client.put(f"/api/projects/{project_id}/daw", headers=headers, json=cycle_2)
    assert resp_cycle.status_code == 422
    assert "cycle" in resp_cycle.text.lower()

    # Reject 3-node feedback cycle (1 -> 2 -> 3 -> 1)
    cycle_3 = {
        "channels": [],
        "patterns": [],
        "mixer_inserts": [
            {
                "insert_index": 1,
                "name": "Ins 1",
                "sends_json": [{"target_insert_index": 2, "amount": 0.4, "pre_fader": False}],
            },
            {
                "insert_index": 2,
                "name": "Ins 2",
                "sends_json": [{"target_insert_index": 3, "amount": 0.4, "pre_fader": False}],
            },
            {
                "insert_index": 3,
                "name": "Ins 3",
                "sends_json": [{"target_insert_index": 1, "amount": 0.4, "pre_fader": False}],
            },
        ],
    }
    resp_cycle3 = api_client.put(f"/api/projects/{project_id}/daw", headers=headers, json=cycle_3)
    assert resp_cycle3.status_code == 422

    # Reject self-send (1 -> 1) and Master outgoing send (0 -> 1)
    self_send = {
        "channels": [],
        "patterns": [],
        "mixer_inserts": [
            {
                "insert_index": 1,
                "name": "Ins 1",
                "sends_json": [{"target_insert_index": 1, "amount": 0.5, "pre_fader": False}],
            }
        ],
    }
    assert (
        api_client.put(
            f"/api/projects/{project_id}/daw", headers=headers, json=self_send
        ).status_code
        == 422
    )

    master_send = {
        "channels": [],
        "patterns": [],
        "mixer_inserts": [
            {
                "insert_index": 0,
                "name": "Master",
                "sends_json": [{"target_insert_index": 1, "amount": 0.5, "pre_fader": False}],
            }
        ],
    }
    assert (
        api_client.put(
            f"/api/projects/{project_id}/daw", headers=headers, json=master_send
        ).status_code
        == 422
    )


def test_mixer_inserts_rls_isolation_db_level(
    api_client: TestClient,
    jwt_factory,
    clean_db: Engine,
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    token_a = jwt_factory(user_a, email="mixa@example.com")
    token_b = jwt_factory(user_b, email="mixb@example.com")

    proj_a = _create_project(api_client, token_a, "Mix A")
    proj_b = _create_project(api_client, token_b, "Mix B")

    for tok, pid, name in [(token_a, proj_a, "Insert A"), (token_b, proj_b, "Insert B")]:
        r = api_client.put(
            f"/api/projects/{pid}/daw",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "channels": [],
                "patterns": [],
                "mixer_inserts": [{"insert_index": 1, "name": name}],
            },
        )
        assert r.status_code == 200

    # User B cannot read User A's mixer inserts via API
    r_forbidden = api_client.get(
        f"/api/projects/{proj_a}/daw",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert r_forbidden.status_code == 404

    # DB-level RLS check as authenticated role
    with clean_db.begin() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true)"),
            {"uid": str(user_a)},
        )
        rows = conn.execute(text("SELECT name FROM mixer_inserts")).scalars().all()
        assert rows == ["Insert A"]
