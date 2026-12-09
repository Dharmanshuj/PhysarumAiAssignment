"""Persistence and dependency management for tasks."""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from e1_dependencies.database import DEFAULT_DATABASE_PATH, get_connection, initialize_database
from e1_dependencies.models import Task, TaskCreate, TaskExecutionResult, TaskStatus

_BLOCKING_STATUSES = {
    TaskStatus.FAILED.value,
    TaskStatus.CANCELLED.value,
    TaskStatus.BLOCKED.value,
}
_ALLOWED_TRANSITIONS = {
    TaskStatus.WAITING: {TaskStatus.BLOCKED, TaskStatus.CANCELLED},
    TaskStatus.READY: {TaskStatus.CANCELLED},
    TaskStatus.RUNNING: {TaskStatus.FAILED},
}


class TaskRepository:
    """Create and query tasks stored in SQLite."""

    def __init__(self, db_path: str | Path = DEFAULT_DATABASE_PATH) -> None:
        self._db_path = db_path
        initialize_database(self._db_path)

    def create_task(self, request: TaskCreate) -> Task:
        """Create a task and its dependency links in one write transaction."""
        if (
            request.branch_source_task_id is not None
            and request.branch_source_task_id not in request.depends_on
        ):
            raise ValueError("branch_source_task_id must be included in depends_on")

        task_id = str(uuid4())
        now = datetime.now(timezone.utc)
        timestamp = now.isoformat()

        with get_connection(self._db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            dependency_rows = self._load_dependency_rows(connection, request.depends_on)
            dependency_by_id = {row["task_id"]: row for row in dependency_rows}
            missing_dependencies = [
                dependency_id
                for dependency_id in request.depends_on
                if dependency_id not in dependency_by_id
            ]
            if missing_dependencies:
                raise ValueError("Dependencies do not exist: " + ", ".join(missing_dependencies))

            branch_source = None
            if request.branch_source_task_id is not None:
                branch_source = dependency_by_id[request.branch_source_task_id]
                if branch_source["repository"] != request.repository:
                    raise ValueError("Branch source task must belong to the same repository")

            status = self._initial_status(dependency_rows)
            error_message = None
            if status is TaskStatus.BLOCKED:
                blocking_dependency = next(
                    row for row in dependency_rows if row["status"] in _BLOCKING_STATUSES
                )
                error_message = (
                    f"Dependency {blocking_dependency['task_id']} is "
                    f"{blocking_dependency['status']}"
                )
                if _has_text(blocking_dependency["error_message"]):
                    error_message += f": {blocking_dependency['error_message']}"

            base_branch = request.base_branch
            base_commit = None
            if status is TaskStatus.READY and branch_source is not None:
                base_branch = branch_source["result_branch"]
                base_commit = branch_source["result_commit"]

            connection.execute(
                """
                INSERT INTO tasks (
                    task_id, description, repository, status, base_branch,
                    base_commit, branch_source_task_id, error_message,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    request.description,
                    request.repository,
                    status.value,
                    base_branch,
                    base_commit,
                    request.branch_source_task_id,
                    error_message,
                    timestamp,
                    timestamp,
                ),
            )
            connection.executemany(
                """
                INSERT INTO task_dependencies (task_id, dependency_task_id)
                VALUES (?, ?)
                """,
                [(task_id, dependency_id) for dependency_id in request.depends_on],
            )

            task = Task(
                task_id=task_id,
                description=request.description,
                repository=request.repository,
                status=status,
                base_branch=base_branch,
                base_commit=base_commit,
                depends_on=request.depends_on,
                branch_source_task_id=request.branch_source_task_id,
                error_message=error_message,
                created_at=now,
                updated_at=now,
            )

        return task

    def get_task(self, task_id: str) -> Task | None:
        """Return one task, or None when its ID is not present."""
        with get_connection(self._db_path) as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                return None
            return self._rows_to_tasks(connection, [row])[0]

    def claim_task(self, task_id: str) -> Task | None:
        """Atomically claim a READY task; return None if it cannot be claimed."""
        now = datetime.now(timezone.utc).isoformat()
        with get_connection(self._db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE tasks
                SET status = ?, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    TaskStatus.RUNNING.value,
                    now,
                    task_id,
                    TaskStatus.READY.value,
                ),
            )
            if cursor.rowcount != 1:
                return None

            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            return self._rows_to_tasks(connection, [row])[0]

    def complete_task(self, task_id: str, result: TaskExecutionResult) -> Task:
        """Persist a valid execution result, allowing identical completion replays."""
        if not result.tests_passed:
            raise ValueError("Task tests must pass before completion")
        if not all(
            _has_text(value)
            for value in (result.result_branch, result.result_commit, result.pr_url)
        ):
            raise ValueError("Completion requires a result branch, commit, and PR reference")

        with get_connection(self._db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Task does not exist: {task_id}")

            if row["status"] == TaskStatus.COMPLETED.value:
                if self._completion_matches(row, result):
                    return self._rows_to_tasks(connection, [row])[0]
                raise ValueError("Conflicting completion result for completed task")
            if row["status"] != TaskStatus.RUNNING.value:
                raise ValueError(
                    f"Cannot complete task in {row['status']} status; task must be RUNNING"
                )

            connection.execute(
                """
                UPDATE tasks
                SET status = ?, tests_passed = ?, result_branch = ?,
                    result_commit = ?, pr_url = ?, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    TaskStatus.COMPLETED.value,
                    int(result.tests_passed),
                    result.result_branch,
                    result.result_commit,
                    result.pr_url,
                    datetime.now(timezone.utc).isoformat(),
                    task_id,
                    TaskStatus.RUNNING.value,
                ),
            )
            completed_row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            return self._rows_to_tasks(connection, [completed_row])[0]

    def transition_task(
        self,
        task_id: str,
        new_status: TaskStatus,
        *,
        error_message: str | None = None,
    ) -> Task:
        """Apply a permitted failure, cancellation, or blocking transition."""
        new_status = TaskStatus(new_status)
        with get_connection(self._db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Task does not exist: {task_id}")

            current_status = TaskStatus(row["status"])
            if current_status is new_status:
                return self._rows_to_tasks(connection, [row])[0]
            if new_status not in _ALLOWED_TRANSITIONS.get(current_status, set()):
                raise ValueError(
                    f"Invalid task status transition: {current_status.value} to {new_status.value}"
                )
            if new_status in {TaskStatus.FAILED, TaskStatus.BLOCKED} and not _has_text(
                error_message
            ):
                raise ValueError(f"{new_status.value} transition requires an error message")

            connection.execute(
                """
                UPDATE tasks
                SET status = ?, error_message = ?, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    new_status.value,
                    error_message,
                    datetime.now(timezone.utc).isoformat(),
                    task_id,
                    current_status.value,
                ),
            )
            updated_row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            return self._rows_to_tasks(connection, [updated_row])[0]

    def evaluate_waiting_task(self, task_id: str) -> Task | None:
        """Resolve a WAITING task and pin its inherited branch when released."""
        with get_connection(self._db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                return None
            if row["status"] != TaskStatus.WAITING.value:
                return self._rows_to_tasks(connection, [row])[0]

            task = self._rows_to_tasks(connection, [row])[0]
            dependencies = self._load_dependency_rows(connection, task.depends_on)
            dependencies_by_id = {dependency["task_id"]: dependency for dependency in dependencies}
            missing = [
                dependency_id
                for dependency_id in task.depends_on
                if dependency_id not in dependencies_by_id
            ]
            if missing:
                raise ValueError(f"Task {task_id} has missing dependencies: {', '.join(missing)}")

            blocking_dependency = next(
                (
                    dependencies_by_id[dependency_id]
                    for dependency_id in task.depends_on
                    if dependencies_by_id[dependency_id]["status"] in _BLOCKING_STATUSES
                ),
                None,
            )
            if blocking_dependency is not None:
                message = (
                    f"Dependency {blocking_dependency['task_id']} is "
                    f"{blocking_dependency['status']}"
                )
                if _has_text(blocking_dependency["error_message"]):
                    message += f": {blocking_dependency['error_message']}"
                return self._transition_waiting_task(
                    connection,
                    task_id,
                    TaskStatus.BLOCKED,
                    message,
                )

            if not all(self._has_accepted_result(dependency) for dependency in dependencies):
                return task

            base_branch = task.base_branch
            base_commit = task.base_commit
            if task.branch_source_task_id is not None:
                branch_source = dependencies_by_id.get(task.branch_source_task_id)
                if branch_source is None:
                    raise ValueError(f"Task {task_id} branch source is not one of its dependencies")
                base_branch = branch_source["result_branch"]
                base_commit = branch_source["result_commit"]

            connection.execute(
                """
                UPDATE tasks
                SET status = ?, base_branch = ?, base_commit = ?, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    TaskStatus.READY.value,
                    base_branch,
                    base_commit,
                    datetime.now(timezone.utc).isoformat(),
                    task_id,
                    TaskStatus.WAITING.value,
                ),
            )
            ready_row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            return self._rows_to_tasks(connection, [ready_row])[0]

    def list_waiting_tasks(self) -> list[Task]:
        """Return WAITING tasks for explicit restart reconciliation."""
        with get_connection(self._db_path) as connection:
            rows = connection.execute(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at, task_id",
                (TaskStatus.WAITING.value,),
            ).fetchall()
            return self._rows_to_tasks(connection, rows)

    def list_tasks(self) -> list[Task]:
        """Return all tasks in creation order."""
        with get_connection(self._db_path) as connection:
            rows = connection.execute("SELECT * FROM tasks ORDER BY created_at, task_id").fetchall()
            return self._rows_to_tasks(connection, rows)

    def get_dependents(self, task_id: str) -> list[Task]:
        """Return tasks that directly depend on the given task."""
        with get_connection(self._db_path) as connection:
            rows = connection.execute(
                """
                SELECT tasks.*
                FROM tasks
                JOIN task_dependencies
                    ON task_dependencies.task_id = tasks.task_id
                WHERE task_dependencies.dependency_task_id = ?
                ORDER BY tasks.created_at, tasks.task_id
                """,
                (task_id,),
            ).fetchall()
            return self._rows_to_tasks(connection, rows)

    def is_dependency_satisfied(self, task: Task) -> bool:
        """Return whether every prerequisite has completed with accepted metadata."""
        if not task.depends_on:
            return True

        with get_connection(self._db_path) as connection:
            dependency_rows = self._load_dependency_rows(connection, task.depends_on)
            if len(dependency_rows) != len(task.depends_on):
                return False
            return all(self._has_accepted_result(row) for row in dependency_rows)

    @staticmethod
    def _load_dependency_rows(
        connection: sqlite3.Connection,
        dependency_ids: list[str],
    ) -> list[sqlite3.Row]:
        if not dependency_ids:
            return []

        placeholders = ", ".join("?" for _ in dependency_ids)
        return connection.execute(
            f"SELECT * FROM tasks WHERE task_id IN ({placeholders})",  # nosec B608
            dependency_ids,
        ).fetchall()

    @classmethod
    def _initial_status(cls, dependencies: list[sqlite3.Row]) -> TaskStatus:
        if any(row["status"] in _BLOCKING_STATUSES for row in dependencies):
            return TaskStatus.BLOCKED
        if all(cls._has_accepted_result(row) for row in dependencies):
            return TaskStatus.READY
        return TaskStatus.WAITING

    @classmethod
    def _completion_matches(
        cls,
        row: sqlite3.Row,
        result: TaskExecutionResult,
    ) -> bool:
        return (
            row["tests_passed"] == int(result.tests_passed)
            and row["result_branch"] == result.result_branch
            and row["result_commit"] == result.result_commit
            and row["pr_url"] == result.pr_url
        )

    @classmethod
    def _transition_waiting_task(
        cls,
        connection: sqlite3.Connection,
        task_id: str,
        status: TaskStatus,
        error_message: str,
    ) -> Task:
        connection.execute(
            """
            UPDATE tasks
            SET status = ?, error_message = ?, updated_at = ?
            WHERE task_id = ? AND status = ?
            """,
            (
                status.value,
                error_message,
                datetime.now(timezone.utc).isoformat(),
                task_id,
                TaskStatus.WAITING.value,
            ),
        )
        updated_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        return cls._rows_to_tasks(connection, [updated_row])[0]

    @staticmethod
    def _has_accepted_result(task_row: sqlite3.Row) -> bool:
        return (
            task_row["status"] == TaskStatus.COMPLETED.value
            and task_row["tests_passed"] == 1
            and _has_text(task_row["result_branch"])
            and _has_text(task_row["result_commit"])
            and _has_text(task_row["pr_url"])
        )

    @staticmethod
    def _rows_to_tasks(
        connection: sqlite3.Connection,
        rows: list[sqlite3.Row],
    ) -> list[Task]:
        if not rows:
            return []

        task_ids = [row["task_id"] for row in rows]
        placeholders = ", ".join("?" for _ in task_ids)
        query = (
            "SELECT task_id, dependency_task_id "
            "FROM task_dependencies "
            f"WHERE task_id IN ({placeholders}) "  # nosec B608
            "ORDER BY task_id, dependency_task_id"
        )
        dependency_rows = connection.execute(query, task_ids).fetchall()
        dependencies_by_task: dict[str, list[str]] = {task_id: [] for task_id in task_ids}
        for dependency_row in dependency_rows:
            dependencies_by_task[dependency_row["task_id"]].append(
                dependency_row["dependency_task_id"]
            )

        return [
            Task(
                task_id=row["task_id"],
                description=row["description"],
                repository=row["repository"],
                status=row["status"],
                base_branch=row["base_branch"],
                base_commit=row["base_commit"],
                result_branch=row["result_branch"],
                result_commit=row["result_commit"],
                pr_url=row["pr_url"],
                tests_passed=(None if row["tests_passed"] is None else bool(row["tests_passed"])),
                depends_on=dependencies_by_task[row["task_id"]],
                branch_source_task_id=row["branch_source_task_id"],
                error_message=row["error_message"],
                created_at=datetime.fromisoformat(row["created_at"]),
                updated_at=datetime.fromisoformat(row["updated_at"]),
            )
            for row in rows
        ]


def _has_text(value: str | None) -> bool:
    return isinstance(value, str) and bool(value.strip())
