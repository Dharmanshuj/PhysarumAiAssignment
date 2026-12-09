"""Focused tests for task models and the SQLite foundation."""

import sqlite3
from datetime import datetime

import pytest
from pydantic import ValidationError

from e1_dependencies.database import get_connection, initialize_database
from e1_dependencies.models import Task, TaskCreate, TaskStatus


def _insert_task(connection: sqlite3.Connection, task_id: str) -> None:
    connection.execute(
        """
        INSERT INTO tasks (
            task_id, description, repository, status, base_branch,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            task_id,
            f"Task {task_id}",
            "owner/repository",
            TaskStatus.PENDING.value,
            "main",
            datetime.now().astimezone().isoformat(),
            datetime.now().astimezone().isoformat(),
        ),
    )


def test_valid_task_creation_model() -> None:
    task_create = TaskCreate(
        description="Add a database column",
        repository="owner/repository",
        depends_on=["task-a"],
        branch_source_task_id="task-a",
    )

    assert task_create.base_branch == "main"
    assert task_create.depends_on == ["task-a"]
    assert task_create.branch_source_task_id == "task-a"

    task = Task(
        description=task_create.description,
        repository=task_create.repository,
        depends_on=task_create.depends_on,
        branch_source_task_id=task_create.branch_source_task_id,
    )
    assert task.status is TaskStatus.PENDING
    assert task.task_id
    assert task.created_at.utcoffset() is not None
    assert task.updated_at.utcoffset() is not None


def test_duplicate_dependencies_are_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate task IDs"):
        TaskCreate(
            description="Add an endpoint",
            repository="owner/repository",
            depends_on=["task-a", "task-a"],
        )


def test_branch_source_must_be_a_dependency() -> None:
    with pytest.raises(ValidationError, match="included in depends_on"):
        TaskCreate(
            description="Add an endpoint",
            repository="owner/repository",
            depends_on=["task-a"],
            branch_source_task_id="task-b",
        )


def test_task_rejects_naive_timestamps() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        Task(
            description="Add a column",
            repository="owner/repository",
            created_at=datetime(2026, 1, 1),
        )


def test_database_initialization_creates_schema(tmp_path) -> None:
    database_path = tmp_path / "tasks.sqlite3"

    initialize_database(database_path)

    with get_connection(database_path) as connection:
        table_names = {
            row["name"]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {"tasks", "task_dependencies"} <= table_names
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_database_initialization_is_idempotent(tmp_path) -> None:
    database_path = tmp_path / "tasks.sqlite3"

    initialize_database(database_path)
    initialize_database(database_path)

    with get_connection(database_path) as connection:
        task_tables = connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'tasks'"
        ).fetchone()[0]
        assert task_tables == 1


def test_database_initialization_rejects_nonpersistent_memory_path() -> None:
    with pytest.raises(ValueError, match="file-backed SQLite database"):
        initialize_database(":memory:")


def test_foreign_keys_are_enforced_on_each_connection(tmp_path) -> None:
    database_path = tmp_path / "tasks.sqlite3"
    initialize_database(database_path)

    with get_connection(database_path) as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                """
                INSERT INTO task_dependencies (task_id, dependency_task_id)
                VALUES (?, ?)
                """,
                ("missing-task", "missing-dependency"),
            )


def test_self_dependency_is_rejected_by_database(tmp_path) -> None:
    database_path = tmp_path / "tasks.sqlite3"
    initialize_database(database_path)

    with get_connection(database_path) as connection:
        _insert_task(connection, "task-a")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint"):
            connection.execute(
                """
                INSERT INTO task_dependencies (task_id, dependency_task_id)
                VALUES (?, ?)
                """,
                ("task-a", "task-a"),
            )


def test_duplicate_dependency_relationship_is_rejected(tmp_path) -> None:
    database_path = tmp_path / "tasks.sqlite3"
    initialize_database(database_path)

    with get_connection(database_path) as connection:
        _insert_task(connection, "task-a")
        _insert_task(connection, "task-b")
        relationship = ("task-b", "task-a")
        connection.execute(
            """
            INSERT INTO task_dependencies (task_id, dependency_task_id)
            VALUES (?, ?)
            """,
            relationship,
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint"):
            connection.execute(
                """
                INSERT INTO task_dependencies (task_id, dependency_task_id)
                VALUES (?, ?)
                """,
                relationship,
            )


def test_connection_context_rolls_back_on_error(tmp_path) -> None:
    database_path = tmp_path / "tasks.sqlite3"
    initialize_database(database_path)

    with pytest.raises(RuntimeError, match="force rollback"):
        with get_connection(database_path) as connection:
            _insert_task(connection, "task-a")
            raise RuntimeError("force rollback")

    with get_connection(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
