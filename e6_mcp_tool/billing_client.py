"""Bounded asynchronous HTTP client for the trusted billing API."""

import asyncio
import json
import re
from math import isfinite
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from e6_mcp_tool.models import PublicInvoice

DEFAULT_BILLING_API_BASE_URL = "http://127.0.0.1:8001"
MAX_RESPONSE_BYTES = 64 * 1024
_INVOICE_ID_PATTERN = re.compile(r"INV-[0-9]{3}")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_TIMEOUT = httpx.Timeout(connect=2.0, read=5.0, write=2.0, pool=2.0)


class BillingClientError(Exception):
    """Sanitized, stable failure returned by the trusted billing API client."""

    def __init__(self, code: str, public_message: str) -> None:
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message


class BillingClient:
    """Read invoices from one validated, trusted billing API destination."""

    def __init__(
        self,
        base_url: str = DEFAULT_BILLING_API_BASE_URL,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        request_deadline_seconds: float = 10.0,
    ) -> None:
        if (
            isinstance(request_deadline_seconds, bool)
            or not isinstance(request_deadline_seconds, (int, float))
            or not isfinite(request_deadline_seconds)
            or request_deadline_seconds <= 0
        ):
            raise ValueError("Request deadline must be a positive finite duration")

        self.base_url = _validate_base_url(base_url)
        self._transport = transport
        self._request_deadline_seconds = float(request_deadline_seconds)

    async def get_invoice(self, invoice_id: str, access_token: str) -> PublicInvoice:
        """Perform one bounded GET and validate only the public invoice response."""
        validate_invoice_id(invoice_id)
        if (
            not isinstance(access_token, str)
            or not access_token
            or access_token != access_token.strip()
            or any(ord(char) < 33 or ord(char) > 126 for char in access_token)
        ):
            raise BillingClientError(
                "AUTHENTICATION_FAILED",
                "Billing authentication is unavailable",
            )

        request_url = f"{self.base_url}/invoices/{invoice_id}"
        try:
            async with asyncio.timeout(self._request_deadline_seconds):
                async with httpx.AsyncClient(
                    timeout=_TIMEOUT,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client:
                    async with client.stream(
                        "GET",
                        request_url,
                        headers={"Authorization": f"Bearer {access_token}"},
                    ) as response:
                        self._raise_for_status(response)
                        self._check_content_length(response)
                        payload = await self._read_bounded_response(response)
        except TimeoutError:
            raise BillingClientError(
                "BILLING_TIMEOUT",
                "Billing service request timed out",
            ) from None
        except httpx.TimeoutException:
            raise BillingClientError(
                "BILLING_TIMEOUT",
                "Billing service request timed out",
            ) from None
        except httpx.RequestError:
            raise BillingClientError(
                "BILLING_CONNECTION_ERROR",
                "Billing service could not be reached",
            ) from None

        try:
            parsed = json.loads(payload)
            invoice = PublicInvoice.model_validate(parsed)
        except (
            json.JSONDecodeError,
            UnicodeDecodeError,
            ValidationError,
            ValueError,
            RecursionError,
        ):
            raise BillingClientError(
                "INVALID_BILLING_RESPONSE",
                "Billing service returned an invalid invoice response",
            ) from None
        if invoice.invoice_id != invoice_id:
            raise BillingClientError(
                "INVALID_BILLING_RESPONSE",
                "Billing service returned an unexpected invoice",
            )
        return invoice

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status_messages = {
            401: ("AUTHENTICATION_FAILED", "Billing authentication was rejected"),
            403: ("PERMISSION_DENIED", "Billing service denied invoice access"),
            404: ("INVOICE_NOT_FOUND", "Invoice not found or inaccessible"),
            429: ("RATE_LIMITED", "Billing service is rate limiting requests"),
        }
        if response.status_code in status_messages:
            code, message = status_messages[response.status_code]
            raise BillingClientError(code, message)
        if 300 <= response.status_code < 400:
            raise BillingClientError(
                "UNEXPECTED_REDIRECT",
                "Billing service returned an unexpected redirect",
            )
        if response.status_code >= 500:
            raise BillingClientError(
                "BILLING_SERVICE_ERROR",
                "Billing service is temporarily unavailable",
            )
        if response.status_code != 200:
            raise BillingClientError(
                "BILLING_SERVICE_ERROR",
                "Billing service returned an unexpected response",
            )

    @staticmethod
    def _check_content_length(response: httpx.Response) -> None:
        value = response.headers.get("content-length")
        if value is None:
            return
        try:
            content_length = int(value)
        except ValueError:
            return
        if content_length < 0:
            raise BillingClientError(
                "INVALID_BILLING_RESPONSE",
                "Billing service returned an invalid response length",
            )
        if content_length > MAX_RESPONSE_BYTES:
            raise BillingClientError(
                "RESPONSE_TOO_LARGE",
                "Billing service response exceeded the size limit",
            )

    @staticmethod
    async def _read_bounded_response(response: httpx.Response) -> bytes:
        content = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=8192):
            if len(content) + len(chunk) > MAX_RESPONSE_BYTES:
                raise BillingClientError(
                    "RESPONSE_TOO_LARGE",
                    "Billing service response exceeded the size limit",
                )
            content.extend(chunk)
        return bytes(content)


def _validate_base_url(base_url: str) -> str:
    """Allow explicit HTTPS destinations and loopback-only local HTTP."""
    if not isinstance(base_url, str) or not base_url:
        raise BillingClientError(
            "INVALID_BILLING_CONFIGURATION",
            "Billing API destination is not configured",
        )
    try:
        parsed = urlsplit(base_url)
        hostname = parsed.hostname.lower() if parsed.hostname else None
        _ = parsed.port
    except ValueError:
        hostname = None
        parsed = None

    if (
        parsed is None
        or parsed.scheme not in {"https", "http"}
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise BillingClientError(
            "INVALID_BILLING_CONFIGURATION",
            "Billing API destination is not trusted",
        )
    if parsed.scheme == "http" and hostname not in _LOCAL_HOSTS:
        raise BillingClientError(
            "INVALID_BILLING_CONFIGURATION",
            "Non-loopback billing destinations require HTTPS",
        )
    return base_url.rstrip("/")


def validate_invoice_id(invoice_id: str) -> None:
    """Reject model-controlled path values outside the fixed invoice ID format."""
    if not isinstance(invoice_id, str) or not _INVOICE_ID_PATTERN.fullmatch(invoice_id):
        raise BillingClientError(
            "INVALID_INVOICE_ID",
            "Invoice ID must match INV- followed by three digits",
        )
