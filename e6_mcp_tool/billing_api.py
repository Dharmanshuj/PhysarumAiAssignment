"""Authenticated, read-only FastAPI billing service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Request

from e6_mcp_tool.auth import AuthConfig, require_invoice_read
from e6_mcp_tool.billing_repository import BillingRepository
from e6_mcp_tool.models import AuthenticatedIdentity, Invoice, PublicInvoice


def create_app(
    *,
    auth_config: AuthConfig | None = None,
    billing_repository: BillingRepository | None = None,
) -> FastAPI:
    """Create the billing API; load missing JWT configuration at startup."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.auth_config = (
            auth_config if auth_config is not None else AuthConfig.from_environment()
        )
        application.state.billing_repository = (
            billing_repository if billing_repository is not None else BillingRepository()
        )
        yield
        del application.state.auth_config
        del application.state.billing_repository

    application = FastAPI(
        title="Physarum E6 Mock Billing API",
        description=(
            "Local-only read-only invoice API using demonstration HS256 JWTs. "
            "Production authentication should use Cognito/JWKS and this service "
            "must not be exposed publicly."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    @application.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get(
        "/invoices/{invoice_id}",
        response_model=PublicInvoice,
        tags=["invoices"],
    )
    def get_invoice(
        invoice_id: Annotated[str, Path(pattern=r"^INV-[0-9]{3}$", min_length=7, max_length=7)],
        request: Request,
        identity: Annotated[AuthenticatedIdentity, Depends(require_invoice_read)],
    ) -> PublicInvoice:
        repository = getattr(request.app.state, "billing_repository", None)
        if not isinstance(repository, BillingRepository):
            raise RuntimeError("Billing repository is not initialized")

        invoice = repository.get_invoice(invoice_id, identity.customer_id)
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        return _public_invoice(invoice)

    return application


def _public_invoice(invoice: Invoice) -> PublicInvoice:
    """Select the explicitly approved response fields."""
    return PublicInvoice(
        invoice_id=invoice.invoice_id,
        amount=invoice.amount,
        currency=invoice.currency,
        status=invoice.status,
        issued_at=invoice.issued_at,
        due_date=invoice.due_date,
    )


app = create_app()
