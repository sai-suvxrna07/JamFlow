import uuid

from fastapi.testclient import TestClient


def test_workspace_json_swing_and_playback_mode_persist_and_enforce_rls(
    api_client: TestClient,
    jwt_factory,
) -> None:
    user_a_id = uuid.uuid4()
    user_b_id = uuid.uuid4()
    headers_a = {"Authorization": f"Bearer {jwt_factory(user_a_id, email='a@example.com')}"}
    headers_b = {"Authorization": f"Bearer {jwt_factory(user_b_id, email='b@example.com')}"}

    create_resp = api_client.post(
        "/api/projects",
        headers=headers_a,
        json={"title": "DAW Layout Test", "bpm": 128, "key": "A minor", "time_signature": "4/4"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    project_id = created["id"]
    assert created["workspace_json"] is None
    assert created["swing"] == 0.0
    assert created["playback_mode"] == "song"

    workspace_payload = {
        "preset": "beatMaker",
        "leftDrawerOpen": True,
        "leftDrawerWidth": 260,
        "splitRatio": 58,
        "rightSplitRatio": 66,
        "visiblePanels": {
            "browser": True,
            "playlist": True,
            "channelRack": True,
            "pianoRoll": True,
            "mixer": False,
            "aiStudio": True,
        },
    }

    # Save workspace layout via timeline PUT
    put_resp = api_client.put(
        f"/api/projects/{project_id}/timeline",
        headers=headers_a,
        json={
            "workspace_json": workspace_payload,
            "swing": 0.25,
            "playback_mode": "pat",
            "tracks": [],
        },
    )
    assert put_resp.status_code == 200
    saved_project = put_resp.json()["project"]
    assert saved_project["workspace_json"] == workspace_payload
    assert saved_project["swing"] == 0.25
    assert saved_project["playback_mode"] == "pat"

    # Reload via GET /timeline and GET /projects/{id}
    get_tl = api_client.get(f"/api/projects/{project_id}/timeline", headers=headers_a)
    assert get_tl.status_code == 200
    assert get_tl.json()["project"]["workspace_json"] == workspace_payload
    assert get_tl.json()["project"]["playback_mode"] == "pat"

    # PATCH validation rejects invalid playback_mode and out-of-range swing
    bad_swing = api_client.patch(
        f"/api/projects/{project_id}",
        headers=headers_a,
        json={"swing": 1.5},
    )
    assert bad_swing.status_code == 422

    bad_mode = api_client.patch(
        f"/api/projects/{project_id}",
        headers=headers_a,
        json={"playback_mode": "invalid"},
    )
    assert bad_mode.status_code == 422

    # User B cannot read or overwrite User A's workspace_json (API + RLS)
    b_get = api_client.get(f"/api/projects/{project_id}", headers=headers_b)
    assert b_get.status_code == 404
    b_patch = api_client.patch(
        f"/api/projects/{project_id}",
        headers=headers_b,
        json={"workspace_json": {"preset": "hijacked"}},
    )
    assert b_patch.status_code == 404
