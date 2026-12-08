import base64
import json
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import get_db
from app.models.user import ConnectedAccount
from app.services.gmail.pubsub_auth import verify_pubsub_oidc_token

router = APIRouter(prefix="/webhooks", tags=["Google Webhooks"])
logger = get_logger(__name__)


class PubSubMessage(BaseModel):
    data: str
    messageId: Optional[str] = None
    publishTime: Optional[str] = None


class GmailPubSubEnvelope(BaseModel):
    message: PubSubMessage
    subscription: Optional[str] = None


@router.post("/gmail/pubsub", status_code=status.HTTP_202_ACCEPTED)
@router.post("/gmail", status_code=status.HTTP_202_ACCEPTED, include_in_schema=False)
async def gmail_pubsub_webhook(
    envelope: GmailPubSubEnvelope,
    background_tasks: BackgroundTasks,
    authorization: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Receive authenticated Gmail history notifications from Google Pub/Sub."""
    settings = get_settings()
    try:
        await verify_pubsub_oidc_token(authorization)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid Pub/Sub identity token") from exc

    try:
        padded = envelope.message.data + "=" * (-len(envelope.message.data) % 4)
        decoded = json.loads(base64.b64decode(padded.encode("ascii")).decode("utf-8"))
        email_address = str(decoded["emailAddress"]).strip().lower()
        history_id = str(decoded["historyId"]).strip()
        if not email_address or not history_id:
            raise ValueError("Missing Gmail account or history cursor")
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid Gmail Pub/Sub message payload") from exc

    account = await db.scalar(select(ConnectedAccount).where(
        ConnectedAccount.provider == "google_gmail",
        ConnectedAccount.account_email.ilike(email_address),
        ConnectedAccount.status == "active",
    ))
    if not account:
        return {"status": "ignored", "reason": "no_active_gmail_account"}

    if settings.celery_enabled:
        try:
            from app.workers.celery_app import task_sync_gmail_history
            task_sync_gmail_history.delay(account.id, history_id)
        except Exception as exc:
            logger.error("gmail_celery_dispatch_failed", account_id=account.id, error=str(exc))
    elif settings.app_env != "production":
        from app.services.reconciliation import sync_gmail_account_history
        background_tasks.add_task(sync_gmail_account_history, None, account.id, history_id)

    return {"status": "accepted", "account_id": account.id, "history_id": history_id}
