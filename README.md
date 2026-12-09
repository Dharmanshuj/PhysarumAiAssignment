# Physarum AI - Backend Engineering Take-Home

Standalone implementations for the Physarum AI
FDE Backend Engineer assignment.

## Selected Tasks

- E1: Task Dependency Orchestration
- E6: Read-Only MCP Invoice Tool
- D2: Developer Quality Gates

## Technology Stack

- Python 3.12
- FastAPI
- SQLite
- Model Context Protocol (MCP)
- JWT Authentication
- Pytest
- GitHub Actions

## Setup

Create a Python virtual environment and install
the dependencies:

    python -m venv .venv
    pip install -r requirements.txt

## Project Structure

- e1_dependencies: Task dependency orchestration
- e6_mcp_tool: Secure MCP invoice tool
- tests: Automated tests
- docs: Design and integration documentation

## Implementation Status

- E1 models, persistence, status transitions, claims, dependency resolution, restart reconciliation, and a local Git executor with deterministic demo actions are implemented.
- E1 uses local simulated PR references only; E6 and D2 remain for later steps.
- E1 FastAPI endpoints and the standalone Task A -> Task B demonstration are implemented.

## Run the E1 API

Start the local server from the project root:

    python -m uvicorn e1_dependencies.main:app --host 127.0.0.1 --port 8000

Open Swagger UI at <http://127.0.0.1:8000/docs>. By default, the application
initializes its SQLite database and a trusted demonstration Git repository in
a temporary directory during application startup. Neither is initialized by
importing the application. For tests or embedding, `create_app` accepts
`database_path`, a trusted repository-ID-to-path mapping, and `worktree_root`.
Custom repositories must already be initialized local Git repositories. When
using a persistent database path, also provide a persistent repository mapping;
the default demonstration repository is temporary and is removed at shutdown.
Configured repositories are trusted inputs: task execution runs their tests.

## Run the End-to-End Demonstration

    python -m e1_dependencies.demo

The demo creates temporary database and Git resources, runs the fixed salary
schema and API actions, and verifies commit ancestry and that `main` remains
unchanged. Temporary resources are removed when the demo exits.

Execute a task through the API by explicitly selecting a registered action:

    curl.exe -X POST http://127.0.0.1:8000/tasks/TASK_ID/execute -H "Content-Type: application/json" -d '{"action_id":"add_salary_column"}'

The available actions are `add_salary_column` and `implement_salary_api`.
Descriptions are never treated as commands. `local-pr://...` values are
simulated references only; the system does not create GitHub pull requests.

## Run E1 Tests

    python -m pytest -v

## E1 Local Executor and API Limitations

This unauthenticated API is for local demonstration only and must not be
exposed publicly. Execution is synchronous from the requester's perspective;
production use requires a durable background worker system.

The executor uses real local Git branches and worktrees, but its coding actions
are fixed demonstrations selected from a trusted action registry. It does not
run arbitrary task descriptions, create remote pull requests, or perform remote
Git operations.

Git commits and SQLite task updates are separate transactions. If a commit is
created but recording completion fails, the task may remain RUNNING while its
Git branch contains the result. Inspect and reconcile that state manually
instead of blindly rerunning the action. The prototype does not recover
abandoned RUNNING tasks; production recovery would require worker leases,
heartbeats, and execution reconciliation.
