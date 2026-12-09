"""Tests for scheduler transitions, claims, dependency release, and recovery."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from e1_dependencies.database import get_connection
from e1_dependencies.models import Task, TaskCreate, TaskExecutionResult, TaskStatus
from e1_dependencies.repository import TaskRepository
from e1_dependencies.scheduler import TaskScheduler


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "scheduler.sqlite3"


@pytest.fixture
def repository(db_path) -> TaskRepository:
    return TaskRepository(db_path)


@pytest.fixture
def scheduler(repository: TaskRepository) -> TaskScheduler:
    return TaskScheduler(repository)


def _request(
    description: str,
    *,
    depends_on: list[str] | None = None,
    branch_source_task_id: str | None = None,
) -> TaskCreate:
    return TaskCreate(
        description=description,
        repository="owner/repository",
        depends_on=depends_on or [],
        branch_source_task_id=branch_source_task_id,
    )


def _execution_result(
    *,
    tests_passed: bool = True,
    result_branch: str = "feature/parent",
    result_commit: str = "commit-parent",
    pr_url: str = "https://example.test/pull/parent",
) -> TaskExecutionResult:
    return TaskExecutionResult(
        tests_passed=tests_passed,
        result_branch=result_branch,
        result_commit=result_commit,
        pr_url=pr_url,
    )


def _create_task(
    repository: TaskRepository,
    description: str,
    *,
    depends_on: list[str] | None = None,
    branch_source_task_id: str | None = None,
) -> Task:
    return repository.create_task(
        _request(
            description,
            depends_on=depends_on,
            branch_source_task_id=branch_source_task_id,
        )
    )


def test_ready_task_can_be_claimed(scheduler: TaskScheduler, repository: TaskRepository) -> None:
    task = _create_task(repository, "ready task")

    claimed = scheduler.claim_task(task.task_id)

    assert claimed is not None
    assert claimed.status is TaskStatus.RUNNING
    assert repository.get_task(task.task_id).status is TaskStatus.RUNNING


def test_waiting_task_cannot_be_claimed(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    task = _create_task(repository, "child", depends_on=[parent.task_id])

    assert task.status is TaskStatus.WAITING
    assert scheduler.claim_task(task.task_id) is None


def test_task_cannot_be_claimed_twice(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    task = _create_task(repository, "ready task")

    assert scheduler.claim_task(task.task_id) is not None
    assert scheduler.claim_task(task.task_id) is None


def test_separate_workers_cannot_claim_same_task_concurrently(
    db_path,
    repository: TaskRepository,
) -> None:
    task = _create_task(repository, "shared task")
    workers = [TaskRepository(db_path), TaskRepository(db_path)]
    barrier = Barrier(2)

    def claim_after_barrier(worker: TaskRepository) -> Task | None:
        barrier.wait(timeout=5)
        return worker.claim_task(task.task_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(claim_after_barrier, worker) for worker in workers]
        results = [future.result(timeout=10) for future in futures]

    assert sum(result is not None for result in results) == 1
    assert sum(result is None for result in results) == 1
    assert repository.get_task(task.task_id).status is TaskStatus.RUNNING


def test_concurrent_prerequisite_completions_release_child(
    db_path,
    repository: TaskRepository,
) -> None:
    parent_a = _create_task(repository, "parent A")
    parent_b = _create_task(repository, "parent B")
    child = _create_task(
        repository,
        "child",
        depends_on=[parent_a.task_id, parent_b.task_id],
        branch_source_task_id=parent_a.task_id,
    )
    repository.claim_task(parent_a.task_id)
    repository.claim_task(parent_b.task_id)
    schedulers = [
        TaskScheduler(TaskRepository(db_path)),
        TaskScheduler(TaskRepository(db_path)),
    ]
    barrier = Barrier(2)
    results = [
        _execution_result(
            result_branch=f"feature/{parent_id}",
            result_commit=f"commit-{parent_id}",
            pr_url=f"local-pr://{parent_id}",
        )
        for parent_id in (parent_a.task_id, parent_b.task_id)
    ]

    def complete_parent(
        scheduler_for_worker: TaskScheduler,
        parent_id: str,
        result: TaskExecutionResult,
    ) -> Task:
        barrier.wait(timeout=5)
        return scheduler_for_worker.complete_task(parent_id, result)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(complete_parent, schedulers[index], parent.task_id, results[index])
            for index, parent in enumerate((parent_a, parent_b))
        ]
        completed = [future.result(timeout=10) for future in futures]

    released = repository.get_task(child.task_id)
    assert {task.status for task in completed} == {TaskStatus.COMPLETED}
    assert released.status is TaskStatus.READY
    assert released.base_branch == f"feature/{parent_a.task_id}"
    assert released.base_commit == f"commit-{parent_a.task_id}"
    assert set(released.depends_on) == {parent_a.task_id, parent_b.task_id}


def test_concurrent_task_creation_and_parent_completion_do_not_strand_child(
    db_path,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    repository.claim_task(parent.task_id)
    creator_repository = TaskRepository(db_path)
    completer_scheduler = TaskScheduler(TaskRepository(db_path))
    barrier = Barrier(2)

    def create_dependent() -> Task:
        barrier.wait(timeout=5)
        return creator_repository.create_task(
            _request(
                "concurrent child",
                depends_on=[parent.task_id],
                branch_source_task_id=parent.task_id,
            )
        )

    def complete_prerequisite() -> Task:
        barrier.wait(timeout=5)
        return completer_scheduler.complete_task(parent.task_id, _execution_result())

    with ThreadPoolExecutor(max_workers=2) as pool:
        create_future = pool.submit(create_dependent)
        complete_future = pool.submit(complete_prerequisite)
        created = create_future.result(timeout=10)
        completed = complete_future.result(timeout=10)

    stored_child = repository.get_task(created.task_id)
    assert completed.status is TaskStatus.COMPLETED
    assert stored_child.status is TaskStatus.READY
    assert stored_child.base_branch == "feature/parent"
    assert stored_child.base_commit == "commit-parent"


def test_concurrent_duplicate_completion_is_idempotent(
    db_path,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])
    repository.claim_task(parent.task_id)
    schedulers = [
        TaskScheduler(TaskRepository(db_path)),
        TaskScheduler(TaskRepository(db_path)),
    ]
    barrier = Barrier(2)
    result = _execution_result()

    def complete_again(scheduler_for_worker: TaskScheduler) -> Task:
        barrier.wait(timeout=5)
        return scheduler_for_worker.complete_task(parent.task_id, result)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(complete_again, worker) for worker in schedulers]
        completed = [future.result(timeout=10) for future in futures]

    assert completed[0] == completed[1]
    assert repository.get_task(parent.task_id).status is TaskStatus.COMPLETED
    assert repository.get_task(child.task_id).status is TaskStatus.READY
    assert len(repository.get_dependents(parent.task_id)) == 1


def test_concurrent_conflicting_completions_preserve_one_terminal_result(
    db_path,
    repository: TaskRepository,
) -> None:
    task = _create_task(repository, "task")
    repository.claim_task(task.task_id)
    schedulers = [
        TaskScheduler(TaskRepository(db_path)),
        TaskScheduler(TaskRepository(db_path)),
    ]
    barrier = Barrier(2)
    results = [
        _execution_result(result_commit="commit-a"),
        _execution_result(result_commit="commit-b"),
    ]

    def complete_with_result(
        scheduler_for_worker: TaskScheduler,
        result: TaskExecutionResult,
    ) -> Task | ValueError:
        barrier.wait(timeout=5)
        try:
            return scheduler_for_worker.complete_task(task.task_id, result)
        except ValueError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(complete_with_result, schedulers[index], results[index])
            for index in range(2)
        ]
        outcomes = [future.result(timeout=10) for future in futures]

    successes = [outcome for outcome in outcomes if isinstance(outcome, Task)]
    conflicts = [outcome for outcome in outcomes if isinstance(outcome, ValueError)]
    stored = repository.get_task(task.task_id)
    assert len(successes) == 1
    assert len(conflicts) == 1
    assert stored.status is TaskStatus.COMPLETED
    assert stored.result_commit in {"commit-a", "commit-b"}


def test_parent_completion_releases_waiting_child_and_inherits_branch(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(
        repository,
        "child",
        depends_on=[parent.task_id],
        branch_source_task_id=parent.task_id,
    )
    assert child.status is TaskStatus.WAITING
    assert scheduler.claim_task(parent.task_id) is not None

    scheduler.complete_task(parent.task_id, _execution_result())

    released = repository.get_task(child.task_id)
    assert released.status is TaskStatus.READY
    assert released.base_branch == "feature/parent"
    assert released.base_commit == "commit-parent"


def test_inherited_branch_and_commit_remain_pinned_after_parent_changes(
    db_path,
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(
        repository,
        "child",
        depends_on=[parent.task_id],
        branch_source_task_id=parent.task_id,
    )
    scheduler.claim_task(parent.task_id)
    scheduler.complete_task(parent.task_id, _execution_result())

    with get_connection(db_path) as connection:
        connection.execute(
            "UPDATE tasks SET result_branch = ?, result_commit = ? WHERE task_id = ?",
            ("feature/changed", "commit-changed", parent.task_id),
        )

    pinned_child = repository.get_task(child.task_id)
    assert pinned_child.base_branch == "feature/parent"
    assert pinned_child.base_commit == "commit-parent"


def test_child_waits_until_all_dependencies_are_satisfied(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    first_parent = _create_task(repository, "first parent")
    second_parent = _create_task(repository, "second parent")
    child = _create_task(
        repository,
        "child",
        depends_on=[first_parent.task_id, second_parent.task_id],
    )

    scheduler.claim_task(first_parent.task_id)
    scheduler.complete_task(first_parent.task_id, _execution_result())
    assert repository.get_task(child.task_id).status is TaskStatus.WAITING

    scheduler.claim_task(second_parent.task_id)
    scheduler.complete_task(
        second_parent.task_id,
        _execution_result(
            result_branch="feature/second",
            result_commit="commit-second",
            pr_url="https://example.test/pull/second",
        ),
    )
    assert repository.get_task(child.task_id).status is TaskStatus.READY


def test_completion_without_valid_acceptance_result_is_rejected(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    task = _create_task(repository, "task")
    scheduler.claim_task(task.task_id)

    with pytest.raises(ValueError, match="tests must pass"):
        scheduler.complete_task(task.task_id, _execution_result(tests_passed=False))

    assert repository.get_task(task.task_id).status is TaskStatus.RUNNING


def test_completion_requires_running_status(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    task = _create_task(repository, "task")

    with pytest.raises(ValueError, match="must be RUNNING"):
        scheduler.complete_task(task.task_id, _execution_result())

    assert repository.get_task(task.task_id).status is TaskStatus.READY


def test_failed_parent_blocks_its_child(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])
    scheduler.claim_task(parent.task_id)

    scheduler.fail_task(parent.task_id, "tests failed")

    blocked_child = repository.get_task(child.task_id)
    assert blocked_child.status is TaskStatus.BLOCKED
    assert parent.task_id in blocked_child.error_message
    assert "tests failed" in blocked_child.error_message


def test_failure_propagates_through_multiple_dependency_levels(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])
    grandchild = _create_task(repository, "grandchild", depends_on=[child.task_id])
    scheduler.claim_task(parent.task_id)

    scheduler.fail_task(parent.task_id, "parent failed")

    assert repository.get_task(child.task_id).status is TaskStatus.BLOCKED
    assert repository.get_task(grandchild.task_id).status is TaskStatus.BLOCKED


def test_failure_reconciliation_blocks_chain_and_preserves_unrelated_task(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    task_a = _create_task(repository, "Task A")
    task_b = _create_task(repository, "Task B", depends_on=[task_a.task_id])
    task_c = _create_task(repository, "Task C", depends_on=[task_b.task_id])
    unrelated = _create_task(repository, "Independent task")
    repository.claim_task(task_a.task_id)

    repository.transition_task(
        task_a.task_id,
        TaskStatus.FAILED,
        error_message="worker stopped before propagating failure",
    )

    recovered = scheduler.reconcile_waiting_tasks()

    assert {task.task_id for task in recovered} == {task_b.task_id, task_c.task_id}
    assert repository.get_task(task_a.task_id).status is TaskStatus.FAILED
    assert repository.get_task(task_b.task_id).status is TaskStatus.BLOCKED
    assert repository.get_task(task_c.task_id).status is TaskStatus.BLOCKED
    assert repository.get_task(unrelated.task_id).status is TaskStatus.READY
    assert repository.claim_task(task_b.task_id) is None
    assert repository.claim_task(task_c.task_id) is None
    assert scheduler.reconcile_waiting_tasks() == []


@pytest.mark.parametrize("parent_status", [TaskStatus.WAITING, TaskStatus.READY])
def test_cancelling_waiting_or_ready_parent_blocks_descendants(
    scheduler: TaskScheduler,
    repository: TaskRepository,
    parent_status: TaskStatus,
) -> None:
    if parent_status is TaskStatus.WAITING:
        prerequisite = _create_task(repository, "prerequisite")
        parent = _create_task(
            repository,
            "parent",
            depends_on=[prerequisite.task_id],
        )
    else:
        parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])

    scheduler.cancel_task(parent.task_id)

    assert repository.get_task(parent.task_id).status is TaskStatus.CANCELLED
    assert repository.get_task(child.task_id).status is TaskStatus.BLOCKED


def test_duplicate_completion_event_is_safe(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])
    scheduler.claim_task(parent.task_id)
    result = _execution_result()

    first_result = scheduler.complete_task(parent.task_id, result)
    replay_result = scheduler.complete_task(parent.task_id, result)

    assert first_result == replay_result
    assert repository.get_task(child.task_id).status is TaskStatus.READY
    assert len(repository.get_dependents(parent.task_id)) == 1


def test_conflicting_completion_event_does_not_overwrite_terminal_result(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    task = _create_task(repository, "task")
    scheduler.claim_task(task.task_id)
    scheduler.complete_task(task.task_id, _execution_result())

    with pytest.raises(ValueError, match="Conflicting completion"):
        scheduler.complete_task(
            task.task_id,
            _execution_result(result_commit="different-commit"),
        )

    stored = repository.get_task(task.task_id)
    assert stored.status is TaskStatus.COMPLETED
    assert stored.result_commit == "commit-parent"


def test_invalid_status_transitions_are_rejected(
    repository: TaskRepository,
    scheduler: TaskScheduler,
) -> None:
    task = _create_task(repository, "task")

    with pytest.raises(ValueError, match="Invalid task status transition"):
        repository.transition_task(task.task_id, TaskStatus.COMPLETED)
    assert scheduler.claim_task(task.task_id).status is TaskStatus.RUNNING
    with pytest.raises(ValueError, match="Invalid task status transition"):
        repository.transition_task(task.task_id, TaskStatus.CANCELLED)

    scheduler.fail_task(task.task_id, "failed")
    with pytest.raises(ValueError, match="Invalid task status transition"):
        repository.transition_task(task.task_id, TaskStatus.READY)


def test_reconciliation_releases_eligible_waiting_task(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(
        repository,
        "child",
        depends_on=[parent.task_id],
        branch_source_task_id=parent.task_id,
    )
    repository.claim_task(parent.task_id)
    repository.complete_task(parent.task_id, _execution_result())

    updated = scheduler.reconcile_waiting_tasks()

    assert [task.task_id for task in updated] == [child.task_id]
    released_child = repository.get_task(child.task_id)
    assert released_child.status is TaskStatus.READY
    assert released_child.base_branch == "feature/parent"
    assert released_child.base_commit == "commit-parent"


def test_reconciliation_blocks_waiting_task_with_failed_dependency(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])
    repository.claim_task(parent.task_id)
    repository.transition_task(
        parent.task_id,
        TaskStatus.FAILED,
        error_message="interrupted failure update",
    )

    updated = scheduler.reconcile_waiting_tasks()

    assert [task.task_id for task in updated] == [child.task_id]
    assert repository.get_task(child.task_id).status is TaskStatus.BLOCKED


def test_reconciliation_propagates_failure_through_multiple_levels(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])
    grandchild = _create_task(repository, "grandchild", depends_on=[child.task_id])
    repository.claim_task(parent.task_id)
    repository.transition_task(
        parent.task_id,
        TaskStatus.FAILED,
        error_message="interrupted failure update",
    )

    updated = scheduler.reconcile_waiting_tasks()

    assert {task.task_id for task in updated} == {child.task_id, grandchild.task_id}
    assert len(updated) == 2
    assert repository.get_task(child.task_id).status is TaskStatus.BLOCKED
    assert repository.get_task(grandchild.task_id).status is TaskStatus.BLOCKED


def test_reconciliation_is_idempotent(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", depends_on=[parent.task_id])
    repository.claim_task(parent.task_id)
    repository.complete_task(parent.task_id, _execution_result())

    first_pass = scheduler.reconcile_waiting_tasks()
    second_pass = scheduler.reconcile_waiting_tasks()

    assert [task.task_id for task in first_pass] == [child.task_id]
    assert second_pass == []
    assert repository.get_task(child.task_id).status is TaskStatus.READY


def test_failure_does_not_change_unrelated_waiting_tasks(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    failing_parent = _create_task(repository, "failing parent")
    dependent = _create_task(
        repository,
        "dependent",
        depends_on=[failing_parent.task_id],
    )
    unrelated_parent = _create_task(repository, "unrelated parent")
    unrelated = _create_task(
        repository,
        "unrelated child",
        depends_on=[unrelated_parent.task_id],
    )
    scheduler.claim_task(failing_parent.task_id)

    scheduler.fail_task(failing_parent.task_id, "expected failure")

    assert repository.get_task(dependent.task_id).status is TaskStatus.BLOCKED
    assert repository.get_task(unrelated.task_id).status is TaskStatus.WAITING


def test_reconciliation_does_not_reset_running_tasks(
    scheduler: TaskScheduler,
    repository: TaskRepository,
) -> None:
    task = _create_task(repository, "claimed task")
    repository.claim_task(task.task_id)

    assert scheduler.reconcile_waiting_tasks() == []
    assert repository.get_task(task.task_id).status is TaskStatus.RUNNING
