import uuid

import pytest

from musico_worker.main import _owned_storage_path
from musico_worker.observability import public_job_error, redact


def test_owned_storage_path_rejects_foreign_or_traversal_paths() -> None:
    owner = uuid.uuid4()
    assert _owned_storage_path({"storage_path": f"{owner}/uploads/a.wav"}, owner).startswith(
        str(owner)
    )
    for bad in (f"{uuid.uuid4()}/uploads/a.wav", f"{owner}/../x/a.wav", "a.wav"):
        with pytest.raises(PermissionError):
            _owned_storage_path({"storage_path": bad}, owner)


def test_public_job_error_is_redacted_and_truncated() -> None:
    replicate_token = "r8_" + "abcdefghijklmnopqrstuvwxyz"
    exc = RuntimeError(
        f"upstream 401 for https://api.replicate.com/v1/x?token={replicate_token} "
        "Authorization: Bearer secret-token " + "x" * 500
    )
    message = public_job_error(exc)
    assert message.startswith("RuntimeError: ")
    assert replicate_token[:18] not in message
    assert "secret-token" not in message
    assert "api.replicate.com" not in message
    assert len(message) <= 300
    assert "hunter2" not in redact("postgresql://postgres:hunter2@db:5432/postgres")
