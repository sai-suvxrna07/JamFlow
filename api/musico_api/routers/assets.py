from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from musico_api.auth import AuthenticatedUser, get_authed_db, get_current_user
from musico_api.models import Asset, Project
from musico_api.schemas import AssetRead
from musico_api.storage import (
    StorageService,
    storage_path_belongs_to,
    validate_uploaded_audio,
)

router = APIRouter(prefix="/assets", tags=["assets"])

MAX_LISTED_ASSETS = 200


@router.get("", response_model=list[AssetRead])
def list_assets(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
    project_id: uuid.UUID | None = None,
) -> list[AssetRead]:
    stmt = (
        select(Asset)
        .where(Asset.owner_id == user.id)
        .order_by(Asset.created_at.desc())
        .limit(MAX_LISTED_ASSETS)
    )
    if project_id is not None:
        stmt = stmt.where((Asset.project_id == project_id) | (Asset.project_id.is_(None)))
    assets = db.scalars(stmt).all()
    storage = StorageService(request.app.state.settings)
    results: list[AssetRead] = []
    for asset in assets:
        item = AssetRead.model_validate(asset)
        if storage_path_belongs_to(asset.storage_path, user.id):
            item.download_url = storage.create_signed_url(asset.storage_path, asset.id)
        results.append(item)
    return results


_ALLOWED_UPLOAD_SOURCES = frozenset({"upload", "vocal"})


@router.post("/upload", response_model=AssetRead, status_code=status.HTTP_201_CREATED)
async def upload_audio_asset(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
    file: Annotated[UploadFile, File(...)],
    project_id: Annotated[uuid.UUID | None, Form()] = None,
    duration_s: Annotated[float | None, Form()] = None,
    source: Annotated[str, Form()] = "upload",
) -> AssetRead:
    if project_id is not None:
        owned = db.scalar(
            select(Project.id).where(Project.id == project_id, Project.owner_id == user.id)
        )
        if owned is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    source_value = (source or "upload").strip().lower()
    if source_value not in _ALLOWED_UPLOAD_SOURCES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="source must be 'upload' or 'vocal'.",
        )

    raw_bytes = await file.read()
    validated = validate_uploaded_audio(raw_bytes, declared_duration_s=duration_s)

    storage = StorageService(request.app.state.settings)
    prefix = "vocals" if source_value == "vocal" else "uploads"
    storage_path = storage.build_object_path(
        user.id,
        prefix,
        file.filename or ("vocal" if source_value == "vocal" else "upload"),
        validated.extension,
    )
    storage.put_bytes(storage_path, raw_bytes, validated.mime_type)

    asset = Asset(
        owner_id=user.id,
        project_id=project_id,
        storage_path=storage_path,
        type=validated.mime_type,
        size_bytes=validated.size_bytes,
        duration_s=validated.duration_s,
        source=source_value,
        metadata_json={"kind": "vocal_take"} if source_value == "vocal" else None,
    )
    db.add(asset)
    db.flush()
    db.refresh(asset)

    result = AssetRead.model_validate(asset)
    result.download_url = storage.create_signed_url(asset.storage_path, asset.id)
    return result


@router.get("/{asset_id}/download")
def download_asset(
    asset_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_authed_db)],
) -> Response:
    asset = db.scalar(select(Asset).where(Asset.id == asset_id, Asset.owner_id == user.id))
    if asset is None or not storage_path_belongs_to(asset.storage_path, user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found.")

    storage = StorageService(request.app.state.settings)
    try:
        content = storage.get_bytes(asset.storage_path)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored audio file not found.",
        ) from exc

    return Response(
        content=content,
        media_type=asset.type,
        headers={"Content-Disposition": "attachment", "Cache-Control": "private, no-store"},
    )
