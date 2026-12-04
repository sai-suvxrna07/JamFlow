import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import ProgrammingError


def _as_authenticated_user(conn: Connection, user_id: uuid.UUID | None) -> None:
    sub = "" if user_id is None else str(user_id)
    claims = "{}" if user_id is None else json.dumps({"sub": sub, "role": "authenticated"})
    conn.execute(
        text(
            "SELECT set_config('request.jwt.claim.sub', :sub, true), "
            "set_config('request.jwt.claims', :claims, true)"
        ),
        {"sub": sub, "claims": claims},
    )
    conn.execute(text("SET LOCAL ROLE authenticated"))
    conn.execute(text("SELECT set_config('musico.via_api', 'on', true)"))


def test_rls_isolates_projects_between_users(clean_db: Engine) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()

    # User A creates a project under the non-superuser `authenticated` role.
    with clean_db.begin() as conn:
        _as_authenticated_user(conn, user_a)
        project_id = conn.scalar(
            text(
                "INSERT INTO projects (owner_id, title, bpm, key, time_signature) "
                "VALUES (:owner_id, :title, 128, 'A minor', '4/4') RETURNING id"
            ),
            {"owner_id": user_a, "title": "User A Sketch"},
        )
        assert project_id is not None

        visible_to_a = conn.scalars(text("SELECT id FROM projects")).all()
        assert visible_to_a == [project_id]

    # User B cannot read, update, or delete User A's project at the DB level.
    with clean_db.begin() as conn:
        _as_authenticated_user(conn, user_b)

        assert conn.scalars(text("SELECT id FROM projects")).all() == []

        update_result = conn.execute(
            text("UPDATE projects SET title = 'Tampered by B' WHERE id = :id"),
            {"id": project_id},
        )
        assert update_result.rowcount == 0

        delete_result = conn.execute(
            text("DELETE FROM projects WHERE id = :id"),
            {"id": project_id},
        )
        assert delete_result.rowcount == 0

    # User B cannot insert a project claiming owner_id = User A (RLS WITH CHECK).
    with pytest.raises(ProgrammingError):
        with clean_db.begin() as conn:
            _as_authenticated_user(conn, user_b)
            conn.execute(
                text(
                    "INSERT INTO projects (owner_id, title) VALUES (:owner_id, 'Spoofed Project')"
                ),
                {"owner_id": user_a},
            )

    # Missing JWT subject (auth.uid() IS NULL) cannot read or insert.
    with clean_db.begin() as conn:
        _as_authenticated_user(conn, None)
        assert conn.scalars(text("SELECT id FROM projects")).all() == []

    with pytest.raises(ProgrammingError):
        with clean_db.begin() as conn:
            _as_authenticated_user(conn, None)
            conn.execute(
                text("INSERT INTO projects (owner_id, title) VALUES (:owner_id, 'Anon')"),
                {"owner_id": user_a},
            )

    # Confirm User A's project remained completely intact.
    with clean_db.begin() as conn:
        _as_authenticated_user(conn, user_a)
        title = conn.scalar(
            text("SELECT title FROM projects WHERE id = :id"),
            {"id": project_id},
        )
        assert title == "User A Sketch"


def test_rls_isolates_profiles_between_users(clean_db: Engine) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()

    with clean_db.begin() as conn:
        _as_authenticated_user(conn, user_a)
        conn.execute(
            text("INSERT INTO profiles (id, email, display_name) VALUES (:id, :email, :name)"),
            {"id": user_a, "email": "a@example.com", "name": "Alice"},
        )

    with clean_db.begin() as conn:
        _as_authenticated_user(conn, user_b)
        assert conn.scalars(text("SELECT id FROM profiles")).all() == []

        update_res = conn.execute(
            text("UPDATE profiles SET display_name = 'Hacked' WHERE id = :id"),
            {"id": user_a},
        )
        assert update_res.rowcount == 0

    with pytest.raises(ProgrammingError):
        with clean_db.begin() as conn:
            _as_authenticated_user(conn, user_b)
            conn.execute(
                text("INSERT INTO profiles (id, email) VALUES (:id, 'spoof@example.com')"),
                {"id": user_a},
            )
