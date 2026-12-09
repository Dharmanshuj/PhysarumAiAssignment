"""HS256 bearer-token validation for the local billing demonstration."""

import os
import re
from dataclasses import dataclass
from math import isfinite
from typing import Annotated, Mapping

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import PyJWTError

from e6_mcp_tool.models import AuthenticatedIdentity

_CUSTOMER_ID_PATTERN = re.compile(r"^CUST-[0-9]{3}$")
_SCOPE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._/-]*$")
_REQUIRED_CLAIMS = ("exp", "iss", "aud", "sub", "customer_id", "scope")
_BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


class AuthConfigurationError(ValueError):
    """Raised when the billing API lacks valid JWT configuration."""


class InvalidCredentialsError(ValueError):
    """Raised when a token or one of its required claims is invalid."""


@dataclass(frozen=True, slots=True)
class AuthConfig:
    """Signing configuration injected by the environment or application factory."""

    secret: str
    issuer: str
    audience: str

    def __post_init__(self) -> None:
        if not isinstance(self.secret, str) or len(self.secret.encode("utf-8")) < 32:
            raise AuthConfigurationError("BILLING_JWT_SECRET must be at least 32 bytes")
        if not isinstance(self.issuer, str) or not self.issuer.strip():
            raise AuthConfigurationError("BILLING_JWT_ISSUER must be configured")
        if not isinstance(self.audience, str) or not self.audience.strip():
            raise AuthConfigurationError("BILLING_JWT_AUDIENCE must be configured")

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str] | None = None,
    ) -> "AuthConfig":
        """Load required settings without supplying a fallback signing secret."""
        values = os.environ if environ is None else environ
        variable_names = (
            "BILLING_JWT_SECRET",
            "BILLING_JWT_ISSUER",
            "BILLING_JWT_AUDIENCE",
        )
        missing = [name for name in variable_names if not values.get(name, "").strip()]
        if missing:
            raise AuthConfigurationError(
                f"Missing required billing JWT configuration: {', '.join(missing)}"
            )
        return cls(
            secret=values["BILLING_JWT_SECRET"],
            issuer=values["BILLING_JWT_ISSUER"],
            audience=values["BILLING_JWT_AUDIENCE"],
        )


def decode_identity(token: str, config: AuthConfig) -> AuthenticatedIdentity:
    """Verify a bearer JWT and return only its validated identity and scopes."""
    try:
        claims = jwt.decode(
            token,
            key=config.secret,
            algorithms=["HS256"],
            issuer=config.issuer,
            audience=config.audience,
            options={"require": list(_REQUIRED_CLAIMS)},
        )
    except (PyJWTError, TypeError, ValueError, OverflowError) as error:
        raise InvalidCredentialsError("Invalid bearer token") from error

    expiration = claims.get("exp")
    valid_expiration = isinstance(expiration, (int, float)) and not isinstance(expiration, bool)
    if valid_expiration:
        try:
            valid_expiration = isfinite(expiration)
        except OverflowError:
            valid_expiration = False
    if not valid_expiration:
        raise InvalidCredentialsError("Invalid bearer token")

    subject = claims.get("sub")
    customer_id = claims.get("customer_id")
    scope_claim = claims.get("scope")
    if (
        not isinstance(subject, str)
        or not subject.strip()
        or subject != subject.strip()
        or len(subject) > 128
        or not isinstance(customer_id, str)
        or not _CUSTOMER_ID_PATTERN.fullmatch(customer_id)
        or not isinstance(scope_claim, str)
    ):
        raise InvalidCredentialsError("Invalid bearer token")

    scopes = scope_claim.split()
    if not scopes or any(not _SCOPE_PATTERN.fullmatch(scope) for scope in scopes):
        raise InvalidCredentialsError("Invalid bearer token")

    try:
        return AuthenticatedIdentity(
            subject=subject,
            customer_id=customer_id,
            scopes=frozenset(scopes),
        )
    except ValueError as error:
        raise InvalidCredentialsError("Invalid bearer token") from error


bearer_scheme = HTTPBearer(auto_error=False, scheme_name="BillingBearer")


def get_authenticated_identity(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> AuthenticatedIdentity:
    """Authenticate a bearer header; never disclose token validation details."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Bearer authentication is required",
            headers=_BEARER_CHALLENGE,
        )

    config = getattr(request.app.state, "auth_config", None)
    if not isinstance(config, AuthConfig):
        raise HTTPException(
            status_code=503,
            detail="Billing authentication is not configured",
        )

    try:
        return decode_identity(credentials.credentials, config)
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=401,
            detail="Invalid authentication credentials",
            headers=_BEARER_CHALLENGE,
        ) from None


def require_invoice_read(
    identity: Annotated[AuthenticatedIdentity, Depends(get_authenticated_identity)],
) -> AuthenticatedIdentity:
    """Require the invoice:read permission after authenticating the caller."""
    if "invoice:read" not in identity.scopes:
        raise HTTPException(
            status_code=403,
            detail="Insufficient permission",
            headers={"WWW-Authenticate": 'Bearer error="insufficient_scope", scope="invoice:read"'},
        )
    return identity
