"""Fixed, deterministic coding actions for the local E1 demonstration."""

import sqlite3
from pathlib import Path
from typing import Callable, Mapping

CodingAction = Callable[[Path], None]
DEMO_REPOSITORY_ID = "demo-employees"

INITIAL_DEMO_FILES: Mapping[str, str] = {
    ".gitignore": "__pycache__/\n.pytest_cache/\n*.py[cod]\nemployees.db\n",
    "schema.sql": (
        "CREATE TABLE employees (\n    id INTEGER PRIMARY KEY,\n    name TEXT NOT NULL\n);\n"
    ),
    "test_schema.py": (
        "import sqlite3\n"
        "from pathlib import Path\n"
        "\n"
        "def test_employee_schema_has_id_and_name():\n"
        "    connection = sqlite3.connect(':memory:')\n"
        "    connection.executescript(Path('schema.sql').read_text(encoding='utf-8'))\n"
        "    columns = [row[1] for row in connection.execute('PRAGMA table_info(employees)')]\n"
        "    connection.close()\n"
        "    assert columns == ['id', 'name']\n"
    ),
}


def add_salary_column(worktree: Path) -> None:
    """Add and verify the salary column and replace the schema test."""
    schema_path = worktree / "schema.sql"
    schema = schema_path.read_text(encoding="utf-8")
    insertion_point = "    name TEXT NOT NULL\n"
    if "salary" in schema.lower():
        raise RuntimeError("Employee schema already contains a salary column")
    if insertion_point not in schema:
        raise RuntimeError("Employee schema does not contain the expected name column")

    schema_path.write_text(
        schema.replace(
            insertion_point,
            "    name TEXT NOT NULL,\n    salary REAL NOT NULL DEFAULT 0\n",
            1,
        ),
        encoding="utf-8",
        newline="\n",
    )
    (worktree / "test_schema.py").write_text(
        "import sqlite3\n"
        "from pathlib import Path\n"
        "\n"
        "def test_employee_schema_has_salary():\n"
        "    connection = sqlite3.connect(':memory:')\n"
        "    connection.executescript(Path('schema.sql').read_text(encoding='utf-8'))\n"
        "    columns = [row[1] for row in connection.execute('PRAGMA table_info(employees)')]\n"
        "    connection.close()\n"
        "    assert columns == ['id', 'name', 'salary']\n",
        encoding="utf-8",
        newline="\n",
    )
    _verify_salary_column(schema_path)


def implement_salary_api(worktree: Path) -> None:
    """Verify inherited schema and add a SQLite-backed FastAPI salary endpoint."""
    _verify_salary_column(worktree / "schema.sql")
    (worktree / "salary_api.py").write_text(
        "import sqlite3\n"
        "from contextlib import closing\n"
        "from pathlib import Path\n"
        "\n"
        "from fastapi import FastAPI, HTTPException\n"
        "\n"
        "DATABASE_PATH = Path(__file__).with_name('employees.db')\n"
        "app = FastAPI()\n"
        "\n"
        "@app.get('/employees/{employee_id}/salary')\n"
        "def get_employee_salary(employee_id: int) -> dict[str, int | float]:\n"
        "    with closing(sqlite3.connect(DATABASE_PATH)) as connection:\n"
        "        row = connection.execute(\n"
        "            'SELECT salary FROM employees WHERE id = ?', (employee_id,)\n"
        "        ).fetchone()\n"
        "    if row is None:\n"
        "        raise HTTPException(status_code=404, detail='Employee not found')\n"
        "    return {'employee_id': employee_id, 'salary': row[0]}\n",
        encoding="utf-8",
        newline="\n",
    )
    (worktree / "test_salary_api.py").write_text(
        "import sqlite3\n"
        "from pathlib import Path\n"
        "\n"
        "from fastapi.testclient import TestClient\n"
        "\n"
        "import salary_api\n"
        "\n"
        "def test_salary_endpoint_returns_employee_salary(tmp_path, monkeypatch):\n"
        "    database_path = tmp_path / 'employees.db'\n"
        "    connection = sqlite3.connect(database_path)\n"
        "    connection.executescript(Path('schema.sql').read_text(encoding='utf-8'))\n"
        "    connection.execute(\n"
        "        'INSERT INTO employees (id, name, salary) VALUES (?, ?, ?)',\n"
        "        (7, 'Ada', 125000.5),\n"
        "    )\n"
        "    connection.commit()\n"
        "    connection.close()\n"
        "    monkeypatch.setattr(salary_api, 'DATABASE_PATH', database_path)\n"
        "\n"
        "    response = TestClient(salary_api.app).get('/employees/7/salary')\n"
        "\n"
        "    assert response.status_code == 200\n"
        "    assert response.json() == {'employee_id': 7, 'salary': 125000.5}\n"
        "\n"
        "def test_salary_endpoint_returns_404_for_missing_employee(tmp_path, monkeypatch):\n"
        "    database_path = tmp_path / 'employees.db'\n"
        "    connection = sqlite3.connect(database_path)\n"
        "    connection.executescript(Path('schema.sql').read_text(encoding='utf-8'))\n"
        "    connection.close()\n"
        "    monkeypatch.setattr(salary_api, 'DATABASE_PATH', database_path)\n"
        "\n"
        "    response = TestClient(salary_api.app).get('/employees/999/salary')\n"
        "\n"
        "    assert response.status_code == 404\n"
        "    assert response.json() == {'detail': 'Employee not found'}\n",
        encoding="utf-8",
        newline="\n",
    )


ACTION_REGISTRY: Mapping[str, CodingAction] = {
    "add_salary_column": add_salary_column,
    "implement_salary_api": implement_salary_api,
}


def _verify_salary_column(schema_path: Path) -> None:
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(schema_path.read_text(encoding="utf-8"))
        columns = {row[1] for row in connection.execute("PRAGMA table_info(employees)")}
    finally:
        connection.close()

    if "salary" not in columns:
        raise RuntimeError("Employee schema is missing the salary column")
