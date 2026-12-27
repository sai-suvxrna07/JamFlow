"""Fail-closed auth for the legacy JamFlow prototype API."""

from __future__ import annotations

import hmac
import os

from fastapi import Header, HTTPException, status


def require_legacy_api_token(authorization: str | None = Header(default=None)) -> None:
    expected = (os.environ.get("LEGACY_API_TOKEN") or "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Legacy API authentication is not configured.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    provided = authorization.split(" ", 1)[1].strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
