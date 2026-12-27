import uuid
from collections.abc import Generator
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.orm import Session

from musico_api import audit as audit_events
from musico_api.config import Settings, get_settings
from musico_api.db import open_rls_session
from musico_api.identity import identity_user_from_request
from musico_api.security import SecurityState, enforce_user_rate_limits

_bearer_scheme = HTTPBearer(auto_error=False)
_ASYMMETRIC_ALGS = {"ES256", "RS256"}
GUEST_AUDIENCE = "musicly-guest"
GUEST_ISSUER = "musicly"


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


def supabase_auth_configured(settings: Settings) -> bool:
    return bool(settings.supabase_jwt_secret or settings.resolved_jwks_url)


def resolved_auth_mode(settings: Settings) -> str:
    mode = (settings.auth_mode or "auto").strip().lower()
    if mode in {"supabase", "guest", "cursor"}:
        return mode
    if settings.cursor_app_id:
        return "cursor"
    if supabase_auth_configured(settings):
        return "supabase"
    return "guest"


def verify_guest_jwt(token: str, settings: Settings) -> AuthenticatedUser:
    secret = settings.guest_jwt_secret
    if not secret:
        raise _unauthorized("Guest sessions are not configured.")
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=GUEST_AUDIENCE,
            issuer=GUEST_ISSUER,
            options={"require": ["exp", "sub"]},
        )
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
    return AuthenticatedUser(
        id=user_id,
        email=email if isinstance(email, str) else None,
        role="authenticated",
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
    if settings.supabase_jwt_issuer:
        decode_kwargs["issuer"] = settings.supabase_jwt_issuer.strip()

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

    role = payload.get("role", "authenticated")
    if role != "authenticated":
        raise _unauthorized("Token role is not allowed.")

    email = payload.get("email")
    return AuthenticatedUser(
        id=user_id,
        email=email if isinstance(email, str) else None,
        role="authenticated",
    )


def get_app_settings(request: Request) -> Settings:
    app_settings = getattr(request.app.state, "settings", None)
    if isinstance(app_settings, Settings):
        return app_settings
    return get_settings()


def _user_from_bearer(token: str, settings: Settings) -> AuthenticatedUser:
    mode = resolved_auth_mode(settings)
    errors: list[HTTPException] = []
    if mode in {"guest", "auto"} or settings.guest_jwt_secret:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") == "HS256":
                try:
                    return verify_guest_jwt(token, settings)
                except HTTPException as exc:
                    errors.append(exc)
        except jwt.InvalidTokenError:
            pass
    if mode in {"supabase", "auto"} or supabase_auth_configured(settings):
        try:
            return verify_supabase_jwt(token, settings)
        except HTTPException as exc:
            errors.append(exc)
    if errors:
        raise errors[-1]
    raise _unauthorized("Could not validate credentials.")


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AuthenticatedUser:
    try:
        user: AuthenticatedUser | None = None
        bearer_error: HTTPException | None = None
        if credentials is not None and credentials.scheme.lower() == "bearer":
            try:
                user = _user_from_bearer(credentials.credentials, settings)
            except HTTPException as exc:
                bearer_error = exc
        if user is None:
            identity_user = identity_user_from_request(request, settings)
            if identity_user is not None:
                user = identity_user
        if user is None:
            raise bearer_error or _unauthorized("Missing bearer token.")
    except HTTPException as exc:
        audit_events.audit(
            audit_events.AUTH_FAILURE, status_code=exc.status_code, detail={"reason": exc.detail}
        )
        raise

    request.state.user_id = str(user.id)
    security_state: SecurityState | None = getattr(request.app.state, "security", None)
    if security_state is not None:
        security_state.audit.record_user_seen(user.id, user.email)
        enforce_user_rate_limits(security_state, str(user.id), request.method, request.url.path)
    return user


def require_admin(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AuthenticatedUser:
    """Allow only ADMIN_EMAILS (and ADMIN_USER_IDS, when set). Fails closed when unset."""
    emails = settings.admin_email_set
    ids = settings.admin_user_id_set
    email_ok = bool(emails) and (user.email or "").strip().lower() in emails
    id_ok = not ids or str(user.id).lower() in ids
    if not (email_ok and id_ok):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    audit_events.audit(audit_events.ADMIN_ACCESS, user_id=user.id)
    return user


def get_authed_db(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Generator[Session, None, None]:
    yield from open_rls_session(user_id=current_user.id, settings=settings)
