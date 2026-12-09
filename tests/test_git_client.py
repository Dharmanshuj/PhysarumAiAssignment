"""Tests for local Git operations and worktree safety."""

import subprocess
from pathlib import Path

import pytest

from e1_dependencies.git_client import GitClient, GitClientError


def _client(tmp_path: Path) -> tuple[GitClient, Path, str]:
    repository_path = tmp_path / "demo-repository"
    client = GitClient(
        {"demo": repository_path},
        tmp_path / "task-worktrees",
    )
    initial_commit = client.initialize_repository(
        "demo",
        {"README.txt": "initial state\n"},
    )
    return client, repository_path, initial_commit


def test_initializes_local_repository_with_local_author_config(tmp_path: Path) -> None:
    client, repository_path, initial_commit = _client(tmp_path)

    assert len(initial_commit) in {40, 64}
    assert client.resolve_commit("demo", "main") == initial_commit
    assert (repository_path / "README.txt").read_text(encoding="utf-8") == "initial state\n"

    name = subprocess.run(
        ["git", "config", "--local", "user.name"],
        cwd=repository_path,
        capture_output=True,
        text=True,
        check=True,
        shell=False,
    )
    assert name.stdout.strip() == "Physarum Demo"


def test_branch_creation_from_commit_commit_and_ancestry(tmp_path: Path) -> None:
    client, _, initial_commit = _client(tmp_path)
    branch = client.create_task_branch("demo", "task-a", initial_commit)
    worktree = client.create_worktree("demo", branch)
    try:
        (worktree / "change.txt").write_text("Task A change\n", encoding="utf-8")
        client.stage_and_commit(worktree, "Add Task A change")
        result_commit = client.get_commit_hash("demo", worktree)

        assert client.get_current_branch(worktree) == branch
        assert client.is_ancestor("demo", initial_commit, result_commit)
        assert not client.is_ancestor("demo", result_commit, initial_commit)
    finally:
        client.cleanup_worktree("demo", worktree)


def test_branch_starts_from_the_exact_requested_commit(tmp_path: Path) -> None:
    client, _, initial_commit = _client(tmp_path)
    first_branch = client.create_task_branch("demo", "task-a", initial_commit)
    first_worktree = client.create_worktree("demo", first_branch)
    try:
        (first_worktree / "change.txt").write_text("new base\n", encoding="utf-8")
        client.stage_and_commit(first_worktree, "Advance Task A")
        advanced_commit = client.get_commit_hash("demo", first_worktree)
    finally:
        client.cleanup_worktree("demo", first_worktree)

    second_branch = client.create_task_branch("demo", "task-b", initial_commit)
    second_worktree = client.create_worktree("demo", second_branch)
    try:
        assert client.get_commit_hash("demo", second_worktree) == initial_commit
        assert not (second_worktree / "change.txt").exists()
        assert advanced_commit != initial_commit
    finally:
        client.cleanup_worktree("demo", second_worktree)


def test_cleanup_removes_only_client_owned_worktree(tmp_path: Path) -> None:
    client, _, initial_commit = _client(tmp_path)
    branch = client.create_task_branch("demo", "task-a", initial_commit)
    worktree = client.create_worktree("demo", branch)

    client.cleanup_worktree("demo", worktree)

    assert not worktree.exists()
    with pytest.raises(GitClientError, match="not created by this Git client"):
        client.cleanup_worktree("demo", worktree)


def test_unknown_repository_and_invalid_ref_are_rejected(tmp_path: Path) -> None:
    client, _, _ = _client(tmp_path)

    with pytest.raises(GitClientError, match="Unknown repository"):
        client.resolve_commit("unmapped", "main")
    with pytest.raises(GitClientError, match="rev-parse failed"):
        client.resolve_commit("demo", "missing-branch")


def test_initial_file_path_cannot_escape_repository(tmp_path: Path) -> None:
    client = GitClient(
        {"demo": tmp_path / "demo-repository"},
        tmp_path / "task-worktrees",
    )

    with pytest.raises(GitClientError, match="escapes"):
        client.initialize_repository("demo", {"..\\outside.txt": "not allowed"})


def test_assignment_workspace_cannot_be_used_as_git_repository(tmp_path: Path) -> None:
    assignment_workspace = Path(__file__).resolve().parents[2]

    with pytest.raises(GitClientError, match="overlaps the assignment workspace"):
        GitClient(
            {"assignment": assignment_workspace},
            tmp_path / "task-worktrees",
        )


def test_git_command_timeout_is_reported(tmp_path: Path, monkeypatch) -> None:
    client, repository_path, _ = _client(tmp_path)

    def timeout_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr("e1_dependencies.git_client.subprocess.run", timeout_run)

    with pytest.raises(GitClientError, match="timed out"):
        client.resolve_commit("demo", "main")

    assert repository_path.exists()
