from __future__ import annotations

import uuid
from functools import lru_cache
from typing import Any

import jwt
from fastapi import Request

from musico_api.config import Settings

_IDENTITY_NAMESPACE = uuid.UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8")


@lru_cache(maxsize=4)
def _jwks_client(issuer: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(issuer.rstrip("/") + "/keys", timeout=5)


def _header_token(request: Request) -> str | None:
    for name in ("x-cursor-identity-v2", "x-cursor-identity"):
        value = request.headers.get(name)
        if value and value.strip():
            return value.strip()
    return None


def identity_user_from_request(request: Request, settings: Settings) -> Any:
    """Return an AuthenticatedUser when a verified Grok Build identity header is present."""
    from musico_api.auth import AuthenticatedUser

    token = _header_token(request)
    app_id = (settings.cursor_app_id or "").strip()
    issuer = (settings.cursor_app_identity_issuer or "").strip()
    if not token or not app_id or not issuer:
        return None
    try:
        signing_key = _jwks_client(issuer).get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=app_id,
            issuer=issuer,
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None

    raw_sub = payload.get("sub")
    if not isinstance(raw_sub, str) or not raw_sub.strip():
        return None
    user_id = uuid.uuid5(_IDENTITY_NAMESPACE, raw_sub.strip())
    email = payload.get("email")
    name = payload.get("name")
    return AuthenticatedUser(
        id=user_id,
        email=(
            email if isinstance(email, str) and email else (name if isinstance(name, str) else None)
        ),
        role="authenticated",
    )
