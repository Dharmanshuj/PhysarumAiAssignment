# Physarum AI Backend Engineering Take-Home

Standalone, local demonstrations of three selected assignment tasks:

| Task | Purpose |
|---|---|
| **E1** | Sequential coding tasks, dependency scheduling, and local Git branch inheritance |
| **E6** | Read-only invoice retrieval over MCP, with JWT authentication and customer authorization |
| **D2** | Repository instructions and automated quality gates |

This is a Python 3.12 prototype. It does not deploy AWS resources, use an external LLM, create GitHub pull requests, or claim production readiness.

## Architecture

```text
E1 API ──> SQLite task state ──> dependency scheduler ──> fixed actions + local Git
E6 MCP client ──stdio──> MCP tool ──HTTP──> billing API ──JWT/customer check──> invoices
D2 instructions ──> local checks + GitHub Actions workflow
```

## Prerequisites and setup (Windows CMD)

Install Python 3.12 and Git, then run these commands from this directory:

```cmd
python --version
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

Confirm `python --version` reports Python 3.12 before installing or running the project. The E1 and E6 APIs are local demonstrations; do not expose them on a public interface.

## E1: task dependency API

Start the API on loopback:

```cmd
python -m uvicorn e1_dependencies.main:app --host 127.0.0.1 --port 8000
```

Swagger UI: <http://127.0.0.1:8000/docs>. Routes include task creation/listing and lookup, dependency/dependent lookup, execution, cancellation, and scheduler reconciliation. Execution selects one registered action explicitly; task descriptions are never commands.

Run the end-to-end Task A → Task B demonstration:

```cmd
python -m e1_dependencies.demo
```

It uses temporary SQLite and Git resources, real local commits/worktrees, and verifies that the dependent task starts from its prerequisite's accepted commit. `local-pr://...` is a simulated reference, not a GitHub PR. The API is unauthenticated, synchronous, and uses a trusted local repository/action configuration; it is not suitable for untrusted repositories or public deployment. See [the E1 verification report](docs/e1-verification.md).

## E6: billing API and MCP tool

The API requires a configured signing secret. In the first Windows CMD window, generate one, copy its output, configure the three JWT settings, and start the API:

```cmd
python -c "import secrets; print(secrets.token_urlsafe(48))"
set BILLING_JWT_SECRET=PASTE_GENERATED_VALUE
set BILLING_JWT_ISSUER=physarum-local
set BILLING_JWT_AUDIENCE=physarum-billing
python -m uvicorn e6_mcp_tool.billing_api:app --host 127.0.0.1 --port 8001
```

Swagger UI: <http://127.0.0.1:8001/docs>. In a second CMD window, set the same JWT values and create a short-lived CUST-001 token:

```cmd
set BILLING_JWT_SECRET=PASTE_THE_SAME_VALUE
set BILLING_JWT_ISSUER=physarum-local
set BILLING_JWT_AUDIENCE=physarum-billing
python -m e6_mcp_tool.generate_token --customer-id CUST-001
```

Use the printed token to retrieve an authorized invoice:

```cmd
curl.exe -i -H "Authorization: Bearer YOUR_TOKEN" http://127.0.0.1:8001/invoices/INV-001
```

Requesting `INV-003` with the CUST-001 token returns the same generic 404 as a nonexistent invoice. A valid token without read scope can be generated with `--without-invoice-read` and should receive 403.

For the missing-scope case, run this in the second CMD window and use the printed token for the same `curl.exe` request:

```cmd
python -m e6_mcp_tool.generate_token --customer-id CUST-001 --without-invoice-read
```

The MCP tool has one model-controlled input, `invoice_id`. Configure and invoke the stdio client in the second CMD window:

```cmd
set BILLING_API_BASE_URL=http://127.0.0.1:8001
for /f "delims=" %T in ('python -m e6_mcp_tool.generate_token --customer-id CUST-001') do @set BILLING_ACCESS_TOKEN=%T
python -m e6_mcp_tool.mcp_client --invoice-id INV-001
```

The client starts and cleans up an isolated MCP process. The API and MCP demonstrations use short-lived HS256 tokens and static invoices; they are not production authentication or billing data. See [the E6 security and verification report](docs/e6-verification.md).

Run the isolated MCP acceptance demonstration without manually starting the API:

```cmd
python -m e6_mcp_tool.demo
```

## Tests and quality gates

Run from the project root:

```cmd
python -m pytest -v
python -m pytest --cov=e1_dependencies --cov=e6_mcp_tool --cov-fail-under=80 --cov-report=term-missing --cov-report=xml
python -m ruff check .
python -m ruff format --check .
python -m bandit -r e1_dependencies e6_mcp_tool -ll
python -m pip_audit -r requirements.txt
python -m e1_dependencies.demo
python -m e6_mcp_tool.demo
```

The unfiltered Bandit scan reports seven Low subprocess-related warnings and
exits nonzero; the `-ll` CI gate passes with no Medium or High findings. See
the [final acceptance verification](docs/final-verification.md) for the review
and limitations. The `AGENTS.md` instructions are guidance, not a security
boundary. `.github/workflows/ci.yml` defines local-project CI checks, but no
remote workflow success or branch-protection setting is claimed. See
[D2 quality gates](docs/d2-quality-gates.md) and the
[Update 2 extension report](docs/Update_2_Extend.md).

## Project files and verification

- `e1_dependencies/`: E1 task models, SQLite repository, scheduler, local Git execution, API, and demo.
- `e6_mcp_tool/`: E6 JWT authentication, mock billing API, bounded HTTP client, MCP server/client, token utility, and demo.
- `tests/`: E1 and E6 unit, concurrency, Git, HTTP, and real MCP stdio tests.
- `docs/`: final acceptance and stage-specific verification reports, plus reference-platform integration recommendations.

All verification described in the reports is automated evidence from the local environment. It is not a claim of manual author verification, remote CI success, production deployment, or independent human security approval.
