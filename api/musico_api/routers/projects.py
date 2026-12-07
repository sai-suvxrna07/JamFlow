import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import Project
from musico_api.schemas import ProjectCreate, ProjectRead, ProjectUpdate

router = APIRouter(prefix="/projects", tags=["projects"])


def _get_owned_project_or_404(
    db: Session,
    project_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> Project:
    # Defence in depth: explicitly scope by owner_id even though Postgres RLS is active.
    stmt = select(Project).where(Project.id == project_id, Project.owner_id == owner_id)
    project = db.scalar(stmt)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return project


@router.get("", response_model=list[ProjectRead])
def list_projects(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> list[Project]:
    stmt = (
        select(Project)
        .where(Project.owner_id == current_user.id)
        .order_by(Project.updated_at.desc(), Project.created_at.desc())
    )
    return list(db.scalars(stmt).all())


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> Project:
    project = Project(
        owner_id=current_user.id,
        title=payload.title,
        bpm=payload.bpm,
        key=payload.key,
        time_signature=payload.time_signature,
    )
    db.add(project)
    db.flush()
    db.refresh(project)
    return project


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(
    project_id: uuid.UUID,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> Project:
    return _get_owned_project_or_404(db, project_id=project_id, owner_id=current_user.id)


@router.patch("/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> Project:
    project = _get_owned_project_or_404(db, project_id=project_id, owner_id=current_user.id)
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        # Lyrics may be explicitly cleared to None; other nullable clears stay unused.
        if field == "lyrics" or value is not None:
            setattr(project, field, value)
    if updates:
        project.updated_at = datetime.now(UTC)
        db.flush()
        db.refresh(project)
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: uuid.UUID,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> Response:
    project = _get_owned_project_or_404(db, project_id=project_id, owner_id=current_user.id)
    db.delete(project)
    db.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
