from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import decrypt_secret, encrypt_secret
from app.models.user import ConnectedAccount
from app.services.calendar.live_provider import LiveGoogleCalendarProvider


async def get_valid_google_token(db: AsyncSession, user_id: str | None = None) -> tuple[str, Optional[ConnectedAccount]]:
    settings = get_settings()
    conditions = [
        ConnectedAccount.provider == "google",
        ConnectedAccount.status == "active",
    ]
    if user_id:
        conditions.append(ConnectedAccount.user_id == user_id)
    account = await db.scalar(select(ConnectedAccount).where(*conditions))
    if not account:
        raise RuntimeError("No active Google Calendar account connected")

    access_token = decrypt_secret(account.encrypted_access_token)
    now = datetime.now(timezone.utc)
    if account.token_expires_at and account.token_expires_at <= now + timedelta(minutes=5):
        refresh_token = decrypt_secret(account.encrypted_refresh_token)
        if not refresh_token:
            account.status = "expired"
            await db.commit()
            raise RuntimeError("Google refresh token missing; re-authentication required")
        token_data = await LiveGoogleCalendarProvider.refresh_access_token(refresh_token)
        access_token = token_data["access_token"]
        account.encrypted_access_token = encrypt_secret(access_token)
        expires_in = int(token_data.get("expires_in", 3600))
        account.token_expires_at = now + timedelta(seconds=expires_in)
        await db.commit()

    return access_token, account
