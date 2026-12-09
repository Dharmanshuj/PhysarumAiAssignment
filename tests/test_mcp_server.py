"""Real stdio MCP integration tests against the local authenticated billing API."""

import asyncio
import os
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client

import e6_mcp_tool.mcp_client as mcp_client_module
from e6_mcp_tool.auth import AuthConfig
from e6_mcp_tool.billing_api import create_app
from e6_mcp_tool.generate_token import generate_token
from e6_mcp_tool.mcp_client import (
    MCPClientError,
    build_server_parameters,
    invoke_invoice_tool,
)


@pytest.fixture
async def local_billing_api() -> AsyncIterator[tuple[str, AuthConfig]]:
    config = AuthConfig(
        secret="test-signing-secret-that-is-at-least-32-bytes",
        issuer="physarum-mcp-test",
        audience="billing-mcp-tests",
    )
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    listener.setblocking(False)
    host, port = listener.getsockname()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(auth_config=config),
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
                    raise RuntimeError("Test billing API stopped before startup")
                await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{port}", config
    finally:
        server.should_exit = True
        if not server_task.done():
            try:
                await asyncio.wait_for(server_task, timeout=5)
            except TimeoutError:
                server.force_exit = True
                await server_task
        listener.close()


@pytest.mark.asyncio
async def test_stdio_tool_discovery_schema_and_authorized_retrieval(
    local_billing_api: tuple[str, AuthConfig],
) -> None:
    base_url, config = local_billing_api
    result = await invoke_invoice_tool(
        "INV-001",
        access_token=generate_token(config, "CUST-001"),
        billing_api_base_url=base_url,
    )

    assert result.tool_names == ("get_invoice",)
    assert set(result.input_schema["properties"]) == {"invoice_id"}
    assert result.input_schema["required"] == ["invoice_id"]
    assert result.invoice is not None
    assert set(type(result.invoice).model_fields) == {
        "invoice_id",
        "amount",
        "currency",
        "status",
        "issued_at",
        "due_date",
    }
    assert result.invoice.invoice_id == "INV-001"
    assert result.invoice.amount == 5000
    assert result.invoice.currency == "INR"
    assert result.invoice.status.value == "PAID"


@pytest.mark.asyncio
async def test_customer_sessions_are_isolated_and_access_denials_are_sanitized(
    local_billing_api: tuple[str, AuthConfig],
) -> None:
    base_url, config = local_billing_api
    customer_one = generate_token(config, "CUST-001")
    customer_two = generate_token(config, "CUST-002")

    denied = await invoke_invoice_tool(
        "INV-003",
        access_token=customer_one,
        billing_api_base_url=base_url,
    )
    allowed = await invoke_invoice_tool(
        "INV-003",
        access_token=customer_two,
        billing_api_base_url=base_url,
    )
    missing = await invoke_invoice_tool(
        "INV-999",
        access_token=customer_one,
        billing_api_base_url=base_url,
    )

    assert denied.is_error
    assert denied.error_code == "INVOICE_NOT_FOUND"
    assert denied.invoice is None
    assert denied.error_message == missing.error_message
    assert allowed.invoice is not None
    assert allowed.invoice.invoice_id == "INV-003"
    assert customer_one not in (denied.error_message or "")
    assert customer_two not in (allowed.error_message or "")


@pytest.mark.asyncio
async def test_concurrent_mcp_sessions_keep_customer_identities_separate(
    local_billing_api: tuple[str, AuthConfig],
) -> None:
    base_url, config = local_billing_api
    customer_one_token = generate_token(config, "CUST-001")
    customer_two_token = generate_token(config, "CUST-002")

    (
        customer_one_owned,
        customer_two_owned,
        customer_one_denied,
        customer_two_denied,
    ) = await asyncio.gather(
        invoke_invoice_tool(
            "INV-001",
            access_token=customer_one_token,
            billing_api_base_url=base_url,
        ),
        invoke_invoice_tool(
            "INV-003",
            access_token=customer_two_token,
            billing_api_base_url=base_url,
        ),
        invoke_invoice_tool(
            "INV-003",
            access_token=customer_one_token,
            billing_api_base_url=base_url,
        ),
        invoke_invoice_tool(
            "INV-001",
            access_token=customer_two_token,
            billing_api_base_url=base_url,
        ),
    )

    assert customer_one_owned.invoice is not None
    assert customer_one_owned.invoice.invoice_id == "INV-001"
    assert customer_two_owned.invoice is not None
    assert customer_two_owned.invoice.invoice_id == "INV-003"
    assert customer_one_denied.error_code == "INVOICE_NOT_FOUND"
    assert customer_two_denied.error_code == "INVOICE_NOT_FOUND"


@pytest.mark.asyncio
async def test_permission_invalid_input_and_expired_authentication_fail_closed(
    local_billing_api: tuple[str, AuthConfig],
) -> None:
    base_url, config = local_billing_api
    no_scope = await invoke_invoice_tool(
        "INV-001",
        access_token=generate_token(
            config,
            "CUST-001",
            include_invoice_read=False,
        ),
        billing_api_base_url=base_url,
    )
    invalid_id = await invoke_invoice_tool(
        "INV-ABC",
        access_token=generate_token(config, "CUST-001"),
        billing_api_base_url=base_url,
    )
    expired = await invoke_invoice_tool(
        "INV-001",
        access_token=_expired_token(config),
        billing_api_base_url=base_url,
    )

    assert no_scope.is_error and no_scope.error_code == "PERMISSION_DENIED"
    assert invalid_id.is_error and invalid_id.error_code == "INVALID_INVOICE_ID"
    assert expired.is_error and expired.error_code == "AUTHENTICATION_FAILED"


@pytest.mark.asyncio
async def test_tool_arguments_cannot_override_process_scoped_identity_or_destination(
    local_billing_api: tuple[str, AuthConfig],
) -> None:
    base_url, config = local_billing_api
    token = generate_token(config, "CUST-001")
    parameters = build_server_parameters(
        access_token=token,
        billing_api_base_url=base_url,
    )
    assert parameters.env == {
        "BILLING_ACCESS_TOKEN": token,
        "BILLING_API_BASE_URL": base_url,
    }
    assert parameters.args == ["-m", "e6_mcp_tool.mcp_server"]
    assert token not in " ".join(parameters.args)

    async with stdio_client(parameters, errlog=None) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            discovered = await session.list_tools()
            assert [tool.name for tool in discovered.tools] == ["get_invoice"]
            schema = discovered.tools[0].inputSchema
            assert set(schema["properties"]) == {"invoice_id"}
            assert discovered.tools[0].annotations.readOnlyHint is True
            result = await session.call_tool(
                "get_invoice",
                {
                    "invoice_id": "INV-001",
                    "customer_id": "CUST-002",
                    "access_token": "attacker-controlled-token",
                    "billing_api_base_url": "http://127.0.0.1:1",
                    "method": "DELETE",
                    "headers": {"Authorization": "Bearer attacker-controlled-token"},
                },
            )

    assert not result.isError
    rendered = " ".join(
        item.text for item in result.content if isinstance(getattr(item, "text", None), str)
    )
    assert "attacker-controlled-token" not in rendered
    assert isinstance(result.structuredContent, dict)
    assert result.structuredContent["invoice_id"] == "INV-001"
    assert "customer_id" not in result.structuredContent


@pytest.mark.asyncio
async def test_mcp_session_timeout_terminates_unresponsive_child(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "mcp-child.pid"
    child_script = (
        "from pathlib import Path; import os, time; "
        f"Path({str(pid_file)!r}).write_text(str(os.getpid())); "
        "time.sleep(60)"
    )

    def hanging_server_parameters(
        *,
        access_token: str,
        billing_api_base_url: str,
    ) -> StdioServerParameters:
        return StdioServerParameters(
            command=sys.executable,
            args=["-c", child_script],
            env={
                "BILLING_ACCESS_TOKEN": access_token,
                "BILLING_API_BASE_URL": billing_api_base_url,
            },
            cwd=tmp_path,
        )

    monkeypatch.setattr(mcp_client_module, "MCP_SESSION_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(
        mcp_client_module,
        "build_server_parameters",
        hanging_server_parameters,
    )

    with pytest.raises(MCPClientError, match="timed out"):
        await invoke_invoice_tool(
            "INV-001",
            access_token="synthetic-timeout-token",
            billing_api_base_url="http://127.0.0.1:8001",
        )

    child_pid = int(pid_file.read_text(encoding="ascii"))
    if sys.platform == "win32":
        processes = subprocess.run(
            ["tasklist", "/FI", f"PID eq {child_pid}", "/FO", "CSV", "/NH"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
        )
        assert f'"{child_pid}"' not in processes.stdout
    else:
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)


def test_stdio_child_receives_no_unrelated_secrets_or_proxy_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UNRELATED_SECRET_SENTINEL", "not-for-child")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8899")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8899")

    inherited_environment = get_default_environment()
    parameters = build_server_parameters(
        access_token="synthetic-child-token",
        billing_api_base_url="http://127.0.0.1:8001",
    )

    assert "UNRELATED_SECRET_SENTINEL" not in inherited_environment
    assert "HTTP_PROXY" not in inherited_environment
    assert "HTTPS_PROXY" not in inherited_environment
    assert parameters.env is not None
    assert set(parameters.env) == {"BILLING_ACCESS_TOKEN", "BILLING_API_BASE_URL"}
    assert "synthetic-child-token" not in " ".join(parameters.args)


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
