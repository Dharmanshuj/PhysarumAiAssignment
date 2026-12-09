"""Pydantic models for tasks and task dependencies."""

from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TaskStatus(StrEnum):
    """Lifecycle states for a task."""

    PENDING = "PENDING"
    WAITING = "WAITING"
    READY = "READY"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"


class _TaskDependencyFields(BaseModel):
    """Shared dependency validation for task input and persisted task models."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    depends_on: list[str] = Field(default_factory=list)
    branch_source_task_id: str | None = None

    @field_validator("depends_on")
    @classmethod
    def reject_duplicate_dependencies(cls, dependencies: list[str]) -> list[str]:
        if len(dependencies) != len(set(dependencies)):
            raise ValueError("depends_on must not contain duplicate task IDs")
        return dependencies

    @model_validator(mode="after")
    def validate_branch_source(self) -> "_TaskDependencyFields":
        if (
            self.branch_source_task_id is not None
            and self.branch_source_task_id not in self.depends_on
        ):
            raise ValueError("branch_source_task_id must be included in depends_on")
        return self


class TaskCreate(_TaskDependencyFields):
    """Validated input for creating a task."""

    description: str = Field(min_length=1)
    repository: str = Field(min_length=1)
    base_branch: str = Field(default="main", min_length=1)


class TaskExecutionResult(BaseModel):
    """Execution metadata required to accept a completed task."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tests_passed: bool
    result_branch: str = Field(min_length=1)
    result_commit: str = Field(min_length=1)
    pr_url: str = Field(min_length=1)


class Task(_TaskDependencyFields):
    """Task metadata, execution state, and resulting branch information."""

    task_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    description: str = Field(min_length=1)
    repository: str = Field(min_length=1)
    status: TaskStatus = TaskStatus.PENDING
    base_branch: str = Field(default="main", min_length=1)
    base_commit: str | None = None
    result_branch: str | None = None
    result_commit: str | None = None
    pr_url: str | None = None
    tests_passed: bool | None = None
    error_message: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("created_at", "updated_at")
    @classmethod
    def require_timezone_aware_timestamp(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("timestamps must be timezone-aware")
        return value
