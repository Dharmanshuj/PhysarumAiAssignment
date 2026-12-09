# Repository Agent Instructions

## 1. Project overview

This repository contains local Python demonstrations of E1 task dependency
orchestration with Git inheritance and E6 read-only MCP invoice retrieval.
Python **3.12** is the intended runtime. D2 adds repository instructions and
automated verification; it does not add cloud services or an external LLM.

Inspect the existing implementation, tests, and documentation before editing.
Keep changes minimal, typed, maintainable, and consistent with existing
patterns. Do not treat passing tests as proof that a change is safe or correct.

## 2. Repository structure

- `e1_dependencies/`: models, SQLite persistence, scheduler, local Git executor,
  API, and Task A → Task B demonstration.
- `e6_mcp_tool/`: billing API, JWT validation, bounded HTTP client, MCP stdio
  server/client, token utility, and demonstration.
- `tests/`: E1 and E6 unit, integration, concurrency, Git, HTTP, and MCP tests.
- `docs/`: final acceptance report, E1/E6 verification reports, D2 quality gates,
  and reference-platform integration recommendations.
- `.github/workflows/ci.yml`: independent CI quality checks.
- `.github/pull_request_template.md`: evidence and reviewer checklist.

## 3. Supported Python version

Target Python 3.12. Run tests on Python 3.12 where available. Do not introduce
features that require a newer interpreter unless the supported version is
explicitly changed and validated.

## 4. Local development commands

Run from the repository root:

```text
python -m pytest -v
python -m pytest --cov=e1_dependencies --cov=e6_mcp_tool --cov-fail-under=80 --cov-report=term-missing --cov-report=xml
python -m ruff check .
python -m ruff format --check .
python -m bandit -r e1_dependencies e6_mcp_tool -ll
python -m pip_audit -r requirements.txt
python -m e1_dependencies.demo
python -m e6_mcp_tool.demo
```

Install the declared development and runtime dependencies with
`python -m pip install -r requirements.txt`. The 80% combined coverage floor is
based on the measured E1/E6 baseline; do not lower it to make a failing change
pass.

## 5. Architecture and coding conventions

- Keep E1 persistence in SQLite with parameterized SQL and explicit
  transaction boundaries. Keep Git execution in the configured local Git
  client and the fixed action registry.
- Keep E6 invoices read-only. Validate public models at boundaries; do not put
  customer identity, tokens, credentials, or service destinations in
  model-controlled tool arguments.
- Use argument-list subprocess calls, `shell=False`, bounded timeouts, and
  explicit cleanup. Git worktrees are not security sandboxes.
- Prefer focused changes, clear types, and existing helpers. Update directly
  related tests and documentation.

## 6. E1 correctness requirements

- A task must not execute until all dependencies satisfy acceptance criteria.
- Task claims must be atomic; concurrent workers must not claim the same task.
- Dependency acceptance requires successful execution and verification
  metadata.
- A dependent task must inherit the exact accepted prerequisite commit.
- Failed or cancelled prerequisites must block affected dependents without
  affecting unrelated tasks.
- Prevent dependency cycles through every supported creation or modification
  interface.
- Use only trusted repository configurations. Never execute arbitrary task
  descriptions as shell commands.
- Give subprocess operations appropriate timeouts and clean up worktrees.
- Do not describe external Git operations as exactly-once unless that guarantee
  is implemented and verified.
- Add regression tests when these invariants change.

## 7. E6 security requirements

- Customer identity comes only from verified authentication; the billing API
  independently enforces invoice ownership.
- Expose only approved model-controlled MCP arguments. Model input must not
  select credentials, identity, HTTP method, headers, or billing destination.
- Never use shared administrative billing credentials. Never persist or log
  user tokens, signing secrets, or authorization headers.
- Keep invoice operations read-only.
- Bound HTTP timeouts and response sizes. Do not follow redirects with
  credentials. Sanitize upstream errors.
- Cover cross-customer denial and identity isolation with regression tests.
- Verify actual MCP protocol discovery and invocation in integration tests.
- Require explicit review of authentication and authorization changes.

## 8. Testing requirements

- Add focused tests for changed behavior and edge cases. Keep tests
  deterministic and use temporary databases, repositories, and workspaces.
- Preserve real local Git and MCP stdio integration tests; do not replace them
  with mocks of the behavior being verified.
- Cover concurrent claims, commit inheritance, JWT validation, tenant
  authorization, bounded HTTP behavior, and session isolation when affected.
- Run relevant unit/integration tests and the full regression suite before
  reporting completion. Do not remove tests or weaken assertions to hide a
  failure.

## 9. Security requirements

- Run Ruff, Bandit, and `pip-audit`; review findings rather than silently
  ignoring them. CI blocks unresolved Medium and High Bandit findings. The
  two reviewed E1 B608 findings are locally suppressed at their exact call
  sites because only placeholder markers are interpolated and all task IDs
  remain bound parameters; see `docs/d2-quality-gates.md`.
- Keep local environment files, credentials, JWTs, databases, SQLite sidecars,
  temporary workspaces, caches, coverage files, and generated archives out of
  version control. Preserve `.env.example` as placeholder-only configuration.
- Do not expose repository secrets to untrusted pull request code. The workflow
  uses read-only permissions and does not use `pull_request_target`.
- `.gitignore` and static scanners do not protect runtime secrets. Never commit
  credentials or claim that repository instructions enforce security.

## 10. Definition of done

Before reporting a task complete:

1. Review the changed files and relevant existing code.
2. Run relevant unit and integration tests and the complete regression suite.
3. Run Ruff lint and formatting checks, Bandit, and dependency vulnerability
   scanning; record actual results.
4. Run relevant acceptance demonstrations and verify cleanup.
5. Update directly related documentation and disclose unresolved findings.
6. Distinguish local evidence from remote CI, branch-protection, and human
   review evidence. Never fabricate results or claim production readiness
   without evidence.

## 11. Prohibited actions

- Do not commit secrets, fabricate verification, hide failures, or suppress
  security findings without a specific documented justification.
- Do not automatically merge, push, change remote repository settings, or
  expose credentials to untrusted code.
- Do not add AWS infrastructure, external LLM integration, real customer data,
  or changes to the original reference repositories unless explicitly asked.
- Do not claim that `AGENTS.md`, tests, CI, or a checklist alone guarantees
  security or architectural correctness.