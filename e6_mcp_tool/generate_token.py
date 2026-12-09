"""Trusted local-development utility for short-lived billing demonstration JWTs."""

import argparse
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt

from e6_mcp_tool.auth import AuthConfig, AuthConfigurationError

_DEMO_CUSTOMERS = ("CUST-001", "CUST-002")
_DEFAULT_LIFETIME_SECONDS = 900


def generate_token(
    config: AuthConfig,
    customer_id: str,
    *,
    include_invoice_read: bool = True,
    lifetime_seconds: int = _DEFAULT_LIFETIME_SECONDS,
) -> str:
    """Create an in-memory short-lived development token."""
    if customer_id not in _DEMO_CUSTOMERS:
        raise ValueError("Only configured demonstration customers are supported")
    if not 1 <= lifetime_seconds <= 3600:
        raise ValueError("Token lifetime must be between 1 and 3600 seconds")

    now = datetime.now(timezone.utc)
    scope = "invoice:read" if include_invoice_read else "profile:read"
    claims = {
        "iss": config.issuer,
        "aud": config.audience,
        "sub": f"demo-user-{customer_id}",
        "customer_id": customer_id,
        "scope": scope,
        "iat": now,
        "exp": now + timedelta(seconds=lifetime_seconds),
        "jti": str(uuid4()),
    }
    return jwt.encode(claims, config.secret, algorithm="HS256")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Trusted local utility; prints a short-lived demo JWT to stdout."
    )
    parser.add_argument("--customer-id", choices=_DEMO_CUSTOMERS, default="CUST-001")
    parser.add_argument(
        "--without-invoice-read",
        action="store_true",
        help="Create a valid token without invoice:read permission.",
    )
    arguments = parser.parse_args(argv)

    try:
        config = AuthConfig.from_environment()
        token = generate_token(
            config,
            arguments.customer_id,
            include_invoice_read=not arguments.without_invoice_read,
        )
    except (AuthConfigurationError, ValueError) as error:
        print(f"Token generation failed: {error}", file=sys.stderr)
        return 2

    print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
