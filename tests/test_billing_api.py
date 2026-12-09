"""Integration tests for the authenticated read-only billing API."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import jwt
import pytest
from fastapi.testclient import TestClient

from e6_mcp_tool.auth import AuthConfig, AuthConfigurationError
from e6_mcp_tool.billing_api import create_app
from e6_mcp_tool.generate_token import generate_token
from e6_mcp_tool.models import InvoiceStatus

_PUBLIC_INVOICE_FIELDS = {
    "invoice_id",
    "amount",
    "currency",
    "status",
    "issued_at",
    "due_date",
}


@pytest.fixture
def auth_config() -> AuthConfig:
    return AuthConfig(
        secret="test-signing-secret-with-at-least-32-bytes",
        issuer="physarum-test-issuer",
        audience="physarum-test-billing",
    )


@pytest.fixture
def client(auth_config: AuthConfig):
    with TestClient(create_app(auth_config=auth_config)) as test_client:
        yield test_client


def _authorization_headers(
    auth_config: AuthConfig,
    customer_id: str = "CUST-001",
    *,
    include_invoice_read: bool = True,
) -> dict[str, str]:
    token = generate_token(
        auth_config,
        customer_id,
        include_invoice_read=include_invoice_read,
    )
    return {"Authorization": f"Bearer {token}"}


def test_health_endpoint_returns_minimal_success(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_customer_one_can_retrieve_both_owned_invoices(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    headers = _authorization_headers(auth_config, "CUST-001")

    paid = client.get("/invoices/INV-001", headers=headers)
    pending = client.get("/invoices/INV-002", headers=headers)

    assert paid.status_code == 200
    assert paid.json()["invoice_id"] == "INV-001"
    assert Decimal(str(paid.json()["amount"])) == Decimal("5000.00")
    assert paid.json()["currency"] == "INR"
    assert paid.json()["status"] == InvoiceStatus.PAID.value
    assert pending.status_code == 200
    assert pending.json()["invoice_id"] == "INV-002"
    assert Decimal(str(pending.json()["amount"])) == Decimal("8000.00")
    assert pending.json()["status"] == InvoiceStatus.PENDING.value


def test_customer_two_can_retrieve_owned_invoice(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    response = client.get(
        "/invoices/INV-003",
        headers=_authorization_headers(auth_config, "CUST-002"),
    )

    assert response.status_code == 200
    assert response.json()["invoice_id"] == "INV-003"
    assert Decimal(str(response.json()["amount"])) == Decimal("12000.00")


def test_unauthorized_and_nonexistent_invoices_have_identical_responses(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    headers = _authorization_headers(auth_config, "CUST-001")

    other_customer = client.get("/invoices/INV-003", headers=headers)
    nonexistent = client.get("/invoices/INV-999", headers=headers)

    assert other_customer.status_code == 404
    assert other_customer.status_code == nonexistent.status_code
    assert other_customer.json() == nonexistent.json() == {"detail": "Invoice not found"}


def test_customer_two_cannot_retrieve_customer_ones_invoice(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    response = client.get(
        "/invoices/INV-001",
        headers=_authorization_headers(auth_config, "CUST-002"),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Invoice not found"}


def test_missing_authentication_returns_401_bearer_challenge(client: TestClient) -> None:
    response = client.get("/invoices/INV-001")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"detail": "Bearer authentication is required"}


@pytest.mark.parametrize(
    "authorization",
    [
        "Bearer malformed-token-sentinel",
        "Basic malformed-token-sentinel",
    ],
)
def test_malformed_authentication_is_generic_and_never_echoes_credentials(
    client: TestClient,
    authorization: str,
) -> None:
    response = client.get(
        "/invoices/INV-001",
        headers={"Authorization": authorization},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "malformed-token-sentinel" not in response.text


def test_invalid_signature_is_generic_and_never_echoes_token_or_secret(
    client: TestClient,
    auth_config: AuthConfig,
    caplog: pytest.LogCaptureFixture,
) -> None:
    token = jwt.encode(
        {
            "iss": auth_config.issuer,
            "aud": auth_config.audience,
            "sub": "demo-user-CUST-001",
            "customer_id": "CUST-001",
            "scope": "invoice:read",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        "different-secret-sentinel-that-is-long-enough",
        algorithm="HS256",
    )

    response = client.get(
        "/invoices/INV-001",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert token not in response.text
    assert "different-secret-sentinel" not in response.text
    assert token not in caplog.text
    assert "different-secret-sentinel" not in caplog.text


def test_expired_authentication_returns_401(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "iss": auth_config.issuer,
            "aud": auth_config.audience,
            "sub": "demo-user-CUST-001",
            "customer_id": "CUST-001",
            "scope": "invoice:read",
            "exp": now - timedelta(seconds=5),
        },
        auth_config.secret,
        algorithm="HS256",
    )

    response = client.get("/invoices/INV-001", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert token not in response.text


def test_valid_token_without_invoice_read_returns_403(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    response = client.get(
        "/invoices/INV-001",
        headers=_authorization_headers(
            auth_config,
            "CUST-001",
            include_invoice_read=False,
        ),
    )

    assert response.status_code == 403
    assert response.headers["www-authenticate"] == (
        'Bearer error="insufficient_scope", scope="invoice:read"'
    )
    assert response.json() == {"detail": "Insufficient permission"}


@pytest.mark.parametrize(
    "invoice_id",
    ["INV-1", "INV-0001", "inv-001", "INV-ABC", "INV-001x", "INVALID"],
)
def test_invalid_invoice_id_format_returns_422(
    client: TestClient,
    auth_config: AuthConfig,
    invoice_id: str,
) -> None:
    response = client.get(
        f"/invoices/{invoice_id}",
        headers=_authorization_headers(auth_config),
    )

    assert response.status_code == 422


def test_customer_query_parameter_cannot_spoof_verified_identity(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    customer_one_headers = _authorization_headers(auth_config, "CUST-001")

    spoofed_other_customer = client.get(
        "/invoices/INV-003?customer_id=CUST-002",
        headers=customer_one_headers,
    )
    owned_invoice_with_spoofed_query = client.get(
        "/invoices/INV-001?customer_id=CUST-002",
        headers=customer_one_headers,
    )

    assert spoofed_other_customer.status_code == 404
    assert owned_invoice_with_spoofed_query.status_code == 200


def test_public_response_contains_only_approved_invoice_fields(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    response = client.get(
        "/invoices/INV-001",
        headers=_authorization_headers(auth_config),
    )

    assert response.status_code == 200
    assert set(response.json()) == _PUBLIC_INVOICE_FIELDS
    assert "customer_id" not in response.json()


def test_invoice_write_endpoints_are_unavailable(
    client: TestClient,
    auth_config: AuthConfig,
) -> None:
    headers = _authorization_headers(auth_config)
    write_responses = (
        client.post("/invoices/INV-001", headers=headers, json={"amount": 1}),
        client.put("/invoices/INV-001", headers=headers, json={"amount": 1}),
        client.delete("/invoices/INV-001", headers=headers),
    )

    assert [response.status_code for response in write_responses] == [405, 405, 405]
    assert client.get("/invoices/INV-001", headers=headers).status_code == 200


def test_missing_auth_configuration_fails_application_startup(monkeypatch) -> None:
    for name in (
        "BILLING_JWT_SECRET",
        "BILLING_JWT_ISSUER",
        "BILLING_JWT_AUDIENCE",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(AuthConfigurationError, match="Missing required"):
        with TestClient(create_app()):
            pass
