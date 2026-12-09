# J1 — Evaluation of the AI-Generated Dependency Solution

## Original AI Solution

> “Add a depends_on list to each task. Run a scheduled function every minute that scans all tasks and starts any whose dependencies are COMPLETED.”

## What the AI Gets Right

Explicit, persisted dependency edges are sound; automatic release avoids manual
polling. Periodic reconciliation can recover a missed notification or a crash
between parent completion and child release. A simple scan may suit a small
prototype.

## Risks and Missing Requirements

A full sweep is **O(T + D)** if each edge is read once; N+1 queries add round
trips. Per-minute scans reread history, use idle I/O, delay work up to one
interval, and contend when overlapping. Completion should use indexed reverse
lookups, about **O(log D + k)** for k children, plus their prerequisites.
Retain bounded reconciliation because event updates can be missed.

Two schedulers can both read READY and start the same task, duplicating agent cost, Git changes, or PR creation. Claim with one atomic conditional update and accept it only when one row changed. Atomic claiming does not guarantee exactly-once external Git/PR effects.

Execution finished, tests passed, commit created, PR opened, merged, and
accepted are different milestones. Define policy: local work may accept a
tested commit without merge; production may require review or merge. Pin the
accepted SHA because branch names move.

Define missing, duplicate, self, cyclic, failed, and cancelled-edge behavior;
multiple prerequisites need a code-integration policy.

## Three Tests Before Trusting the Solution

1. **Concurrent claim:** use two repositories/connections to one file DB and a barrier to claim one READY task. Expect one successful claim and persisted RUNNING state. Risk: duplicate execution. Existing test: [`test_separate_workers_cannot_claim_same_task_concurrently`](../tests/test_scheduler.py), now asserting persisted state.
2. **Acceptance and Git pinning:** create A→B; reject B before A is accepted and reject invalid completion metadata; execute A with real Git, advance its branch, then execute B. Expect B's base SHA to remain A's accepted commit, ancestry to hold, and both changes in B. Risk: premature release or branch drift. Existing tests: [`test_task_a_and_task_b_inherit_real_git_commit`](../tests/test_executor.py), [`test_completion_without_valid_acceptance_result_is_rejected`](../tests/test_scheduler.py), [`test_completed_parent_without_valid_acceptance_metadata_does_not_release_task`](../tests/test_dependencies.py).
3. **Failure recovery:** create A→B→C and an unrelated READY task. Persist A as FAILED before propagation, reconcile twice. Expect B/C BLOCKED, unrelated task still READY, blocked claims refused, and the second pass unchanged. Risk: stranded descendants, cross-task impact, or duplicate recovery. New regression: [`test_failure_reconciliation_blocks_chain_and_preserves_unrelated_task`](../tests/test_scheduler.py); related tests cover propagation and reconciliation idempotency.

## What I Would Keep and Change

| Keep | Change |
|---|---|
| Explicit, persistent edges and automatic release | Query indexed dependents on completion rather than scan all history |
| Periodic reconciliation | Bound it to WAITING tasks; add leases/heartbeats for production |
| Simple small-project workflow | Define acceptance, atomic claims, failure propagation, idempotency, and exact commit pinning |

## Comparison With the Standalone E1 Implementation

[`TaskRepository.create_task`](../e1_dependencies/repository.py) validates
existing edges and inserts task plus dependencies in one `BEGIN IMMEDIATE`
transaction. IDs are generated; missing, self, and duplicate edges are
rejected, and there is no mutation route, so the supported interface cannot
introduce cycles. [`database.py`](../e1_dependencies/database.py) defines
foreign keys, a status index, and a reverse dependency index. Completion
evaluates affected children; `/scheduler/reconcile` explicitly rechecks
indexed WAITING tasks—it is not a one-minute timer.

`claim_task` conditionally changes READY to RUNNING and succeeds only when
`rowcount == 1`. Completion requires RUNNING, passing tests, and nonempty
branch, commit, and PR-reference metadata; the repository does not verify that
the commit exists in Git. The executor creates the real local commit.
Failed/cancelled parents block children; identical completion replays are
idempotent and conflicting results are rejected. The demo's `local-pr://` is
not proof of merge or review. A designated `branch_source_task_id` pins one
parent SHA; multiple dependencies are not automatically merged.

## Remaining Limitations

SQLite is single-host and write-contention limited. There are no leases,
heartbeats, or RUNNING-task crash recovery. Git and SQLite are not one
transaction; exactly-once external effects are not guaranteed. Worktrees
isolate Git state, not untrusted code: configured repository tests run with
process permissions. Production ABCA needs durable coordination,
recovery/fencing, explicit acceptance policy, sandboxing, and integration with
its existing orchestration—not a second scheduler.

## Verification Evidence

On Python 3.12.3, targeted selectors reported **11 passed** (including
parameterized guards); the full suite reported **206 passed**. Ruff lint
passed; format check passed with 40 files already formatted. The E1 demo
passed with real commits, pinned inheritance, verified ancestry, and unchanged
`main`.

```cmd
.\.venv\Scripts\python.exe -m pytest -q tests/test_scheduler.py::test_separate_workers_cannot_claim_same_task_concurrently tests/test_executor.py::test_task_a_and_task_b_inherit_real_git_commit tests/test_scheduler.py::test_failure_reconciliation_blocks_chain_and_preserves_unrelated_task tests/test_scheduler.py::test_completion_without_valid_acceptance_result_is_rejected tests/test_dependencies.py::test_completed_parent_without_valid_acceptance_metadata_does_not_release_task
.\.venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m ruff check .
.\venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m e1_dependencies.demo
```

The only J1 code/test changes are the recovery regression and persisted-state
assertion; the E1 runtime was not redesigned.

## Personal Verification

The author should inspect the three scenarios, new recovery test, real Git
inheritance test, [`TaskRepository.claim_task`](../e1_dependencies/repository.py),
and reconciliation route in [`main.py`](../e1_dependencies/main.py). These are
automated results, not personal verification.
