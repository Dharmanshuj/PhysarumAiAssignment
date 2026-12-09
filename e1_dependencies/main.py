"""Local FastAPI interface for E1 task dependency demonstrations."""

import logging
import tempfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from e1_dependencies.demo_actions import (
    ACTION_REGISTRY,
    DEMO_REPOSITORY_ID,
    INITIAL_DEMO_FILES,
)
from e1_dependencies.executor import TaskExecutor
from e1_dependencies.git_client import GitClient
from e1_dependencies.models import Task, TaskCreate
from e1_dependencies.repository import TaskRepository
from e1_dependencies.scheduler import TaskScheduler

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppServices:
    """Application-scoped task services initialized during lifespan."""

    repository: TaskRepository
    scheduler: TaskScheduler
    executor: TaskExecutor
    repository_ids: frozenset[str]


class ExecuteTaskRequest(BaseModel):
    """Choose one registered action; task descriptions are never executable."""

    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(
        min_length=1,
        json_schema_extra={"enum": sorted(ACTION_REGISTRY)},
    )


class ReconciliationSummary(BaseModel):
    """Describe tasks whose state changed during reconciliation."""

    updated_count: int
    ready_count: int
    blocked_count: int
    updated_tasks: list[Task]


class APIError(Exception):
    """An expected API error with a safe public response."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def create_app(
    *,
    database_path: str | Path | None = None,
    repositories: Mapping[str, str | Path] | None = None,
    worktree_root: str | Path | None = None,
) -> FastAPI:
    """Build the API; database and filesystem initialization is deferred to lifespan."""
    configured_repositories = dict(repositories) if repositories is not None else None
    if configured_repositories is not None and not configured_repositories:
        raise ValueError("At least one trusted repository must be configured")
    if database_path is not None and configured_repositories is None:
        raise ValueError(
            "A persistent database path requires an explicitly configured repository mapping"
        )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        with tempfile.TemporaryDirectory(prefix="physarum-e1-api-") as temporary_directory:
            runtime_root = Path(temporary_directory)
            resolved_repositories = configured_repositories or {
                DEMO_REPOSITORY_ID: runtime_root / "demo-repository"
            }
            configured_worktree_root = worktree_root or runtime_root / "worktrees"
            configured_database_path = database_path or runtime_root / "tasks.sqlite3"

            git_client = GitClient(resolved_repositories, configured_worktree_root)
            if configured_repositories is None:
                git_client.initialize_repository(DEMO_REPOSITORY_ID, INITIAL_DEMO_FILES)
            else:
                for repository_id in resolved_repositories:
                    git_client.resolve_commit(repository_id, "HEAD")

            task_repository = TaskRepository(configured_database_path)
            scheduler = TaskScheduler(task_repository)
            executor = TaskExecutor(scheduler, git_client)
            application.state.services = AppServices(
                repository=task_repository,
                scheduler=scheduler,
                executor=executor,
                repository_ids=frozenset(resolved_repositories),
            )
            try:
                yield
            finally:
                del application.state.services

    application = FastAPI(
        title="Physarum E1 Task Dependency API",
        description=(
            "Local-only demonstration of dependent coding tasks, scheduler transitions, "
            "and isolated local Git execution. Execution is synchronous from the caller's "
            "perspective; production use requires a durable background worker system. "
            "Do not expose this unauthenticated prototype publicly."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    @application.exception_handler(APIError)
    async def handle_api_error(_: Request, error: APIError) -> JSONResponse:
        return _error_response(error.status_code, error.code, error.message)

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _: Request,
        error: RequestValidationError,
    ) -> JSONResponse:
        del error
        return _error_response(
            422,
            "validation_error",
            "Request body or parameters are invalid",
        )

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        _: Request,
        error: StarletteHTTPException,
    ) -> JSONResponse:
        if error.status_code == 404:
            code, message = "not_found", "Resource not found"
        elif error.status_code == 405:
            code, message = "method_not_allowed", "Method not allowed"
        else:
            code, message = "http_error", "Request failed"
        return _error_response(error.status_code, code, message)

    @application.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, error: Exception) -> JSONResponse:
        logger.error(
            "Unhandled API error",
            exc_info=(type(error), error, error.__traceback__),
        )
        return _error_response(
            500,
            "internal_error",
            "An unexpected internal error occurred",
        )

    @application.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.post(
        "/tasks",
        response_model=Task,
        status_code=201,
        tags=["tasks"],
    )
    def create_task(request: Request, task_request: TaskCreate) -> Task:
        services = _services(request)
        if task_request.repository not in services.repository_ids:
            raise APIError(
                422,
                "unknown_repository",
                "Repository identifier is not configured",
            )
        try:
            return services.repository.create_task(task_request)
        except ValueError as error:
            raise APIError(422, "invalid_task", str(error)) from error

    @application.get("/tasks", response_model=list[Task], tags=["tasks"])
    def list_tasks(request: Request) -> list[Task]:
        return _services(request).repository.list_tasks()

    @application.get("/tasks/{task_id}", response_model=Task, tags=["tasks"])
    def get_task(task_id: str, request: Request) -> Task:
        return _require_task(_services(request), task_id)

    @application.get(
        "/tasks/{task_id}/dependencies",
        response_model=list[Task],
        tags=["tasks"],
    )
    def get_task_dependencies(task_id: str, request: Request) -> list[Task]:
        services = _services(request)
        task = _require_task(services, task_id)
        dependencies = [services.repository.get_task(item) for item in task.depends_on]
        if any(dependency is None for dependency in dependencies):
            raise RuntimeError("Stored task dependency is missing")
        return [dependency for dependency in dependencies if dependency is not None]

    @application.get(
        "/tasks/{task_id}/dependents",
        response_model=list[Task],
        tags=["tasks"],
    )
    def get_task_dependents(task_id: str, request: Request) -> list[Task]:
        services = _services(request)
        _require_task(services, task_id)
        return services.repository.get_dependents(task_id)

    @application.post(
        "/tasks/{task_id}/execute",
        response_model=Task,
        tags=["execution"],
        description=(
            "Runs a registered local demonstration action synchronously. A production "
            "deployment should enqueue this work in a durable background worker system."
        ),
    )
    def execute_task(
        task_id: str,
        request: Request,
        execution_request: ExecuteTaskRequest,
    ) -> Task:
        services = _services(request)
        if services.repository.get_task(task_id) is None:
            raise APIError(404, "task_not_found", "Task not found")
        if execution_request.action_id not in services.executor.action_ids:
            raise APIError(422, "unknown_action", "Coding action is not registered")

        task = services.executor.execute_task(task_id, execution_request.action_id)
        if task is None:
            current = services.repository.get_task(task_id)
            current_status = current.status.value if current is not None else "missing"
            raise APIError(
                409,
                "task_not_ready",
                f"Task cannot be claimed from its current state ({current_status})",
            )
        return task

    @application.post(
        "/tasks/{task_id}/cancel",
        response_model=Task,
        tags=["tasks"],
    )
    def cancel_task(task_id: str, request: Request) -> Task:
        services = _services(request)
        task = _require_task(services, task_id)
        if task.status.value not in {"WAITING", "READY"}:
            raise APIError(
                409,
                "invalid_task_state",
                "Task cannot be cancelled from its current state",
            )
        try:
            return services.scheduler.cancel_task(task_id)
        except ValueError as error:
            raise APIError(
                409,
                "invalid_task_state",
                "Task cannot be cancelled from its current state",
            ) from error

    @application.post(
        "/scheduler/reconcile",
        response_model=ReconciliationSummary,
        tags=["scheduler"],
    )
    def reconcile_tasks(request: Request) -> ReconciliationSummary:
        updated = _services(request).scheduler.reconcile_waiting_tasks()
        return ReconciliationSummary(
            updated_count=len(updated),
            ready_count=sum(task.status.value == "READY" for task in updated),
            blocked_count=sum(task.status.value == "BLOCKED" for task in updated),
            updated_tasks=updated,
        )

    return application


def _services(request: Request) -> AppServices:
    services = getattr(request.app.state, "services", None)
    if not isinstance(services, AppServices):
        raise APIError(503, "service_unavailable", "Task services are not initialized")
    return services


def _require_task(services: AppServices, task_id: str) -> Task:
    task = services.repository.get_task(task_id)
    if task is None:
        raise APIError(404, "task_not_found", "Task not found")
    return task


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


app = create_app()
