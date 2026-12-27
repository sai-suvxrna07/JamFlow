from __future__ import annotations

import time
import uuid
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from musico_api.auth import (
    GUEST_AUDIENCE,
    GUEST_ISSUER,
    get_app_settings,
    resolved_auth_mode,
)
from musico_api.config import Settings
from musico_api.identity import identity_user_from_request

router = APIRouter(prefix="/session", tags=["session"])


class SessionResponse(BaseModel):
    mode: str
    authenticated: bool
    user_id: str | None = None
    email: str | None = None
    access_token: str | None = None
    product: str = "Musicly"


def _mint_guest_token(settings: Settings, user_id: uuid.UUID) -> str:
    secret = settings.guest_jwt_secret
    if not secret:
        raise RuntimeError("Guest JWT secret is not configured.")
    now = int(time.time())
    payload = {
        "sub": str(user_id),
        "email": "guest@musicly.local",
        "role": "authenticated",
        "aud": GUEST_AUDIENCE,
        "iss": GUEST_ISSUER,
        "iat": now,
        "exp": now + 60 * 60 * 24 * 14,
    }
    return jwt.encode(payload, secret, algorithm="HS256")


@router.get("", response_model=SessionResponse)
def read_session(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SessionResponse:
    mode = resolved_auth_mode(settings)
    identity = identity_user_from_request(request, settings)
    if identity is not None:
        return SessionResponse(
            mode="cursor",
            authenticated=True,
            user_id=str(identity.id),
            email=identity.email,
        )
    return SessionResponse(mode=mode, authenticated=False)


@router.post("/guest", response_model=SessionResponse)
def create_guest_session(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SessionResponse:
    identity = identity_user_from_request(request, settings)
    if identity is not None:
        return SessionResponse(
            mode="cursor",
            authenticated=True,
            user_id=str(identity.id),
            email=identity.email,
        )
    mode = resolved_auth_mode(settings)
    if mode == "cursor" or settings.cursor_app_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A signed-in studio session is required.",
        )
    if mode == "supabase":
        return SessionResponse(mode="supabase", authenticated=False)
    user_id = uuid.uuid4()
    token = _mint_guest_token(settings, user_id)
    return SessionResponse(
        mode="guest",
        authenticated=True,
        user_id=str(user_id),
        email="guest@musicly.local",
        access_token=token,
    )
