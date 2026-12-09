"""Tests for real JWT verification and authentication dependencies."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from e6_mcp_tool.auth import (
    AuthConfig,
    AuthConfigurationError,
    InvalidCredentialsError,
    decode_identity,
    get_authenticated_identity,
)
from e6_mcp_tool.generate_token import generate_token
from e6_mcp_tool.models import AuthenticatedIdentity


@pytest.fixture
def auth_config() -> AuthConfig:
    return AuthConfig(
        secret="test-signing-secret-with-at-least-32-bytes",
        issuer="physarum-test-issuer",
        audience="physarum-test-billing",
    )


def _claims(auth_config: AuthConfig) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "iss": auth_config.issuer,
        "aud": auth_config.audience,
        "sub": "demo-user-CUST-001",
        "customer_id": "CUST-001",
        "scope": "invoice:read",
        "exp": now + timedelta(minutes=5),
    }


def _encode(
    auth_config: AuthConfig,
    claims: dict | None = None,
    *,
    key: str | None = None,
    algorithm: str = "HS256",
) -> str:
    return jwt.encode(
        _claims(auth_config) if claims is None else claims,
        auth_config.secret if key is None else key,
        algorithm=algorithm,
    )


def _encode_raw_claims(auth_config: AuthConfig, claims: dict) -> str:
    header = _base64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = dict(claims)
    if isinstance(payload.get("exp"), datetime):
        payload["exp"] = int(payload["exp"].timestamp())
    encoded_payload = _base64url(json.dumps(payload).encode())
    signing_input = f"{header}.{encoded_payload}"
    signature = hmac.new(
        auth_config.secret.encode(),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{signing_input}.{_base64url(signature)}"


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def test_valid_signed_jwt_produces_verified_identity(auth_config: AuthConfig) -> None:
    identity = decode_identity(generate_token(auth_config, "CUST-001"), auth_config)

    assert identity == AuthenticatedIdentity(
        subject="demo-user-CUST-001",
        customer_id="CUST-001",
        scopes=frozenset({"invoice:read"}),
    )


def test_missing_authentication_returns_bearer_challenge(auth_config: AuthConfig) -> None:
    app = FastAPI()
    app.state.auth_config = auth_config

    @app.get("/identity")
    def identity(
        authenticated_identity: Annotated[
            AuthenticatedIdentity,
            Depends(get_authenticated_identity),
        ],
    ) -> AuthenticatedIdentity:
        return authenticated_identity

    with TestClient(app) as client:
        response = client.get("/identity")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_expired_jwt_is_rejected(auth_config: AuthConfig) -> None:
    claims = _claims(auth_config)
    claims["exp"] = datetime.now(timezone.utc) - timedelta(seconds=5)

    with pytest.raises(InvalidCredentialsError):
        decode_identity(_encode(auth_config, claims), auth_config)


def test_invalid_signature_is_rejected(auth_config: AuthConfig) -> None:
    token = _encode(auth_config, key="a-different-signing-key-that-is-long-enough")

    with pytest.raises(InvalidCredentialsError):
        decode_identity(token, auth_config)


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("iss", "another-issuer"),
        ("aud", "another-audience"),
    ],
)
def test_incorrect_issuer_or_audience_is_rejected(
    auth_config: AuthConfig,
    claim: str,
    value: str,
) -> None:
    claims = _claims(auth_config)
    claims[claim] = value

    with pytest.raises(InvalidCredentialsError):
        decode_identity(_encode(auth_config, claims), auth_config)


@pytest.mark.parametrize("claim", ["exp", "iss", "aud", "sub", "customer_id", "scope"])
def test_missing_required_claim_is_rejected(auth_config: AuthConfig, claim: str) -> None:
    claims = _claims(auth_config)
    del claims[claim]

    with pytest.raises(InvalidCredentialsError):
        decode_identity(_encode(auth_config, claims), auth_config)


def test_unsupported_signing_algorithm_is_rejected(auth_config: AuthConfig) -> None:
    token = _encode(auth_config, key="x" * 48, algorithm="HS384")

    with pytest.raises(InvalidCredentialsError):
        decode_identity(token, auth_config)


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("exp", "not-a-number"),
        ("exp", True),
        ("iss", 123),
        ("aud", 123),
        ("sub", 123),
        ("customer_id", ["CUST-001"]),
        ("scope", 123),
    ],
)
def test_incorrect_required_claim_types_are_rejected(
    auth_config: AuthConfig,
    claim: str,
    value: object,
) -> None:
    claims = _claims(auth_config)
    claims[claim] = value

    with pytest.raises(InvalidCredentialsError):
        token = (
            _encode_raw_claims(auth_config, claims)
            if claim == "iss"
            else _encode(auth_config, claims)
        )
        decode_identity(token, auth_config)


def test_unsigned_token_is_rejected(auth_config: AuthConfig) -> None:
    token = jwt.encode(_claims(auth_config), key="", algorithm="none")

    with pytest.raises(InvalidCredentialsError):
        decode_identity(token, auth_config)


@pytest.mark.parametrize("customer_id", ["CUST-1", "CUST-0001", "", 123, None])
def test_malformed_customer_identity_is_rejected(
    auth_config: AuthConfig,
    customer_id: object,
) -> None:
    claims = _claims(auth_config)
    claims["customer_id"] = customer_id

    with pytest.raises(InvalidCredentialsError):
        decode_identity(_encode(auth_config, claims), auth_config)


@pytest.mark.parametrize("scope", ["", " ", [], None, "invoice:read;admin"])
def test_missing_or_malformed_scope_is_rejected(
    auth_config: AuthConfig,
    scope: object,
) -> None:
    claims = _claims(auth_config)
    claims["scope"] = scope

    with pytest.raises(InvalidCredentialsError):
        decode_identity(_encode(auth_config, claims), auth_config)


def test_missing_environment_configuration_fails_safely() -> None:
    with pytest.raises(AuthConfigurationError, match="BILLING_JWT_SECRET"):
        AuthConfig.from_environment(environ={})


def test_environment_configuration_can_be_injected() -> None:
    config = AuthConfig.from_environment(
        environ={
            "BILLING_JWT_SECRET": "test-signing-secret-with-at-least-32-bytes",
            "BILLING_JWT_ISSUER": "test-issuer",
            "BILLING_JWT_AUDIENCE": "test-audience",
        }
    )

    assert config.issuer == "test-issuer"
    assert config.audience == "test-audience"


@pytest.mark.parametrize("secret", ["short-secret", "s" * 31, "é" * 15])
def test_signing_secret_must_contain_at_least_32_bytes(secret: str) -> None:
    with pytest.raises(AuthConfigurationError, match="at least 32 bytes"):
        AuthConfig(secret=secret, issuer="issuer", audience="audience")


def test_multibyte_signing_secret_is_counted_by_bytes() -> None:
    config = AuthConfig(secret="é" * 16, issuer="issuer", audience="audience")

    assert len(config.secret.encode("utf-8")) == 32
