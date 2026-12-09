# Final Acceptance Verification

## Overall assessment

**Local acceptance: PASS WITH DOCUMENTED LIMITATIONS.** E1, E6, and D2 were
reviewed against the standalone implementation, tests, and current
documentation. The full Python 3.12 test suite, combined coverage gate, Ruff,
Bandit blocking threshold, dependency audit, E1/E6 demonstrations, and a live
local billing API/MCP client flow were executed successfully.

This is not a production-readiness approval. GitHub Actions was not dispatched,
remote branch protection was not checked, and no independent human review or
manual author verification is claimed.

## Environment and reproducibility

- Windows; project `.venv` interpreter: Python **3.12.3**. The system `python`
  command resolves to Python 3.14.0, so test commands explicitly used the
  project interpreter.
- A new temporary Python 3.12.3 environment was created, installed from
  `requirements.txt`, ran all 205 tests and both demonstrations, then was
  removed. The isolated install emitted one
  `StarletteDeprecationWarning` because Starlette's `TestClient` currently uses
  `httpx` and warns that `httpx2` is the future integration. The tests still
  passed. The unpinned requirements make future resolution changes possible.
- Existing Python environments were not installed into or replaced. Ruff,
  Bandit, and pip-audit ran from the existing Python 3.14.0 tooling
  environment.
- Git version: `2.47.0.windows.2`.

## Test and coverage results

Fresh full-suite run on Python 3.12.3:

```text
.\.venv\Scripts\python.exe -m pytest --cov=e1_dependencies --cov=e6_mcp_tool --cov-fail-under=80 --cov-report=term-missing --cov-report=xml
205 passed in 146.80s
Required test coverage of 80% reached. Total coverage: 82.71%
```

| Component | Statements | Covered | Coverage |
|---|---:|---:|---:|
| E1 (`e1_dependencies`) | 829 | 774 | 93.37% |
| E6 (`e6_mcp_tool`) | 501 | 326 | 65.07% |
| Combined | 1,330 | 1,100 | 82.71% |

Coverage is below the aspirational 85% target but above the configured 80%
floor. The lower E6 percentage is partly because coverage is collected in the
pytest process: `mcp_server.py` and `demo.py` execute in subprocesses and show
0% in that report, despite being exercised by real stdio tests and the
standalone demo. `generate_token.py` and some MCP client and exceptional
cleanup paths also have uncovered branches. Coverage is not a correctness
guarantee.

The tests include separate-connection SQLite concurrency cases synchronized
with barriers, not arbitrary sleeps. They verify that only one worker claims a
READY task; two prerequisite completions release a child only after both are
accepted; concurrent task creation and parent completion do not strand a
child; and duplicate/conflicting completion events preserve terminal state.
Reconciliation and failure propagation through multiple dependency levels
are also covered. These are local SQLite tests, not distributed-worker
qualification.

## E1 acceptance demonstration

`.\.venv\Scripts\python.exe -m e1_dependencies.demo` ran against temporary
SQLite and real local Git repositories/worktrees. This is actual output from
the fresh run:

```text
Task A initial status: READY
Task B initial status: WAITING
Premature Task B execution: correctly rejected while WAITING
Task A: COMPLETED, branch=physarum-task/e2082521-e8b9-4ee1-b534-7a087c978734, commit=7a90c1c509989bdf22fde8d7db1f9adfa2c2a8d5, tests_passed=True
Task A simulated PR: local-pr://e2082521-e8b9-4ee1-b534-7a087c978734
Task B released: READY, inherited branch=physarum-task/e2082521-e8b9-4ee1-b534-7a087c978734, pinned commit=7a90c1c509989bdf22fde8d7db1f9adfa2c2a8d5
Task B: COMPLETED, branch=physarum-task/6a593ef8-4095-4fab-943d-257e3ac4cfad, commit=c21beffcd025343fbfb7988dfe579e41192ad473, tests_passed=True
Task B simulated PR: local-pr://6a593ef8-4095-4fab-943d-257e3ac4cfad
Verified: Task A commit is an ancestor of Task B's commit.
Verified: Task B commit contains the salary schema and API changes.
Verified: main remains at its original commit.
DEMONSTRATION PASSED: both dependent tasks completed successfully.
```

The `local-pr://` values are simulated references, not GitHub pull requests.
The demo's temporary database, repository, and worktrees were cleaned up.

## E6 acceptance demonstrations

`.\.venv\Scripts\python.exe -m e6_mcp_tool.demo` passed all scenarios:

```text
Scenario 1: authorized retrieval passed (invoice=INV-001, amount=5000.00 INR, status=PAID)
Scenario 2: CUST-001 cross-customer request denied without invoice data
Scenario 3: separate CUST-002 session retrieved INV-003
Scenario 4: valid token without invoice:read denied
Scenario 5: expired authentication rejected
Scenario 6: invalid tool input rejected before billing lookup
E6 MCP DEMONSTRATION PASSED
```

The documented Uvicorn command was also started on `127.0.0.1:8001` with an
ephemeral signing secret held only in the verification process. The live
checks returned health 200, unauthenticated 401, authorized invoice 200 with
only approved fields, and a generic cross-customer 404. The documented MCP
stdio client retrieved the authorized invoice; cross-customer and missing
scope requests returned sanitized denials. The API process was stopped by its
specific PID and its temporary logs were removed. The token value was not
printed or persisted by the verification script.

## Quality and security review

| Check | Result |
|---|---|
| `.\venv\Scripts\python.exe -m ruff check .` | Passed; Ruff 0.17.6 |
| `.\venv\Scripts\python.exe -m ruff format --check .` | Passed; 39 files already formatted |
| `.\venv\Scripts\python.exe -m bandit -r e1_dependencies e6_mcp_tool` | **Exit 1:** 7 Low, 0 Medium, 0 High |
| `.\venv\Scripts\python.exe -m bandit -r e1_dependencies e6_mcp_tool -ll` | Passed; no Medium or High findings |
| `.\venv\Scripts\python.exe -m pip_audit -r requirements.txt` | Passed; no known vulnerabilities found |
| `git diff --check` | Passed after final documentation edits |

The seven unfiltered Bandit Low findings are expected subprocess warnings:
B404/B603 on the fixed-argument subprocess usage and B607 for resolving the
local `git` executable through `PATH`. Calls use argument lists, `shell=False`,
and timeouts. E1 accepts only configured trusted repositories and registered
actions; it does not execute task descriptions. `PATH` trust and executing
tests from configured repositories remain local-prototype limitations, not
safe defaults for hostile process environments or untrusted code. The two
specifically scoped B608 suppressions are documented in the D2 report; only
placeholder-marker counts are interpolated and task IDs remain bound SQL
parameters. The unfiltered Bandit exit is disclosed, not suppressed.

Review found no confirmed exploitable SQL injection, shell injection,
authentication bypass, customer-identity spoofing, unsafe invoice write
operation, or credential leak. SQL values are parameterized. E6 identity comes
from verified claims, ownership is enforced by the billing API, and public
errors are sanitized. The E1 API is unauthenticated and is only suitable for
loopback demonstration; configured repositories must be trusted.

The secret review scanned 44 non-ignored worktree files and 71 reachable Git
objects using high-confidence credential markers; it found no private-key,
cloud-key, provider-token, or JWT-literal markers. A separate generic
credential-assignment heuristic previously flagged three synthetic E6 test
fixtures, confirmed as test configuration without printing their values.
Gitleaks was not installed locally; the custom scans are not a substitute for
the configured Gitleaks CI action. No `.env`, tracked database, key, PEM, or
archive file was present. `.env.example` contains placeholders only, and
`.gitignore` excludes environment files and generated data.

## D2, documentation, and remote checks

The CI workflow defines seven jobs for lint/format, tests, coverage, Bandit,
dependency audit, secret scanning, and acceptance demos. The checked-in YAML
is evidence of configuration only:

- Remote GitHub Actions execution, artifacts, and branch-protection settings
  are **NOT VERIFIED**.
- The workflow uses maintained action major-version tags rather than immutable
  commit SHAs.
- Gitleaks Action v3 has an organization-license caveat documented in the D2
  report.
- `requirements.txt` is not a fully locked dependency set. The isolated latest
  resolution's Starlette deprecation warning reinforces the need to review
  dependency compatibility as libraries evolve.
- SQLite is single-host coordination with no distributed worker leases.
  External Git/database operations do not have an exactly-once guarantee.
- HS256, static invoice fixtures, and local repositories are demonstrations,
  not production Cognito/JWKS, billing, or code-execution isolation.

README commands were reviewed against the implementation. The documented
Uvicorn/API and MCP client commands were exercised locally. The E1/E6 reports
remain stage-specific evidence; their earlier coverage numbers are historical
measurements, while the combined result above is the fresh acceptance rerun.
No reference snapshot was modified.

## Corrections and remaining work

No confirmed code correctness or security defect required a code change during
this final acceptance review. Documentation now links this consolidated
report and explains the unfiltered Bandit exit. The Starlette deprecation,
unlocked dependency set, unfiltered Bandit Low warnings, and unverified remote
checks are disclosed rather than hidden or suppressed.

Before production use, replace the local SQLite/demo boundaries with durable
worker coordination and leases, crash recovery, idempotency controls for
external effects, sandboxed execution for untrusted code, a production
identity provider and managed secrets, service/network controls, monitoring,
and independent security review.

## Human verification boundary and submission state

All findings here are automated local observations by the AI assistant. No
manual human verification by the assignment author is claimed. The author
should review the final diff, verify the intended remote repository and branch,
confirm remote CI and branch protection, and inspect archive contents before
submission.

At the start of this final review, `main` was at `fcb6c9b` and matched
`origin/main`; the worktree was clean. This report and its README/AGENTS
references are uncommitted documentation changes. No commit, push, archive,
remote-setting change, or history rewrite was performed.
