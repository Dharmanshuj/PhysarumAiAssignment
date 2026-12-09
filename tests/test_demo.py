"""Tests for the standalone end-to-end demonstration."""

import re

from e1_dependencies import demo


def test_demo_verifies_dependency_execution_and_git_inheritance(capsys) -> None:
    assert demo.main() == 0

    output = capsys.readouterr().out
    assert "Task A initial status: READY" in output
    assert "Task B initial status: WAITING" in output
    assert "Premature Task B execution: correctly rejected while WAITING" in output
    task_a_commit = re.search(r"Task A: COMPLETED, branch=.*?, commit=([0-9a-f]{40})", output)
    inherited_commit = re.search(r"Task B released: READY, .* pinned commit=([0-9a-f]{40})", output)
    assert task_a_commit is not None
    assert inherited_commit is not None
    assert task_a_commit.group(1) == inherited_commit.group(1)
    assert "Verified: Task A commit is an ancestor of Task B's commit." in output
    assert "Verified: main remains at its original commit." in output
    assert "DEMONSTRATION PASSED:" in output


def test_demo_returns_nonzero_and_reports_failure(monkeypatch, capsys) -> None:
    def fail_demonstration() -> None:
        raise RuntimeError("controlled failure")

    monkeypatch.setattr(demo, "_run_demonstration", fail_demonstration)

    assert demo.main() == 1
    assert "DEMONSTRATION FAILED: RuntimeError: controlled failure" in capsys.readouterr().err
