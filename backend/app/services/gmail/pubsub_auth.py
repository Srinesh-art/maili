import time
from typing import Any, Optional

import httpx
import jwt

from app.core.config import get_settings

GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
VALID_ISSUERS = ("accounts.google.com", "https://accounts.google.com")

_jwks_cache: dict[str, Any] = {"keys": None, "expires_at": 0.0}


async def _get_google_jwks() -> dict[str, Any]:
    now = time.time()
    if _jwks_cache["keys"] and now < _jwks_cache["expires_at"]:
        return _jwks_cache["keys"]
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(GOOGLE_CERTS_URL)
        resp.raise_for_status()
        jwks = resp.json()
    _jwks_cache["keys"] = jwks
    _jwks_cache["expires_at"] = now + 3600
    return jwks


async def verify_pubsub_oidc_token(
    authorization_header: Optional[str],
    jwks_override: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Verifies a Google Cloud Pub/Sub Push OIDC JWT.
    Enforces RS256 signature, issuer, audience, and configured push service account email.
    Never logs token values.
    """
    settings = get_settings()
    if not settings.gmail_pubsub_audience or not settings.gmail_pubsub_service_account_email:
        raise PermissionError("Pub/Sub OIDC audience or service account email is not configured")

    if not authorization_header or not authorization_header.lower().startswith("bearer "):
        raise ValueError("Missing Bearer OIDC token")

    token = authorization_header.split(" ", 1)[1].strip()
    if not token:
        raise ValueError("Empty Bearer OIDC token")

    unverified_header = jwt.get_unverified_header(token)
    kid = unverified_header.get("kid")
    jwks = jwks_override or await _get_google_jwks()

    matching_key = None
    for jwk in jwks.get("keys", []):
        if jwk.get("kid") == kid:
            matching_key = jwt.algorithms.RSAAlgorithm.from_jwk(jwk)
            break

    if matching_key is None:
        raise ValueError("Signing key not found in Google JWKS")

    claims = jwt.decode(
        token,
        key=matching_key,
        algorithms=["RS256"],
        audience=settings.gmail_pubsub_audience,
        issuer=list(VALID_ISSUERS),
    )

    if claims.get("email") != settings.gmail_pubsub_service_account_email:
        raise PermissionError("OIDC token service account email mismatch")
    if claims.get("email_verified") is not True:
        raise PermissionError("OIDC token email is not verified")

    return claims
