from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_serializer, field_validator

from app.core.timeutils import to_local, to_utc
from app.models.task import TaskPriority, TaskStatus
from app.utils.forms import normalize_tags

_NULL_FORBIDDEN = ("title", "priority", "status", "tags")


class TaskBase(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus = TaskStatus.TODO
    priority: TaskPriority = TaskPriority.MEDIUM
    deadline: datetime | None = None
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class TaskCreate(TaskBase):
    @field_validator("deadline")
    @classmethod
    def deadline_to_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return to_utc(value)


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    deadline: datetime | None = None
    tags: list[str] | None = None

    @field_validator(*_NULL_FORBIDDEN, mode="before")
    @classmethod
    def reject_null(cls, value: object, info: ValidationInfo) -> object:
        if value is None:
            raise ValueError(f"{info.field_name} must not be null")
        return value

    @field_validator("deadline")
    @classmethod
    def deadline_to_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return to_utc(value)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_tags(value)


class TaskMove(BaseModel):
    status: TaskStatus
    position: int | None = Field(default=None, ge=1)


class TaskRead(TaskBase):
    id: int
    user_id: int
    position: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("deadline", "created_at", "updated_at")
    def serialize_timestamps(self, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return to_local(value)


class TagCount(BaseModel):
    tag: str
    count: int
