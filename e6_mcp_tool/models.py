"""Typed invoice and authenticated identity models for the billing demo."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class InvoiceStatus(StrEnum):
    """Supported billing invoice states."""

    PAID = "PAID"
    PENDING = "PENDING"
    OVERDUE = "OVERDUE"


class Invoice(BaseModel):
    """Internal invoice record, including the customer authorization key."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    invoice_id: str = Field(pattern=r"^INV-[0-9]{3}$")
    customer_id: str = Field(pattern=r"^CUST-[0-9]{3}$")
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    status: InvoiceStatus
    issued_at: datetime
    due_date: date

    @field_validator("issued_at")
    @classmethod
    def require_timezone_aware_issued_at(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("issued_at must be timezone-aware")
        return value


class PublicInvoice(BaseModel):
    """Invoice fields approved for external API responses."""

    model_config = ConfigDict(extra="forbid")

    invoice_id: str
    amount: Decimal
    currency: str
    status: InvoiceStatus
    issued_at: datetime
    due_date: date


class AuthenticatedIdentity(BaseModel):
    """Identity and permissions derived from a verified JWT."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: str = Field(min_length=1, max_length=128)
    customer_id: str = Field(pattern=r"^CUST-[0-9]{3}$")
    scopes: frozenset[str]
