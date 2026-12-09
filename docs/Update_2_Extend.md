# Update 2 — Extend the Standalone Backend Demonstration

## Executive summary

This repository contains scoped, local implementations of three Physarum AI backend assignment tasks: E1 dependency-aware coding tasks, E6 read-only MCP invoice retrieval, and D2 developer quality gates. The implementation is deliberately separate from the two reference-platform snapshots. It demonstrates core behavior and regression tests without claiming AWS deployment, production identity, distributed execution, real pull requests, or remote CI success.

The extension strategy is to preserve the standalone prototype as an executable specification, then adapt its contracts and tests to existing platform seams. The reference repositories already contain substantial orchestration, MCP, authentication, and quality infrastructure. Integration should reuse those seams rather than transplanting the standalone implementation or duplicating existing systems.

```text
E1 request → dependency graph → acceptance gate → pinned Git base → child task
E6 caller → verified identity → get_invoice(invoice_id) → tenant-filtered billing API
D2 instructions → local/remote checks → reviewed evidence → human merge decision
```

## What this standalone implementation delivers

### E1 — dependency-aware task execution

`e1_dependencies/` defines task creation and lifecycle models, persists tasks and immutable dependency edges in SQLite, and schedules independent work as ready while dependent work waits. Prerequisite failure, cancellation, or blocking prevents downstream execution. Task claiming uses an immediate SQLite transaction and a conditional state transition; the concurrency tests use separate database connections to test competing workers. Reconciliation repairs eligible waiting-task state after interruption, but does not recover abandoned `RUNNING` tasks.

The local executor accepts only repository identifiers in a trusted configuration and action IDs from a fixed registry. It creates real local Git branches, worktrees, and commits. A child is released only after the parent satisfies its completion/acceptance metadata and it records the exact parent commit as its base. The Task A → Task B demo verifies actual commit ancestry and both code changes. It does not execute descriptions as commands, push to a remote, or create a real pull request. Git and SQLite are separate systems, so a process failure between a Git commit and its database update still requires reconciliation.

The API is a synchronous, unauthenticated loopback demo. SQLite is single-host storage; there are no distributed leases or exactly-once guarantees for external Git effects. Configured repository tests execute with the API process's operating-system permissions, so repository trust is essential.

### E6 — read-only invoice tool

`e6_mcp_tool/` includes deterministic in-memory invoice records, a FastAPI billing API, an HS256 JWT verifier, and an MCP stdio server/client. The API validates issuer, audience, signature, expiration, subject, customer claim, and the `invoice:read` scope. It obtains customer identity only from the verified token, then checks invoice ID and owner together. Unknown and cross-customer invoices return equivalent 404 responses. The public response excludes `customer_id`.

The MCP schema exposes only `get_invoice(invoice_id)`. The token and billing URL are trusted process configuration, not tool arguments; a new MCP child is created for an invocation. The HTTP client constrains invoice IDs and destinations, uses a fixed GET, disables redirects and ambient proxy configuration, and bounds response size and request/session time. This reduces the tool's input surface but does not make the host or credentials safe if the runtime is compromised.

HS256 and static invoices are demonstration substitutes for production Cognito/JWKS or another issuer, delegated token exchange, managed secrets, service authentication, and operational controls. The billing service must remain the authorization enforcement point. No invoice write endpoint is provided.

### D2 — development quality gates

The root `AGENTS.md` describes project invariants and test commands; the PR template requests evidence; `.github/workflows/ci.yml` defines checks for Python 3.12, tests, coverage, Ruff, Bandit, dependency auditing, secret scanning, and both acceptance demos. The local CI definition is not proof of a successful GitHub Actions run. The repository has no verified remote branch protection.

The full current suite and static-analysis details are recorded in [the D2 quality-gates report](d2-quality-gates.md). Bandit has two narrowly reviewed B608 suppressions for generated SQLite placeholder lists; values remain bound parameters. The CI threshold blocks Medium and High findings. The unfiltered local scan still reports Low subprocess-related findings and exits nonzero. These are documented prototype decisions, not a claim that the warnings disappear.

## Verification evidence

Automated checks were run locally on Windows. The test suite used Python 3.12.3; Ruff, Bandit, and pip-audit ran from the separate Python 3.14.0 tooling environment. Latest results:

| Command | Result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | 205 passed, 0 failed, 0 skipped |
| `.\.venv\Scripts\python.exe -m pytest --cov=e1_dependencies --cov=e6_mcp_tool --cov-fail-under=80 --cov-report=term-missing` | 205 passed; **82.71% (1,100/1,330 statements)**; 80% floor passed |
| `.\venv\Scripts\ruff.exe check .` and `format --check .` | Both passed; 39 files already formatted |
| `.\venv\Scripts\python.exe -m bandit -r e1_dependencies e6_mcp_tool -ll` | Passed blocking threshold; 0 unresolved Medium/High (7 Low remain in the unfiltered scan) |
| `.\venv\Scripts\python.exe -m pip_audit -r requirements.txt` | No known vulnerabilities found |
| `.\.venv\Scripts\python.exe -m e1_dependencies.demo` | Passed real local Git inheritance and ancestry checks |
| `.\.venv\Scripts\python.exe -m e6_mcp_tool.demo` | Passed all six authorization and input scenarios |

The E1 demo output included `Task A initial status: READY`, `Task B initial status: WAITING`, rejection of premature child execution, successful parent completion and child release at the pinned parent commit, verified commit ancestry and combined changes, unchanged `main`, and `DEMONSTRATION PASSED`. The E6 output ended with all six scenario results and `E6 MCP DEMONSTRATION PASSED`.

The E1 demo passed its real local Git ancestry and acceptance checks. The E6 demo passed authorized retrieval, cross-customer denial, second-customer retrieval, missing-scope, expired-token, and invalid-input scenarios. Earlier E1-only and E6-only reports are stage-specific measurements, not alternatives to the later combined-suite coverage. Both standalone references remain simulated/local; neither creates a remote PR or contacts production billing.

These are command/test observations, not human verification. GitHub Actions was not dispatched, branch protection was not queried, and no manual author acceptance is claimed. Tool versions and network-backed dependency-audit results are time-bound; the requirements are not a fully locked dependency set.

## Integration with the ABCA reference platform

The local snapshot `../sample-autonomous-cloud-coding-agents-main/` is the ABCA project. Its README already describes sub-issue orchestration, and the source implements a dependency DAG. `cdk/src/handlers/shared/linear-subissue-fetch.ts` and `jira-subissue-fetch.ts` discover blocker relationships; `orchestration-dag.ts::validateDag` rejects cycles, dangling edges, and duplicate IDs and returns topological layers. `orchestration-store.ts::OrchestrationChildRow` persists `depends_on`, child status, task ID, and a child branch name. `orchestration-reconcile.ts::computeReconcilePlan` releases a child when all predecessors succeed and propagates failure to descendants. `orchestration-release.ts::releaseChild` owns idempotent child creation and release.

Therefore, E1 integration should extend this existing orchestration, not add a competing scheduler. The central task API contracts are `cdk/src/handlers/shared/types.ts::CreateTaskRequest` and `TaskRecord`; admission and persistence are in `create-task-core.ts`, while orchestration begins in `orchestrate-task.ts` and the shared orchestrator. Preserve the existing idempotency key and conditional release transition. Add explicit accepted-result metadata and a pinned predecessor commit to the orchestration/task record and invocation contract. In the current snapshot, `orchestration-base-branch.ts::selectBaseBranch` selects branch names for linear stacking and merges predecessor branches for diamond graphs; `agent/src/repo.py` checks out those refs. A branch name can move, so E1's stronger exact-commit guarantee requires recording and checking out a commit SHA, not merely reusing `child_branch_name`.

Acceptance should also be stricter than “terminal task succeeded.” `orchestration-reconcile.ts` treats `COMPLETED` with `build_passed` absent as success for compatibility with older records. For new dependency releases, require explicit successful build/test evidence and the expected commit SHA, while preserving a documented migration policy for old task records. Implement this through the existing post-run verification (`agent/src/post_hooks.py`), result persistence (`agent/src/task_state.py`), and orchestration reconciliation. Validate races, duplicate terminal events, recovery, graph failures, and exact commit ancestry in the existing CDK/agent test suites. The snapshot already has extensive `AGENTS.md`, `mise run build`, and security workflows, so the useful D2 addition is E1-specific evidence and test gates, not another generic CI framework.

## Integration with the Agentic Platform reference

The local snapshot `../sample-agentic-platform-d94cc2fe58f530e47a1c51e032fa30f269690198/` has shared FastAPI middleware and MCP examples. `core/middleware/auth/auth_middleware.py` places a verified result on `request.state.auth`; `core/models/auth_models.py` defines `AgenticPlatformAuth` and `UserAuth`; and `core/context/request_context.py` exposes request context. `core/middleware/auth/token_verifier.py` uses Cognito JWKS and RS256, while `token_auth_converter.py` maps Cognito claims to user/service identity. These are the natural identity integration points, but the standalone `customer_id` must not be copied from an MCP argument or an unverified profile field.

Before using the existing verifier for billing authorization, align its policy with the billing service's trusted issuer, audience, and required scopes. The inspected verifier explicitly sets `verify_aud` to false; `AuthMiddleware` also injects a mock identity when `ENVIRONMENT=local`. Those behaviors mean local middleware execution is not authentication evidence. Production must validate the intended Cognito token type and claims, map the verified subject to the customer through a trusted source, and have the billing API independently enforce tenant ownership.

For MCP, `mcp_server/bedrock_kb_mcp_server/server.py` demonstrates `FastMCP` tool registration; `agent/jira_agent/jira_agent.py` demonstrates stdio discovery and invocation through `MCPClient`. A suitable extension is a dedicated invoice server under `src/agentic_platform/mcp_server/`, with a narrow `invoice_id` schema and read-only annotation, plus an agent/workflow registration for only tasks that need it. Do not copy the Jira example's broad `**os.environ` child environment for billing credentials. Pass only explicitly allowlisted configuration, bind a short-lived delegated token to the current user/request, and avoid reusing one process-scoped token across tenants in a warm agent. Test actual MCP discovery, tenant isolation, expiry, denied scope, bounded upstream responses, and process cleanup.

## D2, authorship, and remaining work

The standalone instructions, PR template, and CI workflow are a small reference for quality-gate design. ABCA already has root and package `AGENTS.md` files and `build.yml`/security workflows. Agentic Platform has `src/agentic_platform/AGENTS.md`, `make test`/`make security` guidance, and an ECR workflow in its local snapshot. A focused extension would add pull-request test, lint, dependency/secret, and security checks where absent, with least-privilege permissions and required human review. Neither snapshot's remote settings were inspected; their local directories are source snapshots without `.git`, so their upstream revision and remote CI/branch-protection status cannot be established here. No reference repository was modified.

AI assistance was used iteratively for requirement analysis, implementation, test design, interpreting command results, and documentation across the available task history. This session is an AI assistant using Copilot SDK in VS Code. Repository artifacts do not establish whether earlier work was performed with standalone ChatGPT or Codex products, so this report does not claim either specifically. In general, conversational AI can help explain and plan, while coding agents can inspect and edit repository files; neither substitutes for reviewing diffs, running checks, or human approval. The author should name any additional tools only if they can personally confirm that use.

### Production work still required

Before production use, replace SQLite with a durable coordination store and worker leases; add crash recovery, idempotency for external effects, observability, and operating limits; execute untrusted repository code in an OS-level sandbox; deploy authenticated APIs with least-privilege service identities; use Cognito/JWKS or another managed issuer and delegated, short-lived billing tokens; protect secrets, restrict network egress, and add audit/rate controls. Pin dependencies/actions, run remote CI, establish branch protection, review findings, and obtain independent human security and correctness review. These are recommendations, not implemented or verified results.
