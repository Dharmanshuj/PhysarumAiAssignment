"""Tests for task persistence and dependency handling."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from e1_dependencies.database import get_connection
from e1_dependencies.models import TaskCreate, TaskStatus
from e1_dependencies.repository import TaskRepository

_FIXED_TIMESTAMP = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "tasks.sqlite3"


@pytest.fixture
def repository(db_path):
    return TaskRepository(db_path)


def _seed_task(
    db_path,
    task_id: str,
    *,
    repository: str = "owner/repository",
    status: TaskStatus = TaskStatus.PENDING,
    tests_passed: bool | None = None,
    result_branch: str | None = None,
    result_commit: str | None = None,
    pr_url: str | None = None,
) -> None:
    with get_connection(db_path) as connection:
        connection.execute(
            """
            INSERT INTO tasks (
                task_id, description, repository, status, base_branch,
                result_branch, result_commit, pr_url, tests_passed,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                f"Seed task {task_id}",
                repository,
                status.value,
                "main",
                result_branch,
                result_commit,
                pr_url,
                None if tests_passed is None else int(tests_passed),
                _FIXED_TIMESTAMP,
                _FIXED_TIMESTAMP,
            ),
        )


def _accepted_parent(db_path, task_id: str, *, repository: str = "owner/repository"):
    _seed_task(
        db_path,
        task_id,
        repository=repository,
        status=TaskStatus.COMPLETED,
        tests_passed=True,
        result_branch=f"feature/{task_id}",
        result_commit=f"commit-{task_id}",
        pr_url=f"https://example.test/pull/{task_id}",
    )


def _request(
    *,
    description: str = "Implement dependent work",
    repository: str = "owner/repository",
    depends_on: list[str] | None = None,
    branch_source_task_id: str | None = None,
) -> TaskCreate:
    return TaskCreate(
        description=description,
        repository=repository,
        depends_on=depends_on or [],
        branch_source_task_id=branch_source_task_id,
    )


def test_independent_task_becomes_ready(repository: TaskRepository) -> None:
    task = repository.create_task(_request(depends_on=[]))

    assert task.status is TaskStatus.READY
    assert task.depends_on == []


def test_task_with_incomplete_dependency_becomes_waiting(
    repository: TaskRepository,
    db_path,
) -> None:
    _seed_task(db_path, "parent")

    task = repository.create_task(_request(depends_on=["parent"]))

    assert task.status is TaskStatus.WAITING


def test_missing_dependency_is_rejected(repository: TaskRepository) -> None:
    with pytest.raises(ValueError, match="Dependencies do not exist: missing"):
        repository.create_task(_request(depends_on=["missing"]))


def test_task_ids_are_generated_and_cannot_reference_future_tasks(
    repository: TaskRepository,
) -> None:
    with pytest.raises(ValidationError, match="task_id"):
        TaskCreate(
            description="Caller-selected task ID",
            repository="owner/repository",
            task_id="future-task",
        )

    with pytest.raises(ValueError, match="Dependencies do not exist: future-task"):
        repository.create_task(_request(depends_on=["future-task"]))


def test_duplicate_dependencies_are_rejected(repository: TaskRepository) -> None:
    with pytest.raises(ValidationError, match="duplicate task IDs"):
        _request(depends_on=["parent", "parent"])


def test_invalid_branch_source_is_rejected(repository: TaskRepository) -> None:
    with pytest.raises(ValidationError, match="included in depends_on"):
        _request(depends_on=["parent"], branch_source_task_id="other")


def test_cross_repository_branch_inheritance_is_rejected(
    repository: TaskRepository,
    db_path,
) -> None:
    _accepted_parent(db_path, "parent", repository="owner/other-repository")

    with pytest.raises(ValueError, match="same repository"):
        repository.create_task(_request(depends_on=["parent"], branch_source_task_id="parent"))


def test_reverse_dependency_lookup_works(
    repository: TaskRepository,
    db_path,
) -> None:
    _seed_task(db_path, "parent")
    dependent = repository.create_task(_request(depends_on=["parent"]))

    dependents = repository.get_dependents("parent")

    assert [task.task_id for task in dependents] == [dependent.task_id]


def test_task_persistence_and_retrieval_work(repository: TaskRepository) -> None:
    created = repository.create_task(
        _request(description="Persist this task", repository="owner/repository")
    )

    retrieved = repository.get_task(created.task_id)
    tasks = repository.list_tasks()

    assert retrieved == created
    assert tasks == [created]
    assert repository.get_task("not-present") is None


def test_multiple_dependencies_are_supported(
    repository: TaskRepository,
    db_path,
) -> None:
    _seed_task(db_path, "parent-a")
    _seed_task(db_path, "parent-b")

    task = repository.create_task(_request(depends_on=["parent-a", "parent-b"]))

    assert task.status is TaskStatus.WAITING
    assert set(task.depends_on) == {"parent-a", "parent-b"}


@pytest.mark.parametrize(
    "parent_status",
    [TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.BLOCKED],
)
def test_terminal_failure_parent_blocks_new_dependent(
    repository: TaskRepository,
    db_path,
    parent_status: TaskStatus,
) -> None:
    _seed_task(db_path, "parent", status=parent_status)

    task = repository.create_task(_request(depends_on=["parent"]))

    assert task.status is TaskStatus.BLOCKED


def test_completed_parent_with_accepted_metadata_releases_dependent(
    repository: TaskRepository,
    db_path,
) -> None:
    _accepted_parent(db_path, "parent")

    task = repository.create_task(_request(depends_on=["parent"]))

    assert task.status is TaskStatus.READY


def test_branch_and_commit_are_inherited_from_designated_parent(
    repository: TaskRepository,
    db_path,
) -> None:
    _accepted_parent(db_path, "parent-a")
    _accepted_parent(db_path, "parent-b")

    task = repository.create_task(
        _request(
            depends_on=["parent-a", "parent-b"],
            branch_source_task_id="parent-b",
        )
    )

    assert task.status is TaskStatus.READY
    assert task.branch_source_task_id == "parent-b"
    assert task.base_branch == "feature/parent-b"
    assert task.base_commit == "commit-parent-b"
    assert repository.get_task(task.task_id) == task


@pytest.mark.parametrize(
    "invalid_metadata",
    [
        {"tests_passed": None},
        {"tests_passed": False},
        {"result_branch": None},
        {"result_branch": ""},
        {"result_commit": None},
        {"pr_url": None},
        {"pr_url": ""},
    ],
)
def test_completed_parent_without_valid_acceptance_metadata_does_not_release_task(
    repository: TaskRepository,
    db_path,
    invalid_metadata: dict[str, object],
) -> None:
    metadata = {
        "status": TaskStatus.COMPLETED,
        "tests_passed": True,
        "result_branch": "feature/parent",
        "result_commit": "commit-parent",
        "pr_url": "https://example.test/pull/parent",
    }
    metadata.update(invalid_metadata)
    _seed_task(db_path, "parent", **metadata)

    task = repository.create_task(_request(depends_on=["parent"]))

    assert task.status is TaskStatus.WAITING


def test_is_dependency_satisfied_checks_current_parent_metadata(
    repository: TaskRepository,
    db_path,
) -> None:
    _seed_task(db_path, "parent")
    task = repository.create_task(_request(depends_on=["parent"]))
    assert not repository.is_dependency_satisfied(task)

    with get_connection(db_path) as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = ?, tests_passed = 1, result_branch = ?,
                result_commit = ?, pr_url = ?
            WHERE task_id = ?
            """,
            (
                TaskStatus.COMPLETED.value,
                "feature/parent",
                "commit-parent",
                "https://example.test/pull/parent",
                "parent",
            ),
        )

    assert repository.is_dependency_satisfied(task)


def test_failed_task_creation_leaves_no_partial_records(
    repository: TaskRepository,
    db_path,
) -> None:
    _seed_task(db_path, "existing-parent")

    with pytest.raises(ValueError, match="missing-parent"):
        repository.create_task(_request(depends_on=["existing-parent", "missing-parent"]))

    assert [task.task_id for task in repository.list_tasks()] == ["existing-parent"]
    with get_connection(db_path) as connection:
        relationship_count = connection.execute(
            "SELECT COUNT(*) FROM task_dependencies"
        ).fetchone()[0]
    assert relationship_count == 0


def test_create_task_uses_utc_timestamps_and_unique_ids(
    repository: TaskRepository,
) -> None:
    first = repository.create_task(_request())
    second = repository.create_task(_request())

    assert first.task_id != second.task_id
    assert first.created_at.utcoffset() == timezone.utc.utcoffset(first.created_at)
    assert first.updated_at.utcoffset() == timezone.utc.utcoffset(first.updated_at)
