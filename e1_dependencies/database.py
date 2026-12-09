"""SQLite schema and connection management for task dependencies."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from e1_dependencies.models import TaskStatus

DEFAULT_DATABASE_PATH = Path(__file__).with_name("tasks.db")

_TASK_STATUS_SQL = ", ".join(f"'{status.value}'" for status in TaskStatus)


@contextmanager
def get_connection(
    db_path: str | Path = DEFAULT_DATABASE_PATH,
) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection, committing on success and closing always."""
    database_path = str(db_path)
    if database_path != ":memory:":
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(database_path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(db_path: str | Path = DEFAULT_DATABASE_PATH) -> None:
    """Create the task and dependency tables and indexes if they do not exist."""
    if str(db_path) == ":memory:":
        raise ValueError("initialize_database requires a file-backed SQLite database")

    with get_connection(db_path) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                repository TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ({_TASK_STATUS_SQL})),
                base_branch TEXT NOT NULL DEFAULT 'main',
                base_commit TEXT,
                result_branch TEXT,
                result_commit TEXT,
                pr_url TEXT,
                tests_passed INTEGER
                    CHECK (tests_passed IS NULL OR tests_passed IN (0, 1)),
                branch_source_task_id TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (
                    branch_source_task_id IS NULL
                    OR branch_source_task_id <> task_id
                ),
                FOREIGN KEY (branch_source_task_id) REFERENCES tasks(task_id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_dependencies (
                task_id TEXT NOT NULL,
                dependency_task_id TEXT NOT NULL,
                PRIMARY KEY (task_id, dependency_task_id),
                CHECK (task_id <> dependency_task_id),
                FOREIGN KEY (task_id) REFERENCES tasks(task_id),
                FOREIGN KEY (dependency_task_id) REFERENCES tasks(task_id)
            )
            """
        )
        connection.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_task_dependencies_dependency
            ON task_dependencies(dependency_task_id)
            """
        )
