"""Run the complete Task A -> Task B local Git dependency demonstration."""

import subprocess
import sys
import tempfile
from pathlib import Path

from e1_dependencies.demo_actions import DEMO_REPOSITORY_ID, INITIAL_DEMO_FILES
from e1_dependencies.executor import TaskExecutor
from e1_dependencies.git_client import GitClient
from e1_dependencies.models import Task, TaskCreate, TaskStatus
from e1_dependencies.repository import TaskRepository
from e1_dependencies.scheduler import TaskScheduler


def main() -> int:
    try:
        _run_demonstration()
    except Exception as error:
        print(f"DEMONSTRATION FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


def _run_demonstration() -> None:
    with tempfile.TemporaryDirectory(prefix="physarum-e1-demo-") as temporary_directory:
        root = Path(temporary_directory)
        repository_path = root / "demo-repository"
        git_client = GitClient(
            {DEMO_REPOSITORY_ID: repository_path},
            root / "worktrees",
        )
        main_commit = git_client.initialize_repository(
            DEMO_REPOSITORY_ID,
            INITIAL_DEMO_FILES,
        )
        task_repository = TaskRepository(root / "tasks.sqlite3")
        scheduler = TaskScheduler(task_repository)
        executor = TaskExecutor(scheduler, git_client)

        task_a = task_repository.create_task(
            TaskCreate(
                description="Add a salary column to the employee schema",
                repository=DEMO_REPOSITORY_ID,
            )
        )
        task_b = task_repository.create_task(
            TaskCreate(
                description="Implement an employee salary API",
                repository=DEMO_REPOSITORY_ID,
                depends_on=[task_a.task_id],
                branch_source_task_id=task_a.task_id,
            )
        )
        _require(task_a.status is TaskStatus.READY, "Task A must start READY")
        _require(task_b.status is TaskStatus.WAITING, "Task B must start WAITING")
        print(f"Task A initial status: {task_a.status.value}")
        print(f"Task B initial status: {task_b.status.value}")

        premature_result = executor.execute_task(task_b.task_id, "implement_salary_api")
        _require(premature_result is None, "Task B must not run before Task A completes")
        _require(
            task_repository.get_task(task_b.task_id).status is TaskStatus.WAITING,
            "Premature execution must leave Task B waiting",
        )
        print("Premature Task B execution: correctly rejected while WAITING")

        completed_a = _execute_and_require(
            executor,
            task_a.task_id,
            "add_salary_column",
            "Task A",
        )
        _require(completed_a.tests_passed is True, "Task A tests must pass")
        _require(completed_a.result_branch is not None, "Task A branch must be recorded")
        _require(completed_a.result_commit is not None, "Task A commit must be recorded")
        print(
            f"Task A: {completed_a.status.value}, branch={completed_a.result_branch}, "
            f"commit={completed_a.result_commit}, tests_passed={completed_a.tests_passed}"
        )
        print(f"Task A simulated PR: {completed_a.pr_url}")

        released_b = task_repository.get_task(task_b.task_id)
        _require(released_b.status is TaskStatus.READY, "Task B must become READY")
        _require(
            released_b.base_branch == completed_a.result_branch,
            "Task B must inherit Task A's result branch",
        )
        _require(
            released_b.base_commit == completed_a.result_commit,
            "Task B must pin Task A's result commit",
        )
        print(
            f"Task B released: {released_b.status.value}, inherited branch="
            f"{released_b.base_branch}, pinned commit={released_b.base_commit}"
        )

        completed_b = _execute_and_require(
            executor,
            task_b.task_id,
            "implement_salary_api",
            "Task B",
        )
        _require(completed_b.tests_passed is True, "Task B tests must pass")
        _require(completed_b.result_commit is not None, "Task B commit must be recorded")
        _require(
            git_client.is_ancestor(
                DEMO_REPOSITORY_ID,
                completed_a.result_commit,
                completed_b.result_commit,
            ),
            "Task A's result commit must be an ancestor of Task B's result commit",
        )
        schema = _git_show(repository_path, completed_b.result_commit, "schema.sql")
        api_source = _git_show(repository_path, completed_b.result_commit, "salary_api.py")
        _require("salary REAL" in schema, "Task B commit must include the schema change")
        _require(
            "/employees/{employee_id}/salary" in api_source,
            "Task B commit must include the salary API",
        )
        _require(
            git_client.resolve_commit(DEMO_REPOSITORY_ID, "main") == main_commit,
            "The original main branch must remain unchanged",
        )
        main_schema = _git_show(repository_path, main_commit, "schema.sql")
        _require("salary" not in main_schema, "The original main schema must not change")

        final_a = task_repository.get_task(task_a.task_id)
        final_b = task_repository.get_task(task_b.task_id)
        _require(final_a.status is TaskStatus.COMPLETED, "Task A must be completed")
        _require(final_b.status is TaskStatus.COMPLETED, "Task B must be completed")
        print(
            f"Task B: {completed_b.status.value}, branch={completed_b.result_branch}, "
            f"commit={completed_b.result_commit}, tests_passed={completed_b.tests_passed}"
        )
        print(f"Task B simulated PR: {completed_b.pr_url}")
        print("Verified: Task A commit is an ancestor of Task B's commit.")
        print("Verified: Task B commit contains the salary schema and API changes.")
        print("Verified: main remains at its original commit.")
        print("DEMONSTRATION PASSED: both dependent tasks completed successfully.")


def _execute_and_require(
    executor: TaskExecutor,
    task_id: str,
    action_id: str,
    label: str,
) -> Task:
    task = executor.execute_task(task_id, action_id)
    _require(task is not None, f"{label} must be claimable")
    _require(task.status is TaskStatus.COMPLETED, f"{label} must complete successfully")
    return task


def _git_show(repository_path: Path, commit: str, file_path: str) -> str:
    result = subprocess.run(
        ["git", "show", f"{commit}:{file_path}"],
        cwd=repository_path,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        shell=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Could not read the demonstrated Git commit")
    return result.stdout


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


if __name__ == "__main__":
    raise SystemExit(main())
