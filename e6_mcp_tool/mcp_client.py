"""MCP stdio client that discovers and invokes the invoice tool."""

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import ValidationError

from e6_mcp_tool.billing_client import DEFAULT_BILLING_API_BASE_URL
from e6_mcp_tool.models import PublicInvoice

_ERROR_MESSAGES = {
    "INVALID_INVOICE_ID": "Invoice ID format is invalid",
    "INVALID_BILLING_CONFIGURATION": "Billing service configuration is unavailable",
    "AUTHENTICATION_FAILED": "Billing authentication failed",
    "PERMISSION_DENIED": "Invoice access is not permitted",
    "INVOICE_NOT_FOUND": "Invoice not found or inaccessible",
    "RATE_LIMITED": "Billing service is rate limiting requests",
    "BILLING_SERVICE_ERROR": "Billing service is temporarily unavailable",
    "BILLING_CONNECTION_ERROR": "Billing service could not be reached",
    "BILLING_TIMEOUT": "Billing service request timed out",
    "INVALID_BILLING_RESPONSE": "Billing service returned an invalid response",
    "RESPONSE_TOO_LARGE": "Billing service response exceeded the size limit",
    "UNEXPECTED_REDIRECT": "Billing service returned an unexpected redirect",
    "INTERNAL_ERROR": "Invoice retrieval failed",
}
_ERROR_CODE_PATTERN = re.compile(r"\b([A-Z][A-Z0-9_]+):")
MCP_SESSION_TIMEOUT_SECONDS = 20.0


class MCPClientError(RuntimeError):
    """Sanitized failure while connecting to the trusted local MCP server."""


@dataclass(frozen=True, slots=True)
class MCPToolInvocation:
    """Discovered tool metadata and one parsed MCP invocation result."""

    tool_names: tuple[str, ...]
    input_schema: dict[str, Any]
    invoice: PublicInvoice | None
    error_code: str | None
    error_message: str | None

    @property
    def is_error(self) -> bool:
        return self.error_code is not None


def build_server_parameters(
    *,
    access_token: str,
    billing_api_base_url: str = DEFAULT_BILLING_API_BASE_URL,
) -> StdioServerParameters:
    """Configure a child with only its trusted identity and billing destination."""
    project_root = Path(__file__).resolve().parents[1]
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "e6_mcp_tool.mcp_server"],
        env={
            "BILLING_ACCESS_TOKEN": access_token,
            "BILLING_API_BASE_URL": billing_api_base_url,
        },
        cwd=project_root,
    )


async def invoke_invoice_tool(
    invoice_id: str,
    *,
    access_token: str | None = None,
    billing_api_base_url: str | None = None,
) -> MCPToolInvocation:
    """Start an isolated server, discover its tool, invoke it, and close it."""
    trusted_token = os.environ.get("BILLING_ACCESS_TOKEN") if access_token is None else access_token
    if not trusted_token:
        raise MCPClientError("A trusted BILLING_ACCESS_TOKEN is required")
    trusted_base_url = (
        os.environ.get("BILLING_API_BASE_URL", DEFAULT_BILLING_API_BASE_URL)
        if billing_api_base_url is None
        else billing_api_base_url
    )
    server_parameters = build_server_parameters(
        access_token=trusted_token,
        billing_api_base_url=trusted_base_url,
    )

    try:
        async with asyncio.timeout(MCP_SESSION_TIMEOUT_SECONDS):
            async with stdio_client(server_parameters, errlog=sys.stderr) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    tool_list = await session.list_tools()
                    tools = {tool.name: tool for tool in tool_list.tools}
                    tool = tools.get("get_invoice")
                    if tool is None:
                        raise MCPClientError("The MCP server did not register get_invoice")

                    input_schema = tool.inputSchema
                    properties = input_schema.get("properties", {})
                    required = input_schema.get("required", [])
                    if set(properties) != {"invoice_id"} or required != ["invoice_id"]:
                        raise MCPClientError("The MCP tool exposes an unexpected input schema")

                    result = await session.call_tool(
                        "get_invoice",
                        {"invoice_id": invoice_id},
                    )
                    if result.isError:
                        error_code = _extract_error_code(result)
                        return MCPToolInvocation(
                            tool_names=tuple(tools),
                            input_schema=input_schema,
                            invoice=None,
                            error_code=error_code,
                            error_message=_ERROR_MESSAGES.get(
                                error_code,
                                "Invoice retrieval failed",
                            ),
                        )

                    if not isinstance(result.structuredContent, dict):
                        raise MCPClientError("The MCP tool returned no structured invoice")
                    try:
                        invoice = PublicInvoice.model_validate(result.structuredContent)
                    except ValidationError:
                        raise MCPClientError(
                            "The MCP tool returned an invalid invoice schema"
                        ) from None
                    return MCPToolInvocation(
                        tool_names=tuple(tools),
                        input_schema=input_schema,
                        invoice=invoice,
                        error_code=None,
                        error_message=None,
                    )
    except TimeoutError:
        raise MCPClientError("MCP server communication timed out") from None
    except MCPClientError:
        raise
    except Exception:
        raise MCPClientError("MCP server communication failed") from None


def _extract_error_code(result: Any) -> str:
    for item in result.content:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            match = _ERROR_CODE_PATTERN.search(text)
            if match:
                return match.group(1)
    return "TOOL_ERROR"


async def _run_cli(invoice_id: str) -> int:
    try:
        result = await invoke_invoice_tool(invoice_id)
    except MCPClientError as error:
        print(f"Invoice retrieval failed: {error}", file=sys.stderr)
        return 1
    if result.is_error:
        print(json.dumps({"error": {"code": result.error_code, "message": result.error_message}}))
        return 1
    if result.invoice is None:
        print("Invoice retrieval failed", file=sys.stderr)
        return 1
    print(result.invoice.model_dump_json())
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Discover and call the local get_invoice MCP tool."
    )
    parser.add_argument("--invoice-id", required=True)
    arguments = parser.parse_args(argv)
    return asyncio.run(_run_cli(arguments.invoice_id))


if __name__ == "__main__":
    raise SystemExit(main())
