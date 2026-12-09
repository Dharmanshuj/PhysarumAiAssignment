"""Tests for the deterministic local task executor."""

import subprocess
from pathlib import Path

import pytest

from e1_dependencies.demo_actions import DEMO_REPOSITORY_ID, INITIAL_DEMO_FILES
from e1_dependencies.executor import TaskExecutor, TaskExecutorError
from e1_dependencies.git_client import GitClient
from e1_dependencies.models import Task, TaskCreate, TaskExecutionResult, TaskStatus
from e1_dependencies.repository import TaskRepository
from e1_dependencies.scheduler import TaskScheduler


@pytest.fixture
def executor_environment(tmp_path: Path):
    repository_path = tmp_path / "employee-demo"
    worktree_root = tmp_path / "worktrees"
    git_client = GitClient(
        {DEMO_REPOSITORY_ID: repository_path},
        worktree_root,
    )
    main_commit = git_client.initialize_repository(
        DEMO_REPOSITORY_ID,
        INITIAL_DEMO_FILES,
    )
    repository = TaskRepository(tmp_path / "tasks.sqlite3")
    scheduler = TaskScheduler(repository)
    executor = TaskExecutor(scheduler, git_client)
    return {
        "executor": executor,
        "git_client": git_client,
        "repository": repository,
        "repository_path": repository_path,
        "worktree_root": worktree_root,
        "main_commit": main_commit,
    }


def _create_task(
    repository: TaskRepository,
    description: str,
    *,
    repository_id: str = DEMO_REPOSITORY_ID,
    dependencies: list[str] | None = None,
    branch_source: str | None = None,
) -> Task:
    return repository.create_task(
        TaskCreate(
            description=description,
            repository=repository_id,
            depends_on=dependencies or [],
            branch_source_task_id=branch_source,
        )
    )


def _completed_task(
    executor: TaskExecutor,
    task_id: str,
    action_id: str,
) -> Task:
    task = executor.execute_task(task_id, action_id)
    assert task is not None
    return task


def _git_show(repository_path: Path, commit: str, file_path: str) -> str:
    result = subprocess.run(
        ["git", "show", f"{commit}:{file_path}"],
        cwd=repository_path,
        capture_output=True,
        text=True,
        check=True,
        shell=False,
    )
    return result.stdout


def test_independent_task_executes_and_returns_simulated_pr_reference(
    executor_environment,
) -> None:
    repository = executor_environment["repository"]
    executor = executor_environment["executor"]
    task = _create_task(repository, "A description is not executable input")

    completed = _completed_task(executor, task.task_id, "add_salary_column")

    assert completed.status is TaskStatus.COMPLETED
    assert completed.tests_passed is True
    assert completed.result_branch == f"physarum-task/{task.task_id}"
    assert completed.result_commit
    assert completed.pr_url == f"local-pr://{task.task_id}"
    assert list(executor_environment["worktree_root"].iterdir()) == []


def test_waiting_task_is_not_executed_before_parent_completes(
    executor_environment,
) -> None:
    repository = executor_environment["repository"]
    executor = executor_environment["executor"]
    parent = _create_task(repository, "Task A")
    child = _create_task(
        repository,
        "Task B",
        dependencies=[parent.task_id],
        branch_source=parent.task_id,
    )

    result = executor.execute_task(child.task_id, "implement_salary_api")

    assert result is None
    assert repository.get_task(child.task_id).status is TaskStatus.WAITING


def test_task_a_and_task_b_inherit_real_git_commit(
    executor_environment,
) -> None:
    repository = executor_environment["repository"]
    executor = executor_environment["executor"]
    git_client = executor_environment["git_client"]
    repository_path = executor_environment["repository_path"]
    main_commit = executor_environment["main_commit"]

    task_a = _create_task(repository, "Add the salary column")
    task_b = _create_task(
        repository,
        "Implement salary API",
        dependencies=[task_a.task_id],
        branch_source=task_a.task_id,
    )
    assert task_a.status is TaskStatus.READY
    assert task_b.status is TaskStatus.WAITING
    assert executor.execute_task(task_b.task_id, "implement_salary_api") is None

    completed_a = _completed_task(executor, task_a.task_id, "add_salary_column")
    released_b = repository.get_task(task_b.task_id)
    assert completed_a.status is TaskStatus.COMPLETED
    assert released_b.status is TaskStatus.READY
    assert released_b.base_commit == completed_a.result_commit

    task_a_advance_worktree = git_client.create_worktree(
        DEMO_REPOSITORY_ID,
        completed_a.result_branch,
    )
    try:
        (task_a_advance_worktree / "later-change.txt").write_text(
            "advance parent branch after release\n",
            encoding="utf-8",
        )
        git_client.stage_and_commit(task_a_advance_worktree, "Advance parent branch")
    finally:
        git_client.cleanup_worktree(DEMO_REPOSITORY_ID, task_a_advance_worktree)
    assert (
        git_client.resolve_commit(DEMO_REPOSITORY_ID, completed_a.result_branch)
        != released_b.base_commit
    )

    completed_b = _completed_task(executor, task_b.task_id, "implement_salary_api")

    assert completed_b.status is TaskStatus.COMPLETED
    assert completed_b.base_commit == completed_a.result_commit
    assert git_client.is_ancestor(
        DEMO_REPOSITORY_ID,
        completed_a.result_commit,
        completed_b.result_commit,
    )
    schema_at_b = _git_show(repository_path, completed_b.result_commit, "schema.sql")
    api_at_b = _git_show(repository_path, completed_b.result_commit, "salary_api.py")
    assert "salary REAL" in schema_at_b
    assert "/employees/{employee_id}/salary" in api_at_b
    assert git_client.resolve_commit(DEMO_REPOSITORY_ID, "main") == main_commit
    assert "salary" not in _git_show(repository_path, main_commit, "schema.sql")
    assert list(executor_environment["worktree_root"].iterdir()) == []


def test_failed_coding_action_fails_task_and_blocks_dependents(
    executor_environment,
) -> None:
    repository = executor_environment["repository"]
    scheduler = executor_environment["executor"].scheduler

    def fail_action(worktree: Path) -> None:
        raise RuntimeError("simulated coding action failure")

    executor = TaskExecutor(
        scheduler,
        executor_environment["git_client"],
        action_registry={"test_failure": fail_action},
    )
    parent = _create_task(repository, "parent")
    child = _create_task(repository, "child", dependencies=[parent.task_id])

    failed = executor.execute_task(parent.task_id, "test_failure")

    assert failed.status is TaskStatus.FAILED
    assert "simulated coding action failure" in failed.error_message
    assert repository.get_task(child.task_id).status is TaskStatus.BLOCKED
    assert list(executor_environment["worktree_root"].iterdir()) == []


@pytest.mark.parametrize(
    "private_path",
    [
        r"C:\Users\Private Folder\repository\secret.txt",
        r"C:/Users/Private Folder/repository/secret.txt",
        r"\\server\Private Folder\repository\secret.txt",
    ],
)
def test_failed_task_error_redacts_windows_paths_containing_spaces(
    executor_environment,
    private_path: str,
) -> None:
    repository = executor_environment["repository"]
    scheduler = executor_environment["executor"].scheduler

    def fail_with_path(worktree: Path) -> None:
        raise RuntimeError(f"coding action failed at {private_path}")

    executor = TaskExecutor(
        scheduler,
        executor_environment["git_client"],
        action_registry={"path_failure": fail_with_path},
    )
    task = _create_task(repository, "Failure with a private path")

    failed = executor.execute_task(task.task_id, "path_failure")

    assert failed.status is TaskStatus.FAILED
    assert "<local-path>" in failed.error_message
    assert "Private Folder" not in failed.error_message
    assert "secret.txt" not in failed.error_message


def test_failed_demo_tests_prevent_completion_and_cleanup_worktree(
    executor_environment,
) -> None:
    repository = executor_environment["repository"]
    scheduler = executor_environment["executor"].scheduler

    def failing_tests_action(worktree: Path) -> None:
        (worktree / "test_forced_failure.py").write_text(
            "def test_forced_failure():\n    assert False, 'simulated test failure'\n",
            encoding="utf-8",
        )

    executor = TaskExecutor(
        scheduler,
        executor_environment["git_client"],
        action_registry={"failing_tests": failing_tests_action},
    )
    task = _create_task(repository, "Task with failing tests")

    failed = executor.execute_task(task.task_id, "failing_tests")

    assert failed.status is TaskStatus.FAILED
    assert "Demo test suite failed" in failed.error_message
    assert failed.result_commit is None
    assert failed.pr_url is None
    assert list(executor_environment["worktree_root"].iterdir()) == []


@pytest.mark.parametrize(
    ("repository_id", "action_id", "expected_error"),
    [
        ("not-mapped", "add_salary_column", "Unknown repository identifier"),
        (DEMO_REPOSITORY_ID, "not-registered", "Unknown coding action"),
    ],
)
def test_unknown_repository_or_action_fails_task(
    executor_environment,
    repository_id: str,
    action_id: str,
    expected_error: str,
) -> None:
    repository = executor_environment["repository"]
    executor = executor_environment["executor"]
    task = _create_task(repository, "Task", repository_id=repository_id)

    failed = executor.execute_task(task.task_id, action_id)

    assert failed.status is TaskStatus.FAILED
    assert expected_error in failed.error_message


def test_duplicate_execution_does_not_repeat_action(
    executor_environment,
) -> None:
    repository = executor_environment["repository"]
    executor = executor_environment["executor"]
    task = _create_task(repository, "Task")

    completed = _completed_task(executor, task.task_id, "add_salary_column")

    assert executor.execute_task(task.task_id, "add_salary_column") is None
    assert repository.get_task(task.task_id).result_commit == completed.result_commit


def test_completion_recording_failure_does_not_mark_committed_task_failed(
    executor_environment,
    monkeypatch,
) -> None:
    repository = executor_environment["repository"]
    scheduler = executor_environment["executor"].scheduler
    executor = executor_environment["executor"]
    task = _create_task(repository, "Task")

    def fail_recording(task_id: str, result: TaskExecutionResult) -> Task:
        raise RuntimeError("simulated database outage")

    monkeypatch.setattr(scheduler, "complete_task", fail_recording)

    with pytest.raises(TaskExecutorError, match="local Git commit was created"):
        executor.execute_task(task.task_id, "add_salary_column")

    assert repository.get_task(task.task_id).status is TaskStatus.RUNNING
    branch = f"physarum-task/{task.task_id}"
    assert executor_environment["git_client"].resolve_commit(DEMO_REPOSITORY_ID, branch)
    assert list(executor_environment["worktree_root"].iterdir()) == []


def test_executor_fails_task_when_base_branch_is_invalid(executor_environment) -> None:
    repository = executor_environment["repository"]
    executor = executor_environment["executor"]
    task = repository.create_task(
        TaskCreate(
            description="Invalid base ref",
            repository=DEMO_REPOSITORY_ID,
            base_branch="missing-branch",
        )
    )

    failed = executor.execute_task(task.task_id, "add_salary_column")

    assert failed.status is TaskStatus.FAILED
    assert "Git rev-parse failed" in failed.error_message


def test_executor_cleans_worktree_after_git_commit_failure(
    executor_environment,
    monkeypatch,
) -> None:
    repository = executor_environment["repository"]
    git_client = executor_environment["git_client"]
    executor = executor_environment["executor"]
    task = _create_task(repository, "Task")

    def fail_commit(*args, **kwargs) -> None:
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(git_client, "stage_and_commit", fail_commit)

    failed = executor.execute_task(task.task_id, "add_salary_column")

    assert failed.status is TaskStatus.FAILED
    assert "simulated commit failure" in failed.error_message
    assert list(executor_environment["worktree_root"].iterdir()) == []
