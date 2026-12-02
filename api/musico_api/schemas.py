import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    display_name: str | None
    created_at: datetime
    updated_at: datetime


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    bpm: int = Field(default=120, ge=20, le=300)
    key: str = Field(default="C major", min_length=1, max_length=32)
    time_signature: str = Field(default="4/4", pattern=r"^\d{1,2}/\d{1,2}$")

    @field_validator("title", "key")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Must not be blank.")
        return cleaned


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120)
    bpm: int | None = Field(default=None, ge=20, le=300)
    key: str | None = Field(default=None, min_length=1, max_length=32)
    time_signature: str | None = Field(default=None, pattern=r"^\d{1,2}/\d{1,2}$")

    @field_validator("title", "key")
    @classmethod
    def strip_optional_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Must not be blank.")
        return cleaned


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    bpm: int
    key: str
    time_signature: str
    created_at: datetime
    updated_at: datetime
