"""MCP stdio server exposing one authenticated, read-only invoice tool."""

import logging
import os

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from e6_mcp_tool.billing_client import (
    DEFAULT_BILLING_API_BASE_URL,
    BillingClient,
    BillingClientError,
    validate_invoice_id,
)
from e6_mcp_tool.models import PublicInvoice

logger = logging.getLogger(__name__)

server = FastMCP(
    name="physarum-e6-invoices",
    instructions=(
        "Read invoices for the authenticated customer only. The caller's customer "
        "identity is bound to this server process and cannot be supplied as a tool argument."
    ),
    log_level="WARNING",
)


@server.tool(
    name="get_invoice",
    description="Retrieve an invoice belonging to the authenticated customer.",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    ),
    structured_output=True,
)
async def get_invoice(invoice_id: str) -> PublicInvoice:
    """Retrieve an invoice using only the process-scoped trusted bearer token."""
    try:
        validate_invoice_id(invoice_id)
        access_token = os.environ.get("BILLING_ACCESS_TOKEN")
        if not access_token:
            raise BillingClientError(
                "AUTHENTICATION_FAILED",
                "Billing authentication is unavailable",
            )
        base_url = os.environ.get("BILLING_API_BASE_URL", DEFAULT_BILLING_API_BASE_URL)
        client = BillingClient(base_url)
        return await client.get_invoice(invoice_id, access_token)
    except BillingClientError as error:
        raise ToolError(f"{error.code}: {error.public_message}") from None
    except Exception as error:
        logger.error("Unexpected billing tool failure (%s)", type(error).__name__)
        raise ToolError("INTERNAL_ERROR: Invoice retrieval failed") from None


if __name__ == "__main__":
    server.run(transport="stdio")
