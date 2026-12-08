from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import decrypt_secret, encrypt_secret
from app.models.system import AuditLog
from app.models.user import ConnectedAccount

logger = get_logger(__name__)


async def _refresh_gmail_oauth_token(refresh_token: str) -> dict:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
    if resp.status_code >= 500:
        raise RuntimeError(f"Transient Google OAuth server error ({resp.status_code})")

    if resp.status_code >= 400:
        err_code = ""
        try:
            err_code = str(resp.json().get("error", "")).lower()
        except Exception:
            err_code = ""
        raise OAuthRefreshError(status_code=resp.status_code, error_code=err_code)

    return resp.json()


class OAuthRefreshError(Exception):
    def __init__(self, status_code: int, error_code: str) -> None:
        self.status_code = status_code
        self.error_code = error_code
        super().__init__(f"OAuth refresh failed ({status_code}: {error_code or 'unknown'})")


async def get_valid_gmail_token(
    db: AsyncSession,
    connected_account_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> tuple[str, ConnectedAccount]:
    """
    Retrieves and refreshes an isolated Gmail OAuth access token for ConnectedAccount(provider='google_gmail').
    Classifies OAuth failures precisely without logging tokens or secrets.
    """
    stmt = select(ConnectedAccount).where(ConnectedAccount.provider == "google_gmail")
    if connected_account_id:
        stmt = stmt.where(ConnectedAccount.id == connected_account_id)
    if user_id:
        stmt = stmt.where(ConnectedAccount.user_id == user_id)
    if not connected_account_id:
        stmt = stmt.where(ConnectedAccount.status == "active")

    account = await db.scalar(stmt)
    if not account:
        raise RuntimeError("No Gmail account connected (provider='google_gmail')")
    if account.status == "expired":
        raise RuntimeError("Gmail OAuth connection is expired; reauthorization required")
    if account.status in ("revoked", "config_error"):
        raise RuntimeError(f"Gmail OAuth account is {account.status}; reauthorization required")

    access_token = decrypt_secret(account.encrypted_access_token)
    now = datetime.now(timezone.utc)
    expires_at = account.token_expires_at
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if not expires_at or expires_at <= now + timedelta(minutes=5):
        refresh_token = decrypt_secret(account.encrypted_refresh_token)
        if not refresh_token:
            account.status = "expired"
            account.encrypted_access_token = ""
            db.add(
                AuditLog(
                    actor_type="system",
                    event_type="gmail_oauth_refresh_expired",
                    entity_type="connected_account",
                    entity_id=account.id,
                    summary="Gmail refresh token missing; marked account expired",
                )
            )
            await db.commit()
            raise RuntimeError("Gmail refresh token missing; reauthorization required")

        try:
            token_data = await _refresh_gmail_oauth_token(refresh_token)
        except OAuthRefreshError as exc:
            if exc.error_code == "invalid_grant":
                account.status = "expired"
                account.encrypted_access_token = ""
                db.add(
                    AuditLog(
                        actor_type="system",
                        event_type="gmail_oauth_refresh_expired",
                        entity_type="connected_account",
                        entity_id=account.id,
                        summary="Gmail refresh token expired or revoked (invalid_grant); reauthorization required",
                    )
                )
                await db.commit()
                raise RuntimeError(
                    "Gmail refresh token expired or revoked (invalid_grant); reauthorization required"
                ) from exc

            if exc.error_code in ("invalid_client", "unauthorized_client"):
                account.status = "config_error"
                db.add(
                    AuditLog(
                        actor_type="system",
                        event_type="gmail_oauth_config_error",
                        entity_type="connected_account",
                        entity_id=account.id,
                        summary=f"Google OAuth client configuration error ({exc.error_code})",
                    )
                )
                await db.commit()
                raise RuntimeError(
                    f"Google OAuth client configuration error ({exc.error_code})"
                ) from exc

            if exc.status_code == 403 or exc.error_code == "insufficient_scope":
                db.add(
                    AuditLog(
                        actor_type="system",
                        event_type="gmail_oauth_insufficient_permissions",
                        entity_type="connected_account",
                        entity_id=account.id,
                        summary="Gmail OAuth insufficient permissions",
                    )
                )
                await db.commit()
                raise RuntimeError("Insufficient Gmail OAuth permissions") from exc

            # Other 4xx errors without invalid_grant do not blindly mark refresh token expired
            raise RuntimeError(f"Gmail token refresh failed ({exc.error_code or exc.status_code})") from exc
        except httpx.RequestError as exc:
            # Transient network failure: preserve active status for retry
            logger.warning("gmail_token_refresh_transient_error", account_id=account.id)
            raise RuntimeError("Transient network failure refreshing Gmail token") from exc

        access_token = token_data["access_token"]
        account.encrypted_access_token = encrypt_secret(access_token)
        if token_data.get("refresh_token"):
            account.encrypted_refresh_token = encrypt_secret(token_data["refresh_token"])
        expires_in = int(token_data.get("expires_in", 3600))
        account.token_expires_at = now + timedelta(seconds=expires_in)
        account.status = "active"
        await db.commit()
        logger.info("gmail_token_refreshed", account_id=account.id)

    return access_token, account
