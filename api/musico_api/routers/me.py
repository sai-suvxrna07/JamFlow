from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import Profile
from musico_api.schemas import ProfileRead

router = APIRouter(tags=["auth"])


@router.get("/me", response_model=ProfileRead)
def get_me(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> Profile:
    stmt = select(Profile).where(Profile.id == current_user.id)
    profile = db.scalar(stmt)
    if profile is None:
        profile = Profile(id=current_user.id, email=current_user.email)
        db.add(profile)
        db.flush()
        db.refresh(profile)
    elif current_user.email and profile.email != current_user.email:
        profile.email = current_user.email
        profile.updated_at = datetime.now(UTC)
        db.flush()
        db.refresh(profile)
    return profile
