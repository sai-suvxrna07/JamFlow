import uuid
from collections.abc import Callable

from fastapi.testclient import TestClient


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_projects_and_me_require_valid_jwt(
    api_client: TestClient,
    jwt_factory: Callable[..., str],
) -> None:
    user_id = uuid.uuid4()

    # Missing token.
    assert api_client.get("/api/projects").status_code == 401
    assert api_client.get("/api/me").status_code == 401

    # Wrong signature.
    bad_sig = jwt_factory(user_id, secret="wrong-secret-key-for-testing-only-32!")
    assert api_client.get("/api/projects", headers=_auth_headers(bad_sig)).status_code == 401

    # Expired token.
    expired = jwt_factory(user_id, exp_offset_seconds=-60)
    assert api_client.get("/api/projects", headers=_auth_headers(expired)).status_code == 401

    # Wrong audience.
    wrong_aud = jwt_factory(user_id, aud="anon")
    assert api_client.get("/api/projects", headers=_auth_headers(wrong_aud)).status_code == 401

    # Non-UUID subject.
    bad_sub = jwt_factory("not-a-uuid")
    assert api_client.get("/api/projects", headers=_auth_headers(bad_sub)).status_code == 401


def test_me_creates_and_returns_profile(
    api_client: TestClient,
    jwt_factory: Callable[..., str],
) -> None:
    user_id = uuid.uuid4()
    token = jwt_factory(user_id, email="producer@example.com")

    response = api_client.get("/api/me", headers=_auth_headers(token))
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user_id)
    assert body["email"] == "producer@example.com"


def test_project_crud_lifecycle_and_validation(
    api_client: TestClient,
    jwt_factory: Callable[..., str],
) -> None:
    user_id = uuid.uuid4()
    headers = _auth_headers(jwt_factory(user_id, email="sai@example.com"))

    # Create.
    create_resp = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "Midnight Groove", "bpm": 118, "key": "D minor", "time_signature": "4/4"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    project_id = created["id"]
    assert created["owner_id"] == str(user_id)
    assert created["title"] == "Midnight Groove"
    assert created["bpm"] == 118
    assert created["key"] == "D minor"
    assert created["time_signature"] == "4/4"

    # List.
    list_resp = api_client.get("/api/projects", headers=headers)
    assert list_resp.status_code == 200
    assert [p["id"] for p in list_resp.json()] == [project_id]

    # Get by ID.
    get_resp = api_client.get(f"/api/projects/{project_id}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["title"] == "Midnight Groove"

    # Patch.
    patch_resp = api_client.patch(
        f"/api/projects/{project_id}",
        headers=headers,
        json={"title": "Midnight Groove v2", "bpm": 124, "time_signature": "6/8"},
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["title"] == "Midnight Groove v2"
    assert updated["bpm"] == 124
    assert updated["key"] == "D minor"
    assert updated["time_signature"] == "6/8"

    # Validation: cannot spoof owner_id, blank title, or invalid bpm.
    spoof_resp = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "Spoof", "owner_id": str(uuid.uuid4())},
    )
    assert spoof_resp.status_code == 422

    bad_bpm = api_client.post(
        "/api/projects",
        headers=headers,
        json={"title": "Too Fast", "bpm": 999},
    )
    assert bad_bpm.status_code == 422

    # Delete.
    delete_resp = api_client.delete(f"/api/projects/{project_id}", headers=headers)
    assert delete_resp.status_code == 204

    assert api_client.get(f"/api/projects/{project_id}", headers=headers).status_code == 404


def test_user_a_cannot_read_or_modify_user_b_project_via_api(
    api_client: TestClient,
    jwt_factory: Callable[..., str],
) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    headers_a = _auth_headers(jwt_factory(user_a, email="a@example.com"))
    headers_b = _auth_headers(jwt_factory(user_b, email="b@example.com"))

    # User B creates a project.
    create_b = api_client.post(
        "/api/projects",
        headers=headers_b,
        json={"title": "User B Secret Track", "bpm": 96, "key": "F# minor"},
    )
    assert create_b.status_code == 201
    b_project_id = create_b.json()["id"]

    # User A lists projects -> does not see User B's project.
    list_a = api_client.get("/api/projects", headers=headers_a)
    assert list_a.status_code == 200
    assert list_a.json() == []

    # User A cannot read User B's project by ID.
    assert api_client.get(f"/api/projects/{b_project_id}", headers=headers_a).status_code == 404

    # User A cannot modify User B's project.
    assert (
        api_client.patch(
            f"/api/projects/{b_project_id}",
            headers=headers_a,
            json={"title": "Stolen by A", "bpm": 140},
        ).status_code
        == 404
    )

    # User A cannot delete User B's project.
    assert api_client.delete(f"/api/projects/{b_project_id}", headers=headers_a).status_code == 404

    # Verify User B's project is completely unchanged.
    verify_b = api_client.get(f"/api/projects/{b_project_id}", headers=headers_b)
    assert verify_b.status_code == 200
    assert verify_b.json()["title"] == "User B Secret Track"
    assert verify_b.json()["bpm"] == 96
