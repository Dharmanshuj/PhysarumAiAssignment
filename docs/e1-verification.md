# E1 Verification Report

## Scope and implementation

E1 provides validated task models, SQLite persistence, prerequisite scheduling,
local Git worktrees and commits, a synchronous FastAPI demonstration, and a
Task A → Task B end-to-end demo. The main components are
[models](../e1_dependencies/models.py),
[database](../e1_dependencies/database.py),
[repository](../e1_dependencies/repository.py),
[scheduler](../e1_dependencies/scheduler.py),
[Git client](../e1_dependencies/git_client.py),
[executor](../e1_dependencies/executor.py),
[API](../e1_dependencies/main.py), and
[demo](../e1_dependencies/demo.py).

Dependency edges can only point to tasks that already exist; task IDs are
generated internally. Duplicate and self-dependencies are rejected, and there
is no supported dependency-mutation endpoint. Therefore, the supported task
creation interface cannot create a cycle.

## Automated verification

Commands below were run from the standalone project root on Windows.

| Command | Result |
| --- | --- |
| `.\.venv\Scripts\python.exe -m pytest -v` | Python 3.12.3; **107 passed**, 0 failed, 0 skipped; 46.90 s |
| `.\venv\Scripts\python.exe -m pytest --cov=e1_dependencies --cov-report=term-missing -v` | Python 3.14.0; **107 passed**; 50.19 s; **93% total coverage** |
| `.\venv\Scripts\ruff.exe check .` | Passed |
| `.\venv\Scripts\ruff.exe format --check .` | Passed; 21 files already formatted |
| `.\venv\Scripts\python.exe -m bandit -r e1_dependencies` | Completed with exit code 1 because Bandit reported 7 Low and 2 Medium findings; 0 High |
| `.\.venv\Scripts\python.exe -m e1_dependencies.demo` | Passed; output recorded below |

The test runs emitted dependency deprecation warnings: pytest-asyncio warns
that its default fixture loop scope is not configured, and Starlette warns
about its current `httpx` TestClient integration. Neither caused a test
failure.

### Coverage by module

Coverage was measured on the available Python 3.14.0 environment because that
environment had pytest-cov installed; the complete suite was separately run on
the project's target Python 3.12.3 environment.

| Module | Coverage |
| --- | ---: |
| `__init__.py` | 100% |
| `database.py` | 100% |
| `demo.py` | 96% |
| `demo_actions.py` | 93% |
| `executor.py` | 91% |
| `git_client.py` | 87% |
| `main.py` | 95% |
| `models.py` | 100% |
| `repository.py` | 94% |
| `scheduler.py` | 95% |
| **Total** | **93% (765/819 statements)** |

Uncovered paths are primarily exceptional Git/subprocess cases, a few API and
repository error branches, and defensive validation failures. Coverage is a
measure of executed statements, not a guarantee of correctness.

## Dependency, transaction, and concurrency review

Automated tests verify readiness of independent tasks; waiting until every
prerequisite is accepted; missing, duplicate, self, and forward dependency
rejection; branch-source validation; and failure/cancellation propagation
through multiple dependency levels without affecting unrelated tasks.
Reconciliation is tested for release, blocking, idempotency, and not resetting
RUNNING tasks. Database tests verify foreign keys on each connection, unique
dependency relationships, rollback, and repeatable initialization.

Concurrency tests use separate `TaskRepository` instances/connections to the
same temporary SQLite database and synchronize competing threads with
barriers, not sleeps. They cover competing claims, concurrent prerequisite
completion, task creation racing parent completion, duplicate completion, and
conflicting completion results. The conditional claim inside an immediate
SQLite transaction prevents both tested workers from claiming the same READY
task. This is not a multi-process or distributed-worker qualification.

Parent completion and dependent release are separate database operations. A
crash between them can leave a dependent WAITING until reconciliation runs;
restart reconciliation repairs eligible waiting tasks. SQLite does not provide
distributed worker leases here, and a process crash can leave a task RUNNING.
The implementation does **not** claim exactly-once execution of external Git
operations.

## Git inheritance verification

The integration tests and standalone demo use real local Git repositories,
worktrees, commits, and ancestry checks (not mocked Git operations). The
automated checks confirmed:

- Task B is rejected while WAITING.
- Task A creates a commit and passes its tests before Task B becomes READY.
- Task B starts from Task A's exact recorded commit, even after Task A's branch
  advances.
- Task A's result commit is an ancestor of Task B's result commit.
- Task B's commit includes both the salary schema change and salary API.
- The original `main` commit remains unchanged.
- Worktrees are cleaned after success and failure; failed tests do not result
  in successful task completion.

`local-pr://...` values are simulated references only. No GitHub pull request
is created.

Actual output from the final `python -m e1_dependencies.demo` run:

```text
Task A initial status: READY
Task B initial status: WAITING
Premature Task B execution: correctly rejected while WAITING
Task A: COMPLETED, branch=physarum-task/fe42c514-9440-479a-9163-bd872e12c5cc, commit=c419ec90bae58a2a4b081697de8adb4dfed1e008, tests_passed=True
Task A simulated PR: local-pr://fe42c514-9440-479a-9163-bd872e12c5cc
Task B released: READY, inherited branch=physarum-task/fe42c514-9440-479a-9163-bd872e12c5cc, pinned commit=c419ec90bae58a2a4b081697de8adb4dfed1e008
Task B: COMPLETED, branch=physarum-task/39ad0c21-3471-4c21-8009-e6d058cb7bb1, commit=4f60c098002c65f1d4b4dc8165b63ec4d1716b52, tests_passed=True
Task B simulated PR: local-pr://39ad0c21-3471-4c21-8009-e6d058cb7bb1
Verified: Task A commit is an ancestor of Task B's commit.
Verified: Task B commit contains the salary schema and API changes.
Verified: main remains at its original commit.
DEMONSTRATION PASSED: both dependent tasks completed successfully.
```

## Security review

No confirmed SQL injection, shell injection, arbitrary task-description
execution, embedded credentials, or tracked database/`.env` files were found.
SQL data values are parameter-bound. The two Bandit B608 findings are caused by
constructing a count of literal `?` markers for `IN` clauses; task IDs remain
bound parameters and are not inserted into the SQL text.

This is the historical E1-only verification snapshot, before the later D2
review. The subsequent D2 work added narrowly scoped suppressions for these
two reviewed B608 findings; the current Bandit policy and results are in
[the D2 quality-gates report](d2-quality-gates.md).

Subprocess calls use argument lists, `shell=False`, and timeouts. B404/B603
flag the expected subprocess imports/calls. B607 flags the demo's `git`
executable lookup through `PATH`; this is accepted for the local demo's trusted
developer environment, not treated as safe for an attacker-controlled process
environment. Counts were B404 × 3, B603 × 3, B607 × 1, and B608 × 2. No
Bandit findings were suppressed at the time of this E1-only run.

Repository identifiers are resolved only through the configured repository
mapping, and coding actions come from a fixed registry. Task descriptions are
data, not commands. **Configured repositories must be trusted**: task
execution runs their tests, which can execute arbitrary code with the API
process's operating-system permissions. The API has no authentication and is
for loopback/local demonstration only; exposing it publicly or to an
untrusted network is unsafe.

Task failure details are sanitized before persistence/API output, including
Windows drive paths with backslash or forward-slash separators and UNC paths.
Unexpected API failures return generic error responses rather than tracebacks.

## Findings and corrections

### Medium

- **In-memory database configuration was incompatible with per-operation
  connections.** Initializing `:memory:` created a schema that disappeared on
  the next connection. The database initializer now rejects this unsupported
  configuration clearly; automated coverage verifies the rejection.
- **A persistent task database could be paired with the default temporary
  repository.** The app factory now requires an explicit repository mapping
  when a persistent database path is supplied, preventing misleading
  persistence across restarts.
- **Trusted repository execution is not sandboxed.** This is an explicit local
  prototype boundary, not a claim of safe execution for untrusted repositories.
  Configure only repositories whose code and tests are trusted.

### Low

- **Filesystem paths with spaces could leak through failure details.** Path
  redaction now covers Windows drive paths using either separator and UNC
  paths; regression tests exercise all three forms.
- **Bandit reports partial-path Git execution and subprocess use.** Calls use
  fixed argument structure, no shell, and bounded timeouts. `git` resolution
  through the local process `PATH` remains an accepted prototype limitation.
- **Bandit reports dynamic `IN` placeholder SQL as B608.** Only the number of
  placeholders is generated; values remain parameterized, so these are
  reviewed false positives rather than suppressed findings.

No Critical or High implementation defects were confirmed in this review.

## Remaining limitations and production work

- No authentication/authorization, isolation sandbox, resource quotas, or
  public-network hardening.
- Synchronous API execution is suitable only for this local demo. Production
  would need durable workers, leases/heartbeats, crash recovery, idempotency
  controls for external side effects, and operational monitoring.
- SQLite is a single-host prototype store; this has not been validated as a
  distributed coordination system.
- A database migration/versioning strategy and operational backup/restore
  procedures are not implemented.
- Git operations are local only; PR references are simulated and no remotes
  are updated.

## Human verification boundary

All results in this report are automated command/test observations from this
environment. No manual human verification by the assignment author is claimed.
The author should independently review the diff, verify the local API and
Swagger UI if desired, and confirm the trusted repository mapping before
running the demonstration server.
