import uuid
from collections.abc import Generator
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.orm import Session

from musico_api.config import Settings, get_settings
from musico_api.db import open_rls_session

_bearer_scheme = HTTPBearer(auto_error=False)
_ASYMMETRIC_ALGS = {"ES256", "RS256"}


class AuthenticatedUser(BaseModel):
    id: uuid.UUID
    email: str | None = None
    role: str = "authenticated"


@lru_cache(maxsize=8)
def _get_jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(jwks_url, timeout=5)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def verify_supabase_jwt(token: str, settings: Settings) -> AuthenticatedUser:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise _unauthorized("Invalid authorization token.") from exc

    alg = header.get("alg")
    decode_kwargs: dict[str, object] = {
        "options": {"require": ["exp", "sub"]},
    }
    if settings.supabase_jwt_audience:
        decode_kwargs["audience"] = settings.supabase_jwt_audience
    else:
        decode_kwargs["options"] = {"require": ["exp", "sub"], "verify_aud": False}

    try:
        if alg == "HS256":
            if not settings.supabase_jwt_secret:
                raise _unauthorized("Server JWT secret is not configured.")
            payload = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=["HS256"],
                **decode_kwargs,
            )
        elif alg in _ASYMMETRIC_ALGS:
            jwks_url = settings.resolved_jwks_url
            if not jwks_url:
                raise _unauthorized("Server JWKS URL is not configured.")
            signing_key = _get_jwks_client(jwks_url).get_signing_key_from_jwt(token)
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=[alg],
                **decode_kwargs,
            )
        else:
            raise _unauthorized("Unsupported JWT signing algorithm.")
    except HTTPException:
        raise
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized("Token has expired.") from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("Could not validate credentials.") from exc

    raw_sub = payload.get("sub")
    if not isinstance(raw_sub, str):
        raise _unauthorized("Token subject is missing.")

    try:
        user_id = uuid.UUID(raw_sub)
    except ValueError as exc:
        raise _unauthorized("Token subject must be a valid UUID.") from exc

    email = payload.get("email")
    role = payload.get("role")
    return AuthenticatedUser(
        id=user_id,
        email=email if isinstance(email, str) else None,
        role=role if isinstance(role, str) else "authenticated",
    )


def get_app_settings(request: Request) -> Settings:
    app_settings = getattr(request.app.state, "settings", None)
    if isinstance(app_settings, Settings):
        return app_settings
    return get_settings()


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Missing bearer token.")
    return verify_supabase_jwt(credentials.credentials, settings)


def get_authed_db(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Generator[Session, None, None]:
    yield from open_rls_session(user_id=current_user.id, settings=settings)
