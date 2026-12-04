from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _create_project(api_client: TestClient, headers: dict[str, str], title: str) -> str:
    resp = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": title, "bpm": 124, "key": "A minor", "time_signature": "4/4"},
    )
    assert resp.status_code == 201
    return str(resp.json()["id"])


def test_automation_clips_crud_and_playlist_fk_persistence(
    api_client: TestClient,
    jwt_factory,
) -> None:
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='auto@musico.dev')}"}
    project_id = _create_project(api_client, headers, "Automation Project")

    clip_id = str(uuid.uuid4())
    lane_id = str(uuid.uuid4())
    item_id = str(uuid.uuid4())

    save_resp = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers,
        json={
            "channels": [],
            "patterns": [],
            "automation_clips": [
                {
                    "id": clip_id,
                    "name": "Insert 1 Volume",
                    "target_type": "mixer_insert",
                    "target_id": "1",
                    "param_path": "volume",
                    "min_val": 0.0,
                    "max_val": 1.5,
                    "color": "#fb7185",
                    "points_json": [
                        {"beat": 4.0, "value": 1.0, "curve": "smooth", "tension": 0.25},
                        {"beat": 0.0, "value": 0.1, "curve": "linear", "tension": 0.0},
                        {"beat": 8.0, "value": 0.2, "curve": "linear", "tension": 0.0},
                    ],
                }
            ],
            "playlist_lanes": [
                {
                    "id": lane_id,
                    "name": "Automation 1",
                    "color": "#fb7185",
                    "muted": False,
                    "solo": False,
                    "height_px": 64,
                    "order": 0,
                    "items": [
                        {
                            "id": item_id,
                            "kind": "automation",
                            "name": "Insert 1 Volume",
                            "color": "#fb7185",
                            "start_beat": 0.0,
                            "length_beats": 8.0,
                            "offset_beats": 0.0,
                            "pattern_id": None,
                            "asset_id": None,
                            "automation_clip_id": clip_id,
                            "storage_path": None,
                        }
                    ],
                }
            ],
        },
    )
    assert save_resp.status_code == 200
    body = save_resp.json()
    assert len(body["automation_clips"]) == 1
    saved_clip = body["automation_clips"][0]
    assert saved_clip["id"] == clip_id
    # Points should be sorted ascending by beat
    assert [p["beat"] for p in saved_clip["points_json"]] == [0.0, 4.0, 8.0]
    assert body["playlist_lanes"][0]["items"][0]["automation_clip_id"] == clip_id

    # Reload via GET and verify persistence
    get_resp = api_client.get(f"/api/projects/{project_id}/daw", headers=headers)
    assert get_resp.status_code == 200
    reloaded = get_resp.json()
    assert len(reloaded["automation_clips"]) == 1
    assert reloaded["automation_clips"][0]["name"] == "Insert 1 Volume"

    # Update points in-place
    update_resp = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers,
        json={
            "channels": [],
            "patterns": [],
            "automation_clips": [
                {
                    "id": clip_id,
                    "name": "Insert 1 Volume Fade",
                    "target_type": "mixer_insert",
                    "target_id": "1",
                    "param_path": "volume",
                    "min_val": 0.0,
                    "max_val": 1.5,
                    "color": "#fb7185",
                    "points_json": [
                        {"beat": 0.0, "value": 0.0, "curve": "linear", "tension": 0.0},
                        {"beat": 8.0, "value": 1.2, "curve": "smooth", "tension": -0.3},
                    ],
                }
            ],
            "playlist_lanes": [
                {
                    "id": lane_id,
                    "name": "Automation 1",
                    "color": "#fb7185",
                    "muted": False,
                    "solo": False,
                    "height_px": 64,
                    "order": 0,
                    "items": [
                        {
                            "id": item_id,
                            "kind": "automation",
                            "name": "Insert 1 Volume Fade",
                            "color": "#fb7185",
                            "start_beat": 0.0,
                            "length_beats": 8.0,
                            "offset_beats": 0.0,
                            "pattern_id": None,
                            "asset_id": None,
                            "automation_clip_id": clip_id,
                            "storage_path": None,
                        }
                    ],
                }
            ],
        },
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["automation_clips"][0]["name"] == "Insert 1 Volume Fade"
    assert len(update_resp.json()["automation_clips"][0]["points_json"]) == 2


def test_automation_clips_validation_rejects_out_of_bounds_and_dangling_fk(
    api_client: TestClient,
    jwt_factory,
) -> None:
    user_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {jwt_factory(user_id, email='val@musico.dev')}"}
    project_id = _create_project(api_client, headers, "Validation Project")

    # 1. Value above max_val -> 422
    bad_point = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers,
        json={
            "channels": [],
            "patterns": [],
            "automation_clips": [
                {
                    "name": "Bad Point",
                    "target_type": "mixer_insert",
                    "target_id": "1",
                    "param_path": "volume",
                    "min_val": 0.0,
                    "max_val": 1.0,
                    "points_json": [{"beat": 0.0, "value": 1.5, "curve": "linear"}],
                }
            ],
        },
    )
    assert bad_point.status_code == 422

    # 2. max_val <= min_val -> 422
    bad_bounds = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers,
        json={
            "channels": [],
            "patterns": [],
            "automation_clips": [
                {
                    "name": "Bad Bounds",
                    "target_type": "channel",
                    "target_id": "ch-1",
                    "param_path": "pan",
                    "min_val": 1.0,
                    "max_val": 1.0,
                    "points_json": [],
                }
            ],
        },
    )
    assert bad_bounds.status_code == 422

    # 3. Playlist automation item pointing to non-existent clip -> 400
    dangling = api_client.put(
        f"/api/projects/{project_id}/daw",
        headers=headers,
        json={
            "channels": [],
            "patterns": [],
            "automation_clips": [],
            "playlist_lanes": [
                {
                    "name": "Auto",
                    "items": [
                        {
                            "kind": "automation",
                            "name": "Orphan",
                            "start_beat": 0.0,
                            "length_beats": 4.0,
                            "automation_clip_id": str(uuid.uuid4()),
                        }
                    ],
                }
            ],
        },
    )
    assert dangling.status_code == 400


def test_automation_clips_cascade_delete_and_db_rls_isolation(
    api_client: TestClient,
    db_engine: Engine,
    jwt_factory,
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a, email='auto-a@musico.dev')}"}
    headers_b = {"Authorization": f"Bearer {jwt_factory(user_b, email='auto-b@musico.dev')}"}

    proj_a = _create_project(api_client, headers_a, "User A Auto")
    proj_b = _create_project(api_client, headers_b, "User B Auto")

    clip_a = str(uuid.uuid4())
    clip_b = str(uuid.uuid4())

    for pid, cid, hdrs in ((proj_a, clip_a, headers_a), (proj_b, clip_b, headers_b)):
        res = api_client.put(
            f"/api/projects/{pid}/daw",
            headers=hdrs,
            json={
                "channels": [],
                "patterns": [],
                "automation_clips": [
                    {
                        "id": cid,
                        "name": "Cutoff Sweep",
                        "target_type": "fx_slot",
                        "target_id": "1:fx-filter",
                        "param_path": "frequency",
                        "min_val": 80.0,
                        "max_val": 12000.0,
                        "points_json": [
                            {"beat": 0.0, "value": 400.0, "curve": "smooth"},
                            {"beat": 4.0, "value": 8000.0, "curve": "linear"},
                        ],
                    }
                ],
                "playlist_lanes": [
                    {
                        "name": "Auto Lane",
                        "items": [
                            {
                                "kind": "automation",
                                "name": "Cutoff Sweep",
                                "start_beat": 0.0,
                                "length_beats": 4.0,
                                "automation_clip_id": cid,
                            }
                        ],
                    }
                ],
            },
        )
        assert res.status_code == 200

    # DB-level authenticated RLS isolation: User A only sees clip_a
    with db_engine.connect() as conn:
        conn.execute(text("SET LOCAL ROLE authenticated"))
        conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))
        conn.execute(
            text("SELECT set_config('request.jwt.claim.sub', :uid, true)"),
            {"uid": str(user_a)},
        )
        visible_ids = [str(row) for row in conn.scalars(text("SELECT id FROM automation_clips"))]
        assert visible_ids == [clip_a]

    # Deleting project A cascades automation_clips and playlist_items cleanly
    del_resp = api_client.delete(f"/api/projects/{proj_a}", headers=headers_a)
    assert del_resp.status_code == 204
    with db_engine.connect() as conn:
        remaining = [str(row) for row in conn.scalars(text("SELECT id FROM automation_clips"))]
        assert remaining == [clip_b]
