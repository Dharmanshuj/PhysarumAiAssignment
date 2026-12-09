"""Execute trusted local coding actions in isolated Git task worktrees."""

import re
import subprocess
import sys
from pathlib import Path
from typing import Mapping

from e1_dependencies.demo_actions import ACTION_REGISTRY, CodingAction
from e1_dependencies.git_client import GitClient
from e1_dependencies.models import Task, TaskExecutionResult
from e1_dependencies.scheduler import TaskScheduler


class TaskExecutorError(RuntimeError):
    """Raised when execution or post-commit result recording cannot finish."""


class TaskExecutor:
    """Claim tasks and run only explicitly registered local demonstration actions."""

    def __init__(
        self,
        scheduler: TaskScheduler,
        git_client: GitClient,
        *,
        action_registry: Mapping[str, CodingAction] | None = None,
        test_timeout: float = 120.0,
    ) -> None:
        if test_timeout <= 0:
            raise ValueError("test_timeout must be positive")
        self.scheduler = scheduler
        self.git_client = git_client
        self._actions = dict(ACTION_REGISTRY if action_registry is None else action_registry)
        self._test_timeout = test_timeout

    @property
    def action_ids(self) -> frozenset[str]:
        """Return the trusted action identifiers accepted by this executor."""
        return frozenset(self._actions)

    def execute_task(self, task_id: str, action_id: str) -> Task | None:
        """Claim and execute a task; return None if it is not READY."""
        task = self.scheduler.claim_task(task_id)
        if task is None:
            return None

        worktree: Path | None = None
        commit_created = False
        try:
            action = self._actions.get(action_id)
            if action is None:
                raise TaskExecutorError("Unknown coding action")

            base_commit = task.base_commit or self.git_client.resolve_commit(
                task.repository,
                task.base_branch,
            )
            branch_name = self.git_client.create_task_branch(
                task.repository,
                task.task_id,
                base_commit,
            )
            worktree = self.git_client.create_worktree(task.repository, branch_name)

            action(worktree)
            self._run_tests(worktree)

            self.git_client.stage_and_commit(
                worktree,
                f"Run registered demo action: {action_id}",
            )
            commit_created = True
            branch = self.git_client.get_current_branch(worktree)
            commit_hash = self.git_client.get_commit_hash(task.repository, worktree)
            result = TaskExecutionResult(
                tests_passed=True,
                result_branch=branch,
                result_commit=commit_hash,
                pr_url=f"local-pr://{task.task_id}",
            )
            return self.scheduler.complete_task(task.task_id, result)
        except Exception as exc:
            if commit_created:
                raise TaskExecutorError(
                    "A local Git commit was created, but task completion recording did not "
                    "finish. Inspect the task state and commit before retrying; execution "
                    "will not be repeated automatically."
                ) from exc

            return self.scheduler.fail_task(task.task_id, _sanitize_error(exc, worktree))
        finally:
            if worktree is not None:
                self.git_client.cleanup_worktree(task.repository, worktree)

    def _run_tests(self, worktree: Path) -> None:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-q"],
                cwd=worktree,
                capture_output=True,
                text=True,
                timeout=self._test_timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TaskExecutorError("Demo test suite timed out") from exc
        except OSError as exc:
            raise TaskExecutorError("Could not start the demo test suite") from exc

        if result.returncode != 0:
            output = result.stdout or result.stderr
            raise TaskExecutorError(f"Demo test suite failed: {_sanitize_output(output, worktree)}")


def _sanitize_error(error: Exception, worktree: Path | None) -> str:
    message = _sanitize_output(str(error), worktree)
    if not message:
        message = "Task execution failed"
    return f"{type(error).__name__}: {message}"


def _sanitize_output(value: str, worktree: Path | None) -> str:
    output = " ".join(value.split())
    if worktree is not None:
        output = output.replace(str(worktree), "<task-worktree>")
    output = re.sub(
        r"""(?i)(?:\b[a-z]:[\\/]|\\\\)[^"'<>:|?*\r\n]*""",
        "<local-path>",
        output,
    )
    return output[:500]
