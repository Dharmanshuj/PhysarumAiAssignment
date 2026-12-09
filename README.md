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
- E1 uses local simulated PR references only; E6's billing API, JWT authorization, MCP stdio server/client, and end-to-end demo are implemented.
- D2 adds repository agent instructions, CI quality gates, a pull request template, and verification guidance. Remote CI and branch protection are not claimed as enabled.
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

## Run the E6 Mock Billing API

The E6 service is a local read-only billing API protected by short-lived HS256
demonstration tokens. It does not load `.env` automatically; configure the
environment in the same Windows CMD window where the server and token utility
will run. `.env.example` contains placeholders only and must not be used as a
real secret.

In the first Windows CMD window, generate a signing secret of at least 32 bytes,
copy the printed value, set the service settings, and start the API:

    python -c "import secrets; print(secrets.token_urlsafe(48))"
    set BILLING_JWT_SECRET=PASTE_GENERATED_VALUE
    set BILLING_JWT_ISSUER=physarum-local
    set BILLING_JWT_AUDIENCE=physarum-billing
    python -m uvicorn e6_mcp_tool.billing_api:app --host 127.0.0.1 --port 8001

Swagger UI is available at <http://127.0.0.1:8001/docs>.

In a second CMD window, set the **same** generated secret, issuer, and
audience, then generate a short-lived token for a demo customer:

    set BILLING_JWT_SECRET=PASTE_THE_SAME_GENERATED_VALUE
    set BILLING_JWT_ISSUER=physarum-local
    set BILLING_JWT_AUDIENCE=physarum-billing
    python -m e6_mcp_tool.generate_token --customer-id CUST-001

The utility prints the token once; it is not saved. Substitute that printed
value for `YOUR_TOKEN` in this authorized request:

    curl.exe -i -H "Authorization: Bearer YOUR_TOKEN" http://127.0.0.1:8001/invoices/INV-001

To demonstrate customer-level isolation, generate a CUST-001 token and request
an invoice owned by CUST-002. The API returns the same generic 404 used for an
unknown invoice:

    curl.exe -i -H "Authorization: Bearer YOUR_TOKEN" http://127.0.0.1:8001/invoices/INV-003

Generate a valid token without invoice-read permission to exercise the 403
response:

    python -m e6_mcp_tool.generate_token --customer-id CUST-001 --without-invoice-read

Run the focused E6 tests and the complete suite:

    python -m pytest tests/test_auth.py tests/test_billing_api.py -v
    python -m pytest -q

This local HS256 setup is a demonstration substitute, not production
authentication. Production should verify Cognito tokens using trusted JWKS and
should apply service authentication, authorization, network controls, and
operational secrets management. The API has no invoice write routes and must
not be exposed publicly.

## Run the E6 MCP Invoice Tool

The MCP server exposes only `get_invoice(invoice_id)` over stdio. The included
client starts a separate server process for each call and passes that process a
single trusted customer's short-lived token and the configured billing API URL.
Tokens, customer IDs, and service URLs are not MCP tool arguments. The server
communicates with the local billing API over HTTP; the client refuses redirects,
disables ambient proxy environment settings, uses bounded HTTP and MCP session
deadlines, and limits decoded response bodies to 64 KiB.

Start the billing API in one Windows CMD window using the JWT configuration
described above:

    set BILLING_JWT_SECRET=PASTE_THE_SAME_GENERATED_VALUE
    set BILLING_JWT_ISSUER=physarum-local
    set BILLING_JWT_AUDIENCE=physarum-billing
    python -m uvicorn e6_mcp_tool.billing_api:app --host 127.0.0.1 --port 8001

In a second interactive CMD window, configure the same values and generate a
short-lived token directly into that window's environment. This avoids saving
the token to a file:

    set BILLING_JWT_SECRET=PASTE_THE_SAME_GENERATED_VALUE
    set BILLING_JWT_ISSUER=physarum-local
    set BILLING_JWT_AUDIENCE=physarum-billing
    set BILLING_API_BASE_URL=http://127.0.0.1:8001
    for /f "delims=" %T in ('python -m e6_mcp_tool.generate_token --customer-id CUST-001') do @set BILLING_ACCESS_TOKEN=%T
    python -m e6_mcp_tool.mcp_client --invoice-id INV-001

The last command prints the authorized public invoice as JSON. To verify
customer isolation, request CUST-002's invoice with the CUST-001 token; this
prints a sanitized error and exits with status 1:

    python -m e6_mcp_tool.mcp_client --invoice-id INV-003

Generate a CUST-002 token in the same CMD window and retry to verify the
authorized case:

    for /f "delims=" %T in ('python -m e6_mcp_tool.generate_token --customer-id CUST-002') do @set BILLING_ACCESS_TOKEN=%T
    python -m e6_mcp_tool.mcp_client --invoice-id INV-003

To confirm scope enforcement, replace the current token with a valid token
without invoice-read permission and invoke the tool:

    for /f "delims=" %T in ('python -m e6_mcp_tool.generate_token --customer-id CUST-001 --without-invoice-read') do @set BILLING_ACCESS_TOKEN=%T
    python -m e6_mcp_tool.mcp_client --invoice-id INV-001

The stdio MCP server is launched and cleaned up by the client; do not redirect
protocol stdout or expose this demonstration server as a network service. The
standalone demo starts its own isolated loopback billing API on an ephemeral
port and exercises allowed, cross-customer, missing-scope, expired-token, and
invalid-input cases without printing tokens:

    python -m e6_mcp_tool.demo

Run the MCP-specific tests and the complete suite:

    python -m pytest tests/test_billing_client.py tests/test_mcp_server.py -v
    python -m pytest -q

This local HS256 setup is a demonstration substitute, not production
authentication. Production should verify Cognito tokens using trusted JWKS and
should apply service authentication, authorization, network controls, and
operational secrets management. The billing client only permits HTTPS or
loopback HTTP destinations; configure its URL through trusted process
configuration, never through model-provided input. The API has no invoice write
routes and must not be exposed publicly.

See [the E6 security review and verification report](docs/e6-verification.md)
for test, coverage, security, and remaining-limitations details.

## D2 Repository Quality Gates

`AGENTS.md` documents repository-specific engineering invariants and required
verification. GitHub Actions runs Ruff, the full tests, combined coverage,
Bandit, `pip-audit`, Gitleaks, and the E1/E6 acceptance demos on pushes to
`main`, pull requests targeting `main`, and manual dispatch. The workflow uses
read-only permissions and does not receive repository secrets.

Run the local checks from the repository root:

    python -m pytest -v
    python -m pytest --cov=e1_dependencies --cov=e6_mcp_tool --cov-fail-under=80 --cov-report=term-missing --cov-report=xml
    python -m ruff check .
    python -m ruff format --check .
    python -m bandit -r e1_dependencies e6_mcp_tool -ll
    python -m pip_audit -r requirements.txt
    python -m e1_dependencies.demo
    python -m e6_mcp_tool.demo

See [the D2 quality-gates report](docs/d2-quality-gates.md) for the Bandit
review policy, actual local results, recommended branch protection, and
verification limitations. A passing local run or PR checklist does not replace
independent CI, human review, or deployment security controls.
