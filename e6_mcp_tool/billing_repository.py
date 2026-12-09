"""Read-only in-memory invoice repository for the local billing API."""

from datetime import date, datetime, timezone
from decimal import Decimal
from types import MappingProxyType
from typing import Mapping

from e6_mcp_tool.models import Invoice, InvoiceStatus


class BillingRepository:
    """Expose deterministic invoice records without write operations."""

    def __init__(self) -> None:
        self._invoices: Mapping[str, Invoice] = MappingProxyType(
            {
                "INV-001": Invoice(
                    invoice_id="INV-001",
                    customer_id="CUST-001",
                    amount=Decimal("5000.00"),
                    currency="INR",
                    status=InvoiceStatus.PAID,
                    issued_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
                    due_date=date(2026, 11, 30),
                ),
                "INV-002": Invoice(
                    invoice_id="INV-002",
                    customer_id="CUST-001",
                    amount=Decimal("8000.00"),
                    currency="INR",
                    status=InvoiceStatus.PENDING,
                    issued_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
                    due_date=date(2026, 12, 31),
                ),
                "INV-003": Invoice(
                    invoice_id="INV-003",
                    customer_id="CUST-002",
                    amount=Decimal("12000.00"),
                    currency="INR",
                    status=InvoiceStatus.PAID,
                    issued_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
                    due_date=date(2026, 10, 31),
                ),
            }
        )

    def get_invoice(self, invoice_id: str, customer_id: str) -> Invoice | None:
        """Return an invoice only when both the identifier and owner match."""
        invoice = self._invoices.get(invoice_id)
        if invoice is None or invoice.customer_id != customer_id:
            return None
        return invoice
