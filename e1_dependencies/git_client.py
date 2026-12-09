"""Safe local Git operations for isolated demonstration task worktrees."""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Mapping, Sequence
from uuid import uuid4


class GitClientError(RuntimeError):
    """Raised when a configured local Git operation cannot be completed."""


class GitClient:
    """Run Git against an explicit mapping of trusted local repository IDs."""

    def __init__(
        self,
        repositories: Mapping[str, str | Path],
        worktree_root: str | Path,
        *,
        command_timeout: float = 30.0,
    ) -> None:
        if command_timeout <= 0:
            raise ValueError("command_timeout must be positive")

        self._protected_root = Path(__file__).resolve().parents[2]
        self._repositories = {
            repository_id: self._resolve_safe_path(path)
            for repository_id, path in repositories.items()
        }
        self._worktree_root = self._resolve_safe_path(worktree_root)
        self._worktree_root.mkdir(parents=True, exist_ok=True)
        self._command_timeout = command_timeout
        self._active_worktrees: set[tuple[str, Path]] = set()

    def initialize_repository(
        self,
        repository_id: str,
        initial_files: Mapping[str, str],
    ) -> str:
        """Create a fresh local demo repository with a committed initial tree."""
        repository_path = self._configured_path(repository_id)
        if repository_path.exists() and any(repository_path.iterdir()):
            raise GitClientError("Demonstration repository directory is not empty")

        repository_path.mkdir(parents=True, exist_ok=True)
        self._run(
            ["git", "init", "--template=", "--initial-branch=main"],
            cwd=repository_path,
        )
        self._run(
            ["git", "config", "--local", "user.name", "Physarum Demo"],
            cwd=repository_path,
        )
        self._run(
            ["git", "config", "--local", "user.email", "physarum-demo@example.invalid"],
            cwd=repository_path,
        )
        self._run(
            ["git", "config", "--local", "commit.gpgsign", "false"],
            cwd=repository_path,
        )
        hooks_path = repository_path / ".git" / "physarum-disabled-hooks"
        hooks_path.mkdir(parents=True, exist_ok=True)
        self._run(
            ["git", "config", "--local", "core.hooksPath", str(hooks_path)],
            cwd=repository_path,
        )
        self._write_initial_files(repository_path, initial_files)
        self._run(["git", "add", "--all"], cwd=repository_path)
        self._run(
            ["git", "commit", "-m", "Initialize local demonstration repository"],
            cwd=repository_path,
        )
        return self.resolve_commit(repository_id, "main")

    def resolve_commit(self, repository_id: str, ref: str) -> str:
        """Resolve a branch or commit expression to a full commit hash."""
        repository_path = self._repository_path(repository_id)
        result = self._run(
            ["git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
            cwd=repository_path,
        )
        commit_hash = result.stdout.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", commit_hash):
            raise GitClientError("Git returned an invalid commit hash")
        return commit_hash

    def create_task_branch(
        self,
        repository_id: str,
        task_id: str,
        base_commit: str,
    ) -> str:
        """Create a unique task branch from the specified commit."""
        if not re.fullmatch(r"[A-Za-z0-9-]+", task_id):
            raise GitClientError("Task ID contains unsupported branch-name characters")
        repository_path = self._repository_path(repository_id)
        commit_hash = self.resolve_commit(repository_id, base_commit)
        branch_name = f"physarum-task/{task_id}"
        self._run(
            ["git", "branch", "--", branch_name, commit_hash],
            cwd=repository_path,
        )
        return branch_name

    def create_worktree(self, repository_id: str, branch_name: str) -> Path:
        """Check out a task branch in a fresh, client-owned worktree directory."""
        repository_path = self._repository_path(repository_id)
        self._run(
            ["git", "check-ref-format", "--branch", branch_name],
            cwd=repository_path,
        )
        worktree_path = self._worktree_root / f"task-{uuid4().hex}"
        self._run(
            ["git", "worktree", "add", str(worktree_path), branch_name],
            cwd=repository_path,
        )
        resolved_worktree = worktree_path.resolve()
        self._active_worktrees.add((repository_id, resolved_worktree))
        return resolved_worktree

    def stage_and_commit(self, worktree_path: str | Path, message: str) -> None:
        """Stage and commit changes in a worktree owned by this client."""
        _, worktree = self._owned_worktree(worktree_path)
        if not message.strip():
            raise GitClientError("Commit message must not be empty")

        self._run(["git", "add", "--all"], cwd=worktree)
        diff = self._run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=worktree,
            accepted_returncodes=(0, 1),
        )
        if diff.returncode == 0:
            raise GitClientError("Coding action produced no changes to commit")

        self._run(["git", "commit", "-m", message], cwd=worktree)

    def get_current_branch(self, worktree_path: str | Path) -> str:
        """Return the checked-out branch for an owned task worktree."""
        _, worktree = self._owned_worktree(worktree_path)
        result = self._run(["git", "branch", "--show-current"], cwd=worktree)
        branch_name = result.stdout.strip()
        if not branch_name:
            raise GitClientError("Task worktree is not on a branch")
        return branch_name

    def get_commit_hash(self, repository_id: str, worktree_path: str | Path) -> str:
        """Return the current commit hash for an owned task worktree."""
        _, worktree = self._owned_worktree(worktree_path, repository_id=repository_id)
        result = self._run(["git", "rev-parse", "HEAD"], cwd=worktree)
        commit_hash = result.stdout.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", commit_hash):
            raise GitClientError("Git returned an invalid commit hash")
        return commit_hash

    def is_ancestor(self, repository_id: str, ancestor: str, descendant: str) -> bool:
        """Check whether ancestor is an ancestor commit of descendant."""
        repository_path = self._repository_path(repository_id)
        ancestor_hash = self.resolve_commit(repository_id, ancestor)
        descendant_hash = self.resolve_commit(repository_id, descendant)
        result = self._run(
            ["git", "merge-base", "--is-ancestor", ancestor_hash, descendant_hash],
            cwd=repository_path,
            accepted_returncodes=(0, 1),
        )
        return result.returncode == 0

    def cleanup_worktree(self, repository_id: str, worktree_path: str | Path) -> None:
        """Remove only a task worktree created and tracked by this client."""
        _, worktree = self._owned_worktree(worktree_path, repository_id=repository_id)
        repository_path = self._configured_path(repository_id)
        remove_error: GitClientError | None = None
        if repository_path.exists():
            try:
                self._run(
                    ["git", "worktree", "remove", "--force", str(worktree)],
                    cwd=repository_path,
                )
            except GitClientError as exc:
                remove_error = exc

        if worktree.exists():
            try:
                shutil.rmtree(worktree)
            except OSError as exc:
                raise GitClientError("Could not remove task worktree directory") from exc

        if repository_path.exists():
            self._run(["git", "worktree", "prune"], cwd=repository_path)
        elif remove_error is not None:
            raise remove_error

        self._active_worktrees.remove((repository_id, worktree))

    def _repository_path(self, repository_id: str) -> Path:
        repository_path = self._configured_path(repository_id)
        if not repository_path.is_dir():
            raise GitClientError(f"Configured repository is unavailable: {repository_id}")
        result = self._run(["git", "rev-parse", "--show-toplevel"], cwd=repository_path)
        git_root = Path(result.stdout.strip()).resolve()
        if git_root != repository_path:
            raise GitClientError("Configured path is not the root of its Git repository")
        return repository_path

    def _configured_path(self, repository_id: str) -> Path:
        try:
            return self._repositories[repository_id]
        except KeyError as exc:
            raise GitClientError(f"Unknown repository identifier: {repository_id}") from exc

    def _owned_worktree(
        self,
        worktree_path: str | Path,
        *,
        repository_id: str | None = None,
    ) -> tuple[str, Path]:
        path = Path(worktree_path).resolve()
        if path.parent != self._worktree_root:
            raise GitClientError("Worktree path is outside the configured task directory")
        for active_repository_id, active_path in self._active_worktrees:
            if active_path == path and (
                repository_id is None or repository_id == active_repository_id
            ):
                return active_repository_id, path
        raise GitClientError("Worktree was not created by this Git client")

    def _resolve_safe_path(self, path: str | Path) -> Path:
        resolved = Path(path).resolve()
        if (
            resolved == self._protected_root
            or resolved.is_relative_to(self._protected_root)
            or self._protected_root.is_relative_to(resolved)
        ):
            raise GitClientError("Configured Git path overlaps the assignment workspace")
        return resolved

    @staticmethod
    def _write_initial_files(repository_path: Path, files: Mapping[str, str]) -> None:
        root = repository_path.resolve()
        for relative_name, content in files.items():
            target = (root / relative_name).resolve()
            if target == root or not target.is_relative_to(root):
                raise GitClientError("Initial file path escapes the demo repository")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")

    def _run(
        self,
        arguments: Sequence[str],
        *,
        cwd: Path,
        accepted_returncodes: tuple[int, ...] = (0,),
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(
                list(arguments),
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=self._command_timeout,
                shell=False,
                check=False,
            )
        except FileNotFoundError as exc:
            raise GitClientError("Git executable was not found") from exc
        except subprocess.TimeoutExpired as exc:
            raise GitClientError("Git command timed out") from exc
        if result.returncode not in accepted_returncodes:
            detail = " ".join((result.stderr or result.stdout).split())[:400]
            operation = arguments[1] if len(arguments) > 1 else "command"
            message = f"Git {operation} failed"
            if detail:
                message += f": {detail}"
            raise GitClientError(message)
        return result
