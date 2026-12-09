# D2 Quality Gates

## 1. Purpose of `AGENTS.md`

The root `AGENTS.md` gives coding agents concise repository-specific context:
architecture, local commands, E1 correctness invariants, E6 security rules,
testing expectations, security practices, definition of done, and prohibited
actions. Agents should read relevant source/tests before edits and keep changes
minimal.

`AGENTS.md` is advisory documentation. It does not sandbox a process, block a
secret, validate a result, or enforce security. CI and independent review are
separate controls.

## 2. Repository-specific agent instructions

Instructions cover Python 3.12, E1 SQLite/task-claim/Git inheritance behavior,
E6 verified customer identity/read-only invoice access, real integration tests,
timeouts and cleanup, actual verification reporting, and prohibited secrets,
unverified claims, automatic merges, and unrequested infrastructure. See
`../AGENTS.md` for the complete instructions.

Do not put credentials, tokens, customer data, generated logs, temporary plans,
or broad generic policy copied from elsewhere into `AGENTS.md`. Keep it
actionable and update it when project invariants change.

## 3. Quality gates before trusting an agent PR

Before trusting an agent-generated change, require:

- Relevant unit and integration tests, including acceptance behavior affected
  by the change.
- Full regression tests, Ruff lint and formatting, and combined coverage.
- Bandit and dependency vulnerability results with findings reviewed.
- Secret scan and confirmation that no credentials were committed.
- Review of changed files, actual command output, and disclosed limitations.

For E1/E6 behavior changes, acceptance should include real local Git or MCP
protocol verification rather than only mocked outputs. Tests passing is
necessary evidence, not proof of security or architectural correctness.

## 4. Quality gates before merging

Before merge, require independent CI on the proposed change and target branch,
successful required status checks, resolution or explicit documented acceptance
of security findings, and human review. Reviewers should verify the behavior
against acceptance criteria and examine security-sensitive changes directly.
The PR template prompts for evidence but checking its boxes does not replace
these independent controls.

## 5. GitHub Actions workflow structure

`.github/workflows/ci.yml` runs for pushes to `main`, pull requests targeting
`main`, and manual `workflow_dispatch`. Each job uses Python 3.12 and has a
bounded timeout:

| Job check | What it verifies |
|---|---|
| Ruff lint and format | `ruff check .` and `ruff format --check .` |
| Unit and integration tests | Full `pytest -v` suite |
| Combined E1 and E6 coverage | Full suite, terminal/XML coverage, minimum 80%, coverage artifact |
| Bandit security analysis | Blocks unresolved Medium and High findings |
| Dependency vulnerability audit | `pip-audit` of `requirements.txt` and its resolved dependency graph |
| Gitleaks secret scan | Repository history/worktree scan; no repository secret is passed |
| E1 and E6 acceptance demonstrations | Real local Git dependency demo and local stdio MCP billing demo |

The workflow has `contents: read` permissions and does not use
`pull_request_target`. Gitleaks receives only the workflow's automatically
generated token with read permission, and PR comments are disabled. No
application or repository secrets are passed to pull-request code. The Gitleaks
action requires a license secret for organization-owned repositories; this
workflow intentionally does not configure or expose one, so an organization
must either supply its license under an appropriate trusted-workflow policy or
replace this with a CLI-based Gitleaks installation. Checkout does not persist
its read token in the worktree Git configuration. Required steps do not use
`continue-on-error`; a failing check fails its job. Coverage XML is uploaded as
a short-retention artifact even when the test step fails, if the file exists.

The workflow definition is present in the worktree, but it has not been run by
GitHub Actions. Its successful execution, action-version availability, and
artifact publication are not claimed.

## 6. Security scanning policy

### Bandit

The unfiltered local Bandit scan on Python 3.14.0 reported:

- **2 Medium B608** results at `e1_dependencies/repository.py` in
  `_load_dependency_rows` and `_rows_to_tasks`.
- **7 Low** results: B404/B603 on fixed subprocess use and B607 for resolving
  the `git` executable from the trusted process `PATH`.
- **0 High** results.

The two B608 warnings were inspected. Both construct an `IN` list from a count
of literal SQLite `?` markers; task IDs are supplied separately as bound
parameters. No identifier or user value is interpolated into those SQL
statements. The exact call sites,
`e1_dependencies/repository.py:395` (`_load_dependency_rows`) and
`e1_dependencies/repository.py:471` (`_rows_to_tasks`), now carry
`# nosec B608`. This is a reviewed false positive, not a general B608
exclusion.

Remaining Low subprocess findings are not Medium/High blockers. B404 flags
`e1_dependencies/demo.py:3`, `executor.py:4`, and `git_client.py:5`; B603 flags
the calls at `demo.py:163`, `executor.py:104`, and `git_client.py:265`; B607
flags `demo.py:156`. The subprocess calls use argument lists, `shell=False`,
and timeouts; the executor invokes only fixed registered actions. The demo's
`git` lookup through `PATH` is accepted only in the trusted local developer
environment. A compromised process `PATH` or untrusted repository remains
outside this prototype's trust boundary.

CI runs `python -m bandit -r e1_dependencies e6_mcp_tool -ll`. It fails for
unresolved Medium or High findings; any additional suppression needs a
call-site-specific justification and documentation. Run the unfiltered scan
locally when reviewing all informational Low findings.

### Dependency vulnerabilities

`pip-audit` scans the dependency graph resolved from `requirements.txt`. It
needs vulnerability database access; network/database failure is a failed or
incomplete check, never a successful audit. The requirements are not a lock
file, so CI resolves dependencies at run time; reproducible dependency locking
is a future improvement.

## 7. Secret protection

`.gitignore` excludes local environment files except `.env.example`, common
credential/JWT/key files, SQLite databases and sidecars, temporary workspaces,
Python and tool caches, coverage output, and ZIP/build artifacts. Gitleaks is
configured in CI to scan the repository history and worktree.

Repository scanning can detect known secret patterns in source/history; it
cannot protect secrets at runtime, guarantee detection of every credential, or
replace a secret manager, rotation, access controls, or incident response.
`.gitignore` prevents accidental addition by default but does not prevent
force-adds or exposure through other channels.

A local redacted heuristic scan of tracked and non-ignored worktree files found
three credential-assignment-pattern candidates, all in E6 test files. Review
confirmed they are synthetic test signing configuration/access-token fixtures;
the scanner printed only paths and categories, not values. It found no JWT
string, private-key header, or AWS access-key pattern. This heuristic scan is
not a substitute for Gitleaks. Gitleaks was not installed locally, so its
configured CI action has not been run in this environment. No real `.env` file
was present, and no files were staged.

## 8. Pull request review requirements

`.github/pull_request_template.md` asks for the change summary and reason,
affected components, implementation, tests, actual results, security impact,
limitations, reviewer considerations, and a checklist. Reviewers must confirm
the stated evidence against CI and inspect the change themselves; the
checklist is not a security approval.

### Trust versus merge approval

Before trusting an agent PR: local focused/full tests, relevant integration
tests, lint/format, security and dependency findings, demonstrated acceptance,
and concrete verification output must be reviewed.

Before merging: independent CI must pass on the proposed changes, required
security checks and findings must be addressed, a human must review the change,
the target branch must be current, and repository rules must be satisfied.
Passing tests do not alone establish safety or correctness.

## 9. Branch protection recommendation

Recommended `main` branch protection/ruleset:

- Require pull requests and at least one appropriate human approval.
- Require the seven named CI job checks above before merge; require the branch
  to be current with `main` when the repository's workflow permits.
- Dismiss stale approvals after new commits and require conversations to be
  resolved.
- Prevent unauthorized bypass, force pushes, and branch deletion.
- Require an appropriate reviewer for `.github/workflows/**`, `AGENTS.md`,
  authentication, authorization, and CI policy changes (for example through
  reviewed `CODEOWNERS` ownership).

Remote settings were not queried or changed. Branch protection is **not
verified as enabled**.

## 10. Actual local verification results

The baseline and final full-suite runs used Python **3.12.3** on Windows. The
Bandit and dependency-audit tools were available in the separate Python
**3.14.0** environment; no interpreter was installed or replaced.

### Baseline before D2 changes

- `python -m pytest -v`: **205 passed** in 83.00 seconds.
- Combined E1/E6 coverage: **82.77% (1,100/1,329 statements)**; 205 passed.
- `python -m pip_audit -r requirements.txt`: **No known vulnerabilities**.
- Unfiltered Bandit baseline: 7 Low, 2 Medium B608, 0 High; see the reviewed
  findings above.

### Final results

- `.\\.venv\\Scripts\\python.exe --version`: **Python 3.12.3**.
- `.\\.venv\\Scripts\\python.exe -m pytest -q`: **205 passed**, 0 failed,
  0 skipped; 77.05 seconds.
- `.\\.venv\\Scripts\\python.exe -m pytest --cov=e1_dependencies
  --cov=e6_mcp_tool --cov-report=term-missing --cov-fail-under=80`: **205 passed**,
  0 failed, 0 skipped; **82.71% combined coverage (1,100/1,330 statements)**;
  80% floor passed.
- Ruff 0.17.6 `check .`: **passed**. `format --check .`: **passed**; 39 files
  already formatted.
- Bandit 1.9.4 (Python 3.14.0), unfiltered scan: **7 Low, 0 Medium, 0 High**;
  two reviewed B608 findings are specifically suppressed. The unfiltered
  command exits 1 because Bandit reports the remaining Low findings.
  `python -m bandit -r e1_dependencies e6_mcp_tool -ll`, the CI blocking
  threshold, exits 0 with no unresolved Medium or High findings. Bandit emits
  informational warnings that the two targeted `nosec` markers suppress only
  the reviewed B608 rules.
- `python -m pip_audit -r requirements.txt` (pip-audit 2.10.1, Python
  3.14.0): **No known vulnerabilities found**; exit 0. The vulnerability
  database was reachable.
- `python -m e1_dependencies.demo`: passed. Task A started READY; Task B waited,
  then inherited the exact parent commit; actual commit ancestry and schema/API
  changes were verified; `main` remained unchanged.
- `python -m e6_mcp_tool.demo`: passed all six authorization, isolation,
  expired-token, scope, and invalid-input scenarios.
- Controlled temporary probes were removed after confirming that pytest,
  Ruff lint, Ruff formatting, and Bandit each returned a nonzero result for
  their respective injected test-only failure/violation.
- PyYAML parsed `.github/workflows/ci.yml`; all seven jobs have timeouts. No
  `actionlint` executable was available, so schema/action execution is
  unverified locally. The workflow was not dispatched to GitHub.
- `git diff --check` passed. No residual E6 MCP server process remained after
  the demo. The actual E1 worktree/demo resources were created in temporary
  directories and cleaned up.

## 11. Remote CI verification status

The workflow has not been dispatched to GitHub in this task. Remote CI status,
GitHub action execution, uploaded artifacts, and branch protection are
unverified. Do not treat the workflow YAML's presence as evidence of a passing
remote run.

## 12. Remaining limitations

- `requirements.txt` is not a fully locked dependency set. Runtime resolution
  can change between CI runs.
- Gitleaks is configured for CI but was not available as a local executable in
  this environment; its action result is unverified until remote CI runs.
- Gitleaks Action v3 requires a license for organization-owned repositories.
  The workflow does not provide a license secret; organization owners must
  configure a trusted approach or replace the action with the CLI.
- GitHub Actions use maintained major-version tags, not immutable commit SHAs.
  Pinning reviewed action SHAs and automating updates would further reduce
  supply-chain drift.
- The project remains a local prototype. SQLite, configured local Git
  repositories, demo HS256 authentication, and static invoice fixtures are not
  production infrastructure.
- This task did not configure remote branch protection or verify a remote
  repository.

## 13. Proposed improvements for the original reference repositories

The two reference projects are available beside this standalone repository as
local source snapshots. They were inspected but not modified. Their exact
integration paths, observed interfaces, and recommendations are documented in
[Update 2 — Extend the Standalone Backend Demonstration](Update_2_Extend.md).

Key findings: ABCA already has a dependency DAG, topological validation,
failure propagation, stacked-branch selection, idempotent child release, and
substantial agent instructions/CI. E1 integration should add explicit accepted
commit pinning and evidence requirements to those seams, not duplicate its
scheduler. The Agentic Platform already has Cognito/JWKS middleware and
FastMCP/stdio examples, but the inspected JWT verifier disables audience
verification and local middleware mode injects a mock identity. Production
billing integration must address those trust conditions, enforce customer
ownership in the billing service, and avoid forwarding broad process
environments to tool subprocesses. D2 should extend each reference project's
existing quality controls with targeted acceptance and security checks rather
than add redundant generic pipelines.

The snapshots do not contain Git metadata, so their upstream revisions and
remote CI or branch-protection state could not be established. All integration
suggestions are proposals; no remote settings or original repository files
were changed.
