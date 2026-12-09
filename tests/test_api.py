"""Tests for the local E1 FastAPI interface."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from e1_dependencies.demo_actions import DEMO_REPOSITORY_ID, INITIAL_DEMO_FILES
from e1_dependencies.git_client import GitClient
from e1_dependencies.main import create_app
from e1_dependencies.models import TaskExecutionResult, TaskStatus


@pytest.fixture
def api_environment(tmp_path: Path):
    repository_path = tmp_path / "demo-repository"
    git_client = GitClient(
        {DEMO_REPOSITORY_ID: repository_path},
        tmp_path / "worktrees",
    )
    git_client.initialize_repository(DEMO_REPOSITORY_ID, INITIAL_DEMO_FILES)
    app = create_app(
        database_path=tmp_path / "tasks.sqlite3",
        repositories={DEMO_REPOSITORY_ID: repository_path},
        worktree_root=tmp_path / "worktrees",
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        yield {"app": app, "client": client}


def _create_task(client: TestClient, description: str, **fields) -> dict:
    response = client.post(
        "/tasks",
        json={
            "description": description,
            "repository": DEMO_REPOSITORY_ID,
            **fields,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_health_endpoint_returns_success(api_environment) -> None:
    response = api_environment["client"].get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_app_creation_defers_database_and_repository_initialization(tmp_path: Path) -> None:
    database_path = tmp_path / "tasks.sqlite3"
    repository_path = tmp_path / "repository"

    create_app(
        database_path=database_path,
        repositories={DEMO_REPOSITORY_ID: repository_path},
        worktree_root=tmp_path / "worktrees",
    )

    assert not database_path.exists()
    assert not repository_path.exists()


def test_persistent_database_requires_persistent_repository_configuration(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="requires an explicitly configured repository"):
        create_app(database_path=tmp_path / "tasks.sqlite3")


def test_openapi_documents_application_and_registered_actions(api_environment) -> None:
    response = api_environment["client"].get("/openapi.json")

    assert response.status_code == 200
    document = response.json()
    assert document["info"]["title"] == "Physarum E1 Task Dependency API"
    assert document["info"]["version"] == "0.1.0"
    assert document["components"]["schemas"]["ExecuteTaskRequest"]["properties"]["action_id"][
        "enum"
    ] == ["add_salary_column", "implement_salary_api"]


def test_default_app_initializes_temporary_demo_resources() -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/tasks",
            json={
                "description": "Default local demo task",
                "repository": DEMO_REPOSITORY_ID,
            },
        )

    assert response.status_code == 201
    assert response.json()["status"] == TaskStatus.READY.value


def test_independent_task_creation_returns_ready(api_environment) -> None:
    task = _create_task(api_environment["client"], "Independent task")

    assert task["status"] == TaskStatus.READY.value
    assert task["depends_on"] == []
    assert task["base_branch"] == "main"


def test_task_listing_and_details_include_execution_fields(api_environment) -> None:
    client = api_environment["client"]
    task = _create_task(client, "List and retrieve")

    listing = client.get("/tasks")
    details = client.get(f"/tasks/{task['task_id']}")

    assert listing.status_code == 200
    assert [item["task_id"] for item in listing.json()] == [task["task_id"]]
    assert details.status_code == 200
    assert details.json()["status"] == TaskStatus.READY.value
    assert details.json()["base_branch"] == "main"
    assert details.json()["base_commit"] is None
    assert details.json()["result_branch"] is None
    assert details.json()["result_commit"] is None
    assert details.json()["tests_passed"] is None
    assert details.json()["pr_url"] is None
    assert details.json()["error_message"] is None


def test_missing_task_returns_consistent_404(api_environment) -> None:
    response = api_environment["client"].get("/tasks/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "task_not_found", "message": "Task not found"}}


def test_unknown_repository_and_invalid_dependencies_return_422(api_environment) -> None:
    client = api_environment["client"]
    unknown_repository = client.post(
        "/tasks",
        json={"description": "Task", "repository": "untrusted"},
    )
    missing_dependency = client.post(
        "/tasks",
        json={
            "description": "Task",
            "repository": DEMO_REPOSITORY_ID,
            "depends_on": ["missing-task-id"],
        },
    )

    assert unknown_repository.status_code == 422
    assert unknown_repository.json()["error"]["code"] == "unknown_repository"
    assert missing_dependency.status_code == 422
    assert missing_dependency.json()["error"]["code"] == "invalid_task"


def test_task_dependencies_and_dependents_are_returned(api_environment) -> None:
    client = api_environment["client"]
    parent = _create_task(client, "Parent task")
    child = _create_task(
        client,
        "Child task",
        depends_on=[parent["task_id"]],
        branch_source_task_id=parent["task_id"],
    )

    dependencies = client.get(f"/tasks/{child['task_id']}/dependencies")
    dependents = client.get(f"/tasks/{parent['task_id']}/dependents")

    assert child["status"] == TaskStatus.WAITING.value
    assert dependencies.status_code == 200
    assert [task["task_id"] for task in dependencies.json()] == [parent["task_id"]]
    assert dependents.status_code == 200
    assert [task["task_id"] for task in dependents.json()] == [child["task_id"]]


def test_task_dependencies_have_no_mutation_endpoint(api_environment) -> None:
    client = api_environment["client"]
    parent = _create_task(client, "Parent task")
    child = _create_task(client, "Child task", depends_on=[parent["task_id"]])

    response = client.put(
        f"/tasks/{child['task_id']}/dependencies",
        json={"depends_on": []},
    )
    stored_dependencies = client.get(f"/tasks/{child['task_id']}/dependencies")

    assert response.status_code == 405
    assert [task["task_id"] for task in stored_dependencies.json()] == [parent["task_id"]]


def test_waiting_task_execution_is_rejected_with_conflict(api_environment) -> None:
    client = api_environment["client"]
    parent = _create_task(client, "Parent")
    child = _create_task(client, "Child", depends_on=[parent["task_id"]])

    response = client.post(
        f"/tasks/{child['task_id']}/execute",
        json={"action_id": "implement_salary_api"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "task_not_ready"
    assert client.get(f"/tasks/{child['task_id']}").json()["status"] == "WAITING"


def test_execution_releases_child_and_rejects_repeated_execution(api_environment) -> None:
    client = api_environment["client"]
    parent = _create_task(client, "Add salary column")
    child = _create_task(
        client,
        "Implement salary API",
        depends_on=[parent["task_id"]],
        branch_source_task_id=parent["task_id"],
    )

    parent_result = client.post(
        f"/tasks/{parent['task_id']}/execute",
        json={"action_id": "add_salary_column"},
    )
    released_child = client.get(f"/tasks/{child['task_id']}")
    child_result = client.post(
        f"/tasks/{child['task_id']}/execute",
        json={"action_id": "implement_salary_api"},
    )
    repeated_execution = client.post(
        f"/tasks/{parent['task_id']}/execute",
        json={"action_id": "add_salary_column"},
    )

    assert parent_result.status_code == 200
    assert parent_result.json()["status"] == TaskStatus.COMPLETED.value
    assert parent_result.json()["pr_url"] == f"local-pr://{parent['task_id']}"
    assert released_child.json()["status"] == TaskStatus.READY.value
    assert released_child.json()["base_commit"] == parent_result.json()["result_commit"]
    assert child_result.status_code == 200
    assert child_result.json()["status"] == TaskStatus.COMPLETED.value
    assert repeated_execution.status_code == 409


def test_cancelling_parent_blocks_dependent_task(api_environment) -> None:
    client = api_environment["client"]
    parent = _create_task(client, "Parent")
    child = _create_task(client, "Child", depends_on=[parent["task_id"]])

    cancellation = client.post(f"/tasks/{parent['task_id']}/cancel")
    blocked_child = client.get(f"/tasks/{child['task_id']}")

    assert cancellation.status_code == 200
    assert cancellation.json()["status"] == TaskStatus.CANCELLED.value
    assert blocked_child.json()["status"] == TaskStatus.BLOCKED.value


def test_cancelling_running_or_completed_task_returns_conflict(api_environment) -> None:
    client = api_environment["client"]
    services = api_environment["app"].state.services
    running_task = _create_task(client, "Running task")
    services.repository.claim_task(running_task["task_id"])

    running_cancel = client.post(f"/tasks/{running_task['task_id']}/cancel")
    completed_task = _create_task(client, "Completed task")
    services.repository.claim_task(completed_task["task_id"])
    services.repository.complete_task(
        completed_task["task_id"],
        TaskExecutionResult(
            tests_passed=True,
            result_branch="demo-branch",
            result_commit="demo-commit",
            pr_url="local-pr://completed",
        ),
    )
    completed_cancel = client.post(f"/tasks/{completed_task['task_id']}/cancel")

    assert running_cancel.status_code == 409
    assert completed_cancel.status_code == 409


def test_repeated_cancellation_returns_conflict(api_environment) -> None:
    client = api_environment["client"]
    task = _create_task(client, "Task to cancel")

    first = client.post(f"/tasks/{task['task_id']}/cancel")
    repeated = client.post(f"/tasks/{task['task_id']}/cancel")

    assert first.status_code == 200
    assert first.json()["status"] == TaskStatus.CANCELLED.value
    assert repeated.status_code == 409


def test_execution_rejects_blocked_running_cancelled_and_failed_tasks(
    api_environment,
) -> None:
    client = api_environment["client"]
    services = api_environment["app"].state.services

    parent = _create_task(client, "Parent to cancel")
    blocked = _create_task(client, "Blocked child", depends_on=[parent["task_id"]])
    client.post(f"/tasks/{parent['task_id']}/cancel")

    running = _create_task(client, "Running task")
    services.repository.claim_task(running["task_id"])

    failed = _create_task(client, "Failed task")
    services.repository.claim_task(failed["task_id"])
    services.scheduler.fail_task(failed["task_id"], "Controlled test failure")

    cancelled = _create_task(client, "Cancelled task")
    client.post(f"/tasks/{cancelled['task_id']}/cancel")

    for task in (blocked, running, failed, cancelled):
        response = client.post(
            f"/tasks/{task['task_id']}/execute",
            json={"action_id": "add_salary_column"},
        )
        assert response.status_code == 409


def test_reconciliation_endpoint_reports_actual_updates(api_environment) -> None:
    client = api_environment["client"]
    services = api_environment["app"].state.services
    parent = _create_task(client, "Parent")
    child = _create_task(
        client,
        "Child",
        depends_on=[parent["task_id"]],
        branch_source_task_id=parent["task_id"],
    )
    services.repository.claim_task(parent["task_id"])
    services.repository.complete_task(
        parent["task_id"],
        TaskExecutionResult(
            tests_passed=True,
            result_branch="parent-branch",
            result_commit="parent-commit",
            pr_url="local-pr://parent",
        ),
    )

    reconciled = client.post("/scheduler/reconcile")
    repeated = client.post("/scheduler/reconcile")

    assert reconciled.status_code == 200
    assert reconciled.json()["updated_count"] == 1
    assert reconciled.json()["ready_count"] == 1
    assert reconciled.json()["blocked_count"] == 0
    assert reconciled.json()["updated_tasks"][0]["task_id"] == child["task_id"]
    assert client.get(f"/tasks/{child['task_id']}").json()["base_commit"] == "parent-commit"
    assert repeated.json()["updated_count"] == 0


def test_invalid_request_body_and_unknown_action_return_422(api_environment) -> None:
    client = api_environment["client"]
    invalid_body = client.post("/tasks", json={"repository": DEMO_REPOSITORY_ID})
    task = _create_task(client, "Task")
    unknown_action = client.post(
        f"/tasks/{task['task_id']}/execute",
        json={"action_id": "arbitrary"},
    )

    assert invalid_body.status_code == 422
    assert invalid_body.json()["error"]["code"] == "validation_error"
    assert unknown_action.status_code == 422
    assert unknown_action.json()["error"]["code"] == "unknown_action"


def test_failed_action_state_and_sanitized_detail_are_returned(api_environment) -> None:
    client = api_environment["client"]
    task = _create_task(client, "Attempt API without prerequisite schema")

    response = client.post(
        f"/tasks/{task['task_id']}/execute",
        json={"action_id": "implement_salary_api"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == TaskStatus.FAILED.value
    assert "Employee schema is missing the salary column" in response.json()["error_message"]
    assert response.json()["result_commit"] is None
    assert response.json()["pr_url"] is None


def test_unexpected_error_does_not_expose_internal_details(
    api_environment,
    monkeypatch,
) -> None:
    client = api_environment["client"]
    repository = api_environment["app"].state.services.repository
    sensitive_details = r"C:\private\repository secret-token-123"

    def fail_listing() -> list:
        raise RuntimeError(sensitive_details)

    monkeypatch.setattr(repository, "list_tasks", fail_listing)

    response = client.get("/tasks")

    assert response.status_code == 500
    assert sensitive_details not in response.text
    assert "secret-token-123" not in response.text
    assert "private" not in response.text
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected internal error occurred",
        }
    }
