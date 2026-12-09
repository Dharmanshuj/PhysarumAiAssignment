# E6 Security Review and Verification

## Assessment

E6 is verified as a local, read-only demonstration, not as a production billing
integration. Automated tests exercised JWT authentication, API-side customer
authorization, real MCP stdio discovery and invocation, bounded HTTP retrieval,
separate customer processes, and cleanup. No human verification is claimed.

The implementation uses MCP SDK **1.30.0** with the **stdio** transport. The
`mcp>=1.30,<2` dependency range preserves the FastMCP API used by this project.
The billing API is a local FastAPI service with deterministic in-memory invoice
records; it is not an AWS or Cognito integration.

## Threat model and trust boundaries

Assets are invoice information, the caller's short-lived bearer token, and the
JWT signing secret. Model-controlled input is limited to `invoice_id`. The
token and billing destination come from trusted runtime configuration and are
passed to an isolated MCP child process; the token is not an MCP argument, a
command-line argument, a database field, or normal demo output.

The billing API independently verifies the JWT signature using the explicitly
allowed HS256 algorithm, issuer, audience, required claims, expiration, and
`invoice:read` scope. It obtains customer identity only from those verified
claims, checks invoice ownership in the repository, and returns a generic 404
for unknown and inaccessible invoices. The HTTP client constructs a fixed GET
path after validating the invoice identifier and rejects redirects.

This boundary assumes that the process configuration and the configured HTTPS
billing service are trusted. A compromised host, a malicious trusted billing
service, or a token issued with an incorrect customer claim is outside what
this local demo can correct.

## Security findings

The delegated read-only review reported no confirmed vulnerabilities. A
controlled local-proxy regression test subsequently exposed an ambient proxy
credential-routing issue, which was corrected and retested. No external
systems were contacted.

| # | Severity | File | Lines | Vulnerability | Confidence |
|---|----------|------|-------|---------------|------------|
| 1 | 🟠 HIGH | `e6_mcp_tool/billing_client.py` | 66-79 | **Fixed:** HTTPX previously honored ambient proxy environment settings and a local proxy received the bearer authorization header. The client now sets `trust_env=False`; `test_ambient_proxy_configuration_cannot_receive_billing_credentials` verifies direct local delivery and no proxy request. | 10/10 |

No Critical, Medium, or Low security vulnerabilities were confirmed. Additional
correctness and test-quality hardening completed:

- The client now rejects an otherwise valid response whose `invoice_id` differs
  from the requested identifier.
- MCP initialization, discovery, and invocation now have a 20-second overall
  deadline. A deliberately unresponsive child test verifies timeout handling and
  process termination on Windows.
- The parameterized invalid-invoice test now actually submits each malformed
  value, including traversal, full URLs, encoded separators, query/fragment
  injection, Unicode, control characters, and a 100,000-character value.
- JWT tests now cover malformed required-claim types, and API error tests verify
  malformed credentials and invalid signatures are not echoed in responses or
  captured logs.
- Pytest's async fixture loop scope is explicitly set to `function`, removing
  the prior configuration deprecation warning without changing the intended
  test scope.

## Authentication and authorization guarantees

- Tokens are verified with `algorithms=["HS256"]`; the untrusted token header
  cannot choose the verification algorithm. Unsigned and unsupported-algorithm
  tokens are rejected.
- `exp`, `iss`, `aud`, `sub`, `customer_id`, and `scope` are required and
  validated. The signing secret must contain at least 32 UTF-8 bytes; there is
  no default secret.
- Missing, malformed, invalid-signature, expired, wrong-issuer, and
  wrong-audience credentials are rejected. The API uses a generic 401 and a
  Bearer challenge without echoing credentials.
- A valid token without `invoice:read` receives 403. The API checks ownership
  using the verified customer claim; customer query parameters and MCP arguments
  cannot override it.
- Customer 1 can retrieve `INV-001` and `INV-002`; customer 2 can retrieve
  `INV-003`. Cross-customer and nonexistent invoice lookups return equivalent
  404 responses.
- MCP discovery returns only `get_invoice`; its required input schema contains
  only `invoice_id`. The current FastMCP SDK ignores extra call arguments rather
  than rejecting them; a real-stdio regression test supplies conflicting
  customer, token, URL, method, and header values and verifies the call still
  uses the trusted process-scoped identity and destination. There are no
  invoice write tools or API routes.
- Each client invocation gets a separate child process and identity. A
  concurrent real-stdio test verifies two customers' successful and denied
  requests do not cross identities. The MCP SDK's inherited environment is
  allowlisted; the child receives only the explicitly supplied billing token
  and destination plus the SDK's safe platform variables.

## SSRF, resource bounds, and cleanup

`billing_client.py` accepts HTTPS destinations and loopback-only HTTP. The
destination is trusted process configuration, not model input. Invoice IDs
must match `INV-[0-9]{3}` before URL construction; the HTTP method is fixed to
GET, redirects are disabled, and ambient proxy settings are disabled. The
controlled local proxy regression test first failed against the original
behavior, confirming that the proxy received an Authorization header; it passes
after the fix.

The HTTP client has explicit connect/read/write/pool timeouts and a 10-second
overall deadline. It rejects oversized Content-Length values and bounds streamed
**decoded** response data at 64 KiB, including gzip responses and responses
without Content-Length. Tests cover a stream that continuously sends small
chunks, malformed JSON, unexpected fields, mismatched invoice IDs, redirects,
429 responses, service errors, and response-stream closure.

The MCP client bounds the entire process/session operation to 20 seconds. MCP
stdio contexts own process and stream cleanup; a hanging-child integration test
verifies termination. After two full demonstrations, the Windows process check
found **zero residual E6 MCP server processes**. Local API test servers bind to
ephemeral loopback ports and are shut down by fixture cleanup.

## Verification results

Environment: Python **3.12.3**, Windows, installed MCP SDK **1.30.0**. The
existing `.venv` was retained. `pytest-cov` was already declared in
`requirements.txt` but missing from that environment, so that declared package
was installed into the existing Python 3.12 environment to run the requested
coverage command; no Python version or interpreter was installed or replaced.

| Command | Result |
|---|---|
| `python -m pytest tests/test_auth.py tests/test_billing_api.py tests/test_billing_client.py tests/test_mcp_server.py -v` | 98 passed |
| `python -m pytest --cov=e6_mcp_tool --cov-report=term-missing -v` | 205 passed, 0 failed, 0 skipped; 79.50 seconds |
| `python -m pytest -q` | 205 passed, 0 failed, 0 skipped; 77.96 seconds |
| `ruff check .` | Passed |
| `ruff format --check .` | Passed; 36 files already formatted |
| `bandit -r e6_mcp_tool` | No findings; Bandit 1.9.4 scanned 933 lines with no suppressed findings |
| `git diff --check` | Passed |

Coverage was measured on Python 3.12.3 and includes the complete suite:

This table is the E6-only phase measurement. The later combined E1/E6
measurement is recorded in [the D2 quality-gates report](d2-quality-gates.md).

| Module | Statements | Missed | Coverage |
|---|---:|---:|---:|
| `__init__.py` | 0 | 0 | 100% |
| `auth.py` | 77 | 8 | 90% |
| `billing_api.py` | 32 | 1 | 97% |
| `billing_client.py` | 102 | 10 | 90% |
| `billing_repository.py` | 13 | 0 | 100% |
| `demo.py` | 85 | 85 | 0% |
| `generate_token.py` | 32 | 15 | 53% |
| `mcp_client.py` | 98 | 29 | 70% |
| `mcp_server.py` | 26 | 26 | 0% |
| `models.py` | 36 | 1 | 97% |
| **Total** | **501** | **175** | **65%** |

The zero statement coverage shown for `demo.py` and `mcp_server.py` is a
limitation of parent-process coverage collection: both are exercised as
standalone commands or child processes and the subprocess coverage data is not
aggregated. Their execution was separately verified by the real stdio tests and
two CLI demonstrations. Remaining unexecuted branches include portions of the
token-generator and MCP-client CLI/error handling; the coverage percentage is
not evidence of correctness.

## Demonstration output

`python -m e6_mcp_tool.demo` was run twice. Both runs produced the same
sanitized output and exited successfully:

```text
Scenario 1: authorized retrieval passed (invoice=INV-001, amount=5000.00 INR, status=PAID)
Scenario 2: CUST-001 cross-customer request denied without invoice data
Scenario 3: separate CUST-002 session retrieved INV-003
Scenario 4: valid token without invoice:read denied
Scenario 5: expired authentication rejected
Scenario 6: invalid tool input rejected before billing lookup
E6 MCP DEMONSTRATION PASSED
```

## Remaining limitations

- HS256, static demo customers, and in-memory invoice data are local
  demonstration substitutes. There is no Cognito/JWKS integration, key
  rotation/revocation, production identity provider, or production secret
  manager.
- Process-scoped identity isolates these local client invocations, but is not a
  production multi-tenant identity propagation mechanism. Production must bind
  a verified, request-scoped user identity to the MCP session.
- The API is read-only and has no authentication rate limiter, audit pipeline,
  or production service-to-service authentication. It must not be exposed
  publicly.
- HTTPS destinations are trusted application configuration. The prototype
  does not implement service discovery allowlists, egress controls, DNS pinning,
  mTLS, or private-CA configuration. With `trust_env=False`, proxy and
  certificate environment variables are intentionally ignored; production
  private trust roots must be configured explicitly.
- Actual Cognito, billing production behavior, network policy, and host secret
  handling were not tested. No manual human verification was performed.

## Production integration considerations

1. Register the tool with the agent platform using MCP discovery; retain the
   narrow `invoice_id` schema and read-only annotation.
2. Bind a verified, request-scoped user identity to each MCP session. Do not
   accept tenant identity from model arguments.
3. Obtain a delegated, short-lived access token for that user with the billing
   service as audience and only the required invoice-read scope.
4. Have the billing service independently validate the token and authorize
   access to the invoice's tenant on every request.
5. Store signing keys and service credentials in the platform's secret manager;
   never place them in prompts, tool schemas, command arguments, or logs.
6. Require HTTPS to an explicitly trusted service destination, with appropriate
   certificate verification, egress restrictions, and preferably service
   identity such as mTLS where supported.
7. Apply rate limits and audit events while excluding tokens, authorization
   headers, invoice contents, and other sensitive values from logs.
8. Enforce tenant isolation in the billing data layer and maintain the
   bounded HTTP/MCP deadlines, response-size checks, and sanitized failures.

These are proposed production integration controls; they are not implemented
by this local prototype.

## Worktree state

No commit was created. No `.env` file was present, no files were staged, and
`.gitignore` excludes `.env`, database files, virtual environments, caches, and
coverage artifacts. E1 files, including its demonstration, were not modified.
