"""HTTPX mock-transport tests for the bounded billing client."""

import asyncio
import gzip
import json
from collections.abc import AsyncIterator

import httpx
import pytest

from e6_mcp_tool.billing_client import (
    DEFAULT_BILLING_API_BASE_URL,
    MAX_RESPONSE_BYTES,
    BillingClient,
    BillingClientError,
)

_TOKEN = "trusted-test-bearer-token"
_INVOICE = {
    "invoice_id": "INV-001",
    "amount": 5000,
    "currency": "INR",
    "status": "PAID",
    "issued_at": "2026-11-01T00:00:00Z",
    "due_date": "2026-11-30",
}


class TrackingStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_successful_retrieval_uses_fixed_get_url_and_bearer_header() -> None:
    observed: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200, json=_INVOICE)

    client = BillingClient("https://billing.example", transport=httpx.MockTransport(handler))

    invoice = await client.get_invoice("INV-001", _TOKEN)

    assert invoice.invoice_id == "INV-001"
    assert str(observed[0].url) == "https://billing.example/invoices/INV-001"
    assert observed[0].method == "GET"
    assert observed[0].headers["authorization"] == f"Bearer {_TOKEN}"


@pytest.mark.asyncio
async def test_default_destination_is_the_local_billing_api() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_INVOICE)

    client = BillingClient(transport=httpx.MockTransport(handler))

    await client.get_invoice("INV-001", _TOKEN)

    assert str(requests[0].url) == f"{DEFAULT_BILLING_API_BASE_URL}/invoices/INV-001"


@pytest.mark.parametrize(
    "invoice_id",
    [
        "../INV-001",
        "https://attacker.example",
        "INV-001%2fsecret",
        "INV-001?customer_id=CUST-002",
        "INV-001#fragment",
        "INV-001\u202e",
        "INV-001\r\nAuthorization: Bearer forged",
        "INV-" + "1" * 100_000,
    ],
)
@pytest.mark.asyncio
async def test_invalid_invoice_id_is_rejected_before_http_request(invoice_id: str) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_INVOICE)

    client = BillingClient(transport=httpx.MockTransport(handler))

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice(invoice_id, _TOKEN)

    assert error.value.code == "INVALID_INVOICE_ID"
    assert requests == []


@pytest.mark.asyncio
async def test_ambient_proxy_configuration_cannot_receive_billing_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_requests: list[tuple[str, bytes]] = []
    proxy_requests: list[tuple[str, bytes]] = []

    async def serve_response(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        captured: list[tuple[str, bytes]],
    ) -> None:
        request_line = (await reader.readline()).decode("ascii").rstrip()
        headers = bytearray()
        while line := await reader.readline():
            if line == b"\r\n":
                break
            headers.extend(line)
        captured.append((request_line, bytes(headers)))
        body = json.dumps(_INVOICE).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/json\r\n"
            + f"Content-Length: {len(body)}\r\n".encode()
            + b"Connection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def serve_api(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        await serve_response(reader, writer, api_requests)

    async def serve_proxy(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        await serve_response(reader, writer, proxy_requests)

    api = await asyncio.start_server(serve_api, "127.0.0.1", 0)
    proxy = await asyncio.start_server(serve_proxy, "127.0.0.1", 0)
    api_port = api.sockets[0].getsockname()[1]
    proxy_port = proxy.sockets[0].getsockname()[1]
    proxy_url = f"http://127.0.0.1:{proxy_port}"
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, proxy_url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "")

    try:
        invoice = await BillingClient(f"http://127.0.0.1:{api_port}").get_invoice(
            "INV-001",
            _TOKEN,
        )
    finally:
        api.close()
        proxy.close()
        await api.wait_closed()
        await proxy.wait_closed()

    assert invoice.invoice_id == "INV-001"
    assert not any(b"authorization: bearer" in headers.lower() for _, headers in proxy_requests)
    assert len(api_requests) == 1
    assert proxy_requests == []


@pytest.mark.parametrize(
    ("status_code", "error_code"),
    [
        (401, "AUTHENTICATION_FAILED"),
        (403, "PERMISSION_DENIED"),
        (404, "INVOICE_NOT_FOUND"),
        (429, "RATE_LIMITED"),
        (500, "BILLING_SERVICE_ERROR"),
        (302, "UNEXPECTED_REDIRECT"),
    ],
)
@pytest.mark.asyncio
async def test_http_errors_are_mapped_without_retries_or_upstream_body(
    status_code: int,
    error_code: str,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status_code,
            json={"internal": "private-upstream-detail"},
            headers={"Location": "https://redirect.example/secret"},
        )

    client = BillingClient("https://billing.example", transport=httpx.MockTransport(handler))

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == error_code
    assert len(requests) == 1
    assert "private-upstream-detail" not in str(error.value)
    assert _TOKEN not in str(error.value)
    assert "redirect.example" not in str(error.value)


@pytest.mark.asyncio
async def test_connection_failure_is_sanitized() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sensitive-host-and-token", request=request)

    client = BillingClient("https://billing.example", transport=httpx.MockTransport(handler))

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "BILLING_CONNECTION_ERROR"
    assert "sensitive-host-and-token" not in str(error.value)
    assert _TOKEN not in str(error.value)


@pytest.mark.asyncio
async def test_http_timeout_is_sanitized() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("sensitive-timeout-detail", request=request)

    client = BillingClient("https://billing.example", transport=httpx.MockTransport(handler))

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "BILLING_TIMEOUT"
    assert "sensitive-timeout-detail" not in str(error.value)


@pytest.mark.asyncio
async def test_overall_request_deadline_is_enforced() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        return httpx.Response(200, json=_INVOICE)

    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(handler),
        request_deadline_seconds=0.01,
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "BILLING_TIMEOUT"


class SlowInfiniteStream(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0.005)
            yield b"x"

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_deadline_stops_a_stream_that_keeps_sending_small_chunks() -> None:
    stream = SlowInfiniteStream()
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                stream=stream,
                headers={"content-type": "application/json"},
            )
        ),
        request_deadline_seconds=0.05,
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "BILLING_TIMEOUT"
    assert stream.closed


@pytest.mark.asyncio
async def test_malformed_json_is_rejected() -> None:
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                content=b"not-json",
                headers={"content-type": "application/json"},
            )
        ),
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "INVALID_BILLING_RESPONSE"


@pytest.mark.asyncio
async def test_unexpected_schema_is_rejected() -> None:
    private_response = {**_INVOICE, "customer_id": "CUST-001"}
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=private_response)),
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "INVALID_BILLING_RESPONSE"
    assert "customer_id" not in str(error.value)


@pytest.mark.asyncio
async def test_response_for_a_different_invoice_id_is_rejected() -> None:
    wrong_invoice = {**_INVOICE, "invoice_id": "INV-003"}
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=wrong_invoice)),
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "INVALID_BILLING_RESPONSE"


@pytest.mark.asyncio
async def test_oversized_content_length_is_rejected_without_reading_body() -> None:
    stream = TrackingStream([json.dumps(_INVOICE).encode()])
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                stream=stream,
                headers={
                    "content-type": "application/json",
                    "content-length": str(MAX_RESPONSE_BYTES + 1),
                },
            )
        ),
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "RESPONSE_TOO_LARGE"
    assert stream.closed


@pytest.mark.asyncio
async def test_oversized_stream_without_content_length_is_stopped_and_closed() -> None:
    stream = TrackingStream([b"x" * 8192 for _ in range(9)])
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                stream=stream,
                headers={"content-type": "application/json"},
            )
        ),
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "RESPONSE_TOO_LARGE"
    assert stream.closed


@pytest.mark.asyncio
async def test_decoded_compressed_response_is_limited_to_64_kibibytes() -> None:
    oversized_json = json.dumps({**_INVOICE, "padding": "x" * (MAX_RESPONSE_BYTES * 2)}).encode()
    compressed = gzip.compress(oversized_json)
    assert len(compressed) < MAX_RESPONSE_BYTES
    stream = TrackingStream([compressed])
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                stream=stream,
                headers={
                    "content-type": "application/json",
                    "content-encoding": "gzip",
                    "content-length": str(len(compressed)),
                },
            )
        ),
    )

    with pytest.raises(BillingClientError) as error:
        await client.get_invoice("INV-001", _TOKEN)

    assert error.value.code == "RESPONSE_TOO_LARGE"
    assert stream.closed


@pytest.mark.asyncio
async def test_successful_response_stream_is_closed() -> None:
    stream = TrackingStream([json.dumps(_INVOICE).encode()])
    client = BillingClient(
        "https://billing.example",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                stream=stream,
                headers={"content-type": "application/json"},
            )
        ),
    )

    invoice = await client.get_invoice("INV-001", _TOKEN)

    assert invoice.invoice_id == "INV-001"
    assert stream.closed


@pytest.mark.parametrize(
    "base_url",
    [
        "http://billing.example",
        "http://127.0.0.1:8001/path",
        "https://user:password@billing.example",
        "https://billing.example?customer_id=CUST-001",
        "https://billing.example/#fragment",
    ],
)
def test_untrusted_or_ambiguous_destinations_are_rejected(base_url: str) -> None:
    with pytest.raises(BillingClientError):
        BillingClient(base_url)
