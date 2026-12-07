from __future__ import annotations

import io
import os
import re
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import HTTPException, status

from musico_api.config import Settings

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_DURATION_SECONDS = 300.0  # 5 minutes

MIME_EXTENSION = {
    "audio/wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/mp4": ".m4a",
    "audio/webm": ".webm",
}


@dataclass(frozen=True)
class ValidatedAudio:
    mime_type: str
    extension: str
    size_bytes: int
    duration_s: float


def sniff_audio_mime(data: bytes) -> str | None:
    """Detect supported audio formats strictly from magic header bytes."""
    if len(data) < 12:
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[:4] == b"fLaC":
        return "audio/flac"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    # EBML / Matroska header used by browser MediaRecorder (audio/webm;codecs=opus).
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm"
    return None


def measure_audio_duration(data: bytes, mime_type: str, declared_duration_s: float | None) -> float:
    """Measure exact duration for WAV, or validate declared duration for compressed formats."""
    if mime_type == "audio/wav":
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate <= 0:
                    raise ValueError("Invalid WAV sample rate.")
                return round(frames / float(rate), 3)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid WAV audio file.",
            ) from exc

    if declared_duration_s is not None:
        if declared_duration_s < 0 or declared_duration_s != declared_duration_s:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Audio duration must be non-negative.",
            )
        return round(float(declared_duration_s), 3)

    # Conservative bitrate fallback (128 kbps = 16 KB/s) when client did not provide duration.
    return round(len(data) / 16000.0, 3)


def validate_uploaded_audio(
    data: bytes,
    *,
    declared_duration_s: float | None = None,
) -> ValidatedAudio:
    size = len(data)
    if size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty."
        )
    if size > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of 20 MB ({size} bytes).",
        )

    mime_type = sniff_audio_mime(data)
    if mime_type is None:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=(
                "Unsupported audio format. Upload a valid WAV, MP3, OGG, FLAC, M4A, or WebM file."
            ),
        )

    duration_s = measure_audio_duration(data, mime_type, declared_duration_s)
    if duration_s > MAX_DURATION_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Audio duration ({duration_s:.1f}s) exceeds maximum allowed "
                f"limit of {int(MAX_DURATION_SECONDS)}s (5 minutes)."
            ),
        )

    return ValidatedAudio(
        mime_type=mime_type,
        extension=MIME_EXTENSION[mime_type],
        size_bytes=size,
        duration_s=duration_s,
    )


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name or "audio")
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", base).strip("._")
    return (cleaned or "audio")[:64]


class StorageService:
    """Private bucket storage using Supabase Storage when configured, with local disk fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def uses_supabase(self) -> bool:
        return bool(self.settings.supabase_url and self.settings.supabase_service_role_key)

    def build_object_path(self, owner_id: uuid.UUID, prefix: str, filename: str, ext: str) -> str:
        safe = sanitize_filename(Path(filename).stem)
        return f"{owner_id}/{prefix}/{uuid.uuid4()}-{safe}{ext}"

    def put_bytes(self, storage_path: str, data: bytes, content_type: str) -> None:
        if self.uses_supabase:
            url = (
                f"{self.settings.supabase_url.rstrip('/')}/storage/v1/object/"
                f"{self.settings.supabase_storage_bucket}/{storage_path}"
            )
            with httpx.Client(timeout=self.settings.external_request_timeout_s) as client:
                resp = client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {self.settings.supabase_service_role_key}",
                        "apikey": str(self.settings.supabase_service_role_key),
                        "Content-Type": content_type,
                        "x-upsert": "true",
                    },
                    content=data,
                )
                resp.raise_for_status()
            return

        target = self._resolve_local_path(storage_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def get_bytes(self, storage_path: str) -> bytes:
        if self.uses_supabase:
            url = (
                f"{self.settings.supabase_url.rstrip('/')}/storage/v1/object/authenticated/"
                f"{self.settings.supabase_storage_bucket}/{storage_path}"
            )
            with httpx.Client(timeout=self.settings.external_request_timeout_s) as client:
                resp = client.get(
                    url,
                    headers={
                        "Authorization": f"Bearer {self.settings.supabase_service_role_key}",
                        "apikey": str(self.settings.supabase_service_role_key),
                    },
                )
                resp.raise_for_status()
                return resp.content

        target = self._resolve_local_path(storage_path)
        if not target.is_file():
            raise FileNotFoundError(f"Asset file missing on disk: {storage_path}")
        return target.read_bytes()

    def create_signed_url(self, storage_path: str, asset_id: uuid.UUID) -> str:
        if self.uses_supabase:
            url = (
                f"{self.settings.supabase_url.rstrip('/')}/storage/v1/object/sign/"
                f"{self.settings.supabase_storage_bucket}/{storage_path}"
            )
            with httpx.Client(timeout=self.settings.external_request_timeout_s) as client:
                resp = client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {self.settings.supabase_service_role_key}",
                        "apikey": str(self.settings.supabase_service_role_key),
                    },
                    json={"expiresIn": self.settings.signed_url_expiry_seconds},
                )
                resp.raise_for_status()
                signed_suffix = resp.json().get("signedURL", "")
                return f"{self.settings.supabase_url.rstrip('/')}/storage/v1{signed_suffix}"

        return f"/api/assets/{asset_id}/download"

    def _resolve_local_path(self, storage_path: str) -> Path:
        root = Path(self.settings.local_storage_dir).resolve()
        candidate = (root / storage_path).resolve()
        if candidate == root or not candidate.is_relative_to(root):
            raise ValueError("Invalid storage path traversal attempt.")
        return candidate


def storage_path_belongs_to(storage_path: str, owner_id: uuid.UUID) -> bool:
    """Object keys are always ``<owner_id>/...``; anything else must never be signed or read."""
    parts = storage_path.split("/")
    return len(parts) >= 2 and parts[0] == str(owner_id) and ".." not in parts
