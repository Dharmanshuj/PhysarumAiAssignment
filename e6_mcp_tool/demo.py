"""End-to-end demonstration of the local billing API and MCP invoice tool."""

import asyncio
import secrets
import socket
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import jwt
import uvicorn

from e6_mcp_tool.auth import AuthConfig
from e6_mcp_tool.billing_api import create_app
from e6_mcp_tool.generate_token import generate_token
from e6_mcp_tool.mcp_client import MCPToolInvocation, invoke_invoice_tool
from e6_mcp_tool.models import InvoiceStatus


@asynccontextmanager
async def _local_billing_api(auth_config: AuthConfig) -> AsyncGenerator[str, None]:
    """Run an isolated loopback API on an OS-assigned port for the demo."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    listener.setblocking(False)
    host, port = listener.getsockname()

    server = uvicorn.Server(
        uvicorn.Config(
            create_app(auth_config=auth_config),
            host=host,
            port=port,
            log_level="critical",
            access_log=False,
        )
    )
    server_task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(10):
            while not server.started:
                if server_task.done():
                    await server_task
                    raise RuntimeError("Local billing API stopped before startup")
                await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        if not server_task.done():
            try:
                await asyncio.wait_for(server_task, timeout=5)
            except TimeoutError:
                server.force_exit = True
                await server_task
        listener.close()


async def _run_demonstration() -> None:
    config = AuthConfig(
        secret=secrets.token_urlsafe(48),
        issuer="physarum-e6-demo",
        audience="physarum-billing-demo",
    )
    customer_one_token = generate_token(config, "CUST-001")
    customer_two_token = generate_token(config, "CUST-002")
    no_scope_token = generate_token(
        config,
        "CUST-001",
        include_invoice_read=False,
    )
    expired_token = _expired_token(config)

    async with _local_billing_api(config) as billing_api_base_url:
        authorized = await invoke_invoice_tool(
            "INV-001",
            access_token=customer_one_token,
            billing_api_base_url=billing_api_base_url,
        )
        _require(
            authorized.invoice is not None
            and authorized.invoice.invoice_id == "INV-001"
            and authorized.invoice.amount == 5000
            and authorized.invoice.currency == "INR"
            and authorized.invoice.status is InvoiceStatus.PAID,
            "CUST-001 did not receive the expected authorized invoice",
        )
        _require("get_invoice" in authorized.tool_names, "MCP tool discovery failed")
        _require(
            set(authorized.input_schema.get("properties", {})) == {"invoice_id"},
            "MCP tool exposed unexpected input fields",
        )
        print(
            "Scenario 1: authorized retrieval passed "
            f"(invoice={authorized.invoice.invoice_id}, amount={authorized.invoice.amount} "
            f"{authorized.invoice.currency}, status={authorized.invoice.status.value})"
        )

        cross_customer = await invoke_invoice_tool(
            "INV-003",
            access_token=customer_one_token,
            billing_api_base_url=billing_api_base_url,
        )
        _require_error(cross_customer, "INVOICE_NOT_FOUND", "Cross-customer access was not denied")
        print("Scenario 2: CUST-001 cross-customer request denied without invoice data")

        other_customer = await invoke_invoice_tool(
            "INV-003",
            access_token=customer_two_token,
            billing_api_base_url=billing_api_base_url,
        )
        _require(
            other_customer.invoice is not None
            and other_customer.invoice.invoice_id == "INV-003"
            and other_customer.invoice.amount == 12000,
            "CUST-002 did not receive its authorized invoice",
        )
        print(
            f"Scenario 3: separate CUST-002 session retrieved {other_customer.invoice.invoice_id}"
        )

        missing_scope = await invoke_invoice_tool(
            "INV-001",
            access_token=no_scope_token,
            billing_api_base_url=billing_api_base_url,
        )
        _require_error(missing_scope, "PERMISSION_DENIED", "Missing scope was not denied")
        print("Scenario 4: valid token without invoice:read denied")

        expired_auth = await invoke_invoice_tool(
            "INV-001",
            access_token=expired_token,
            billing_api_base_url=billing_api_base_url,
        )
        _require_error(expired_auth, "AUTHENTICATION_FAILED", "Expired token was not rejected")
        print("Scenario 5: expired authentication rejected")

        invalid_input = await invoke_invoice_tool(
            "INV-ABC",
            access_token=customer_one_token,
            billing_api_base_url=billing_api_base_url,
        )
        _require_error(invalid_input, "INVALID_INVOICE_ID", "Invalid invoice ID was not rejected")
        print("Scenario 6: invalid tool input rejected before billing lookup")

    print("E6 MCP DEMONSTRATION PASSED")


def _expired_token(config: AuthConfig) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "iss": config.issuer,
            "aud": config.audience,
            "sub": "demo-user-CUST-001",
            "customer_id": "CUST-001",
            "scope": "invoice:read",
            "exp": now - timedelta(seconds=1),
        },
        config.secret,
        algorithm="HS256",
    )


def _require_error(result: MCPToolInvocation, expected_code: str, message: str) -> None:
    _require(
        result.is_error and result.invoice is None and result.error_code == expected_code,
        message,
    )


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    try:
        asyncio.run(_run_demonstration())
    except Exception as error:
        print(f"E6 MCP DEMONSTRATION FAILED: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
