import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_roles
from app.core.config import get_settings
from app.core.security import encrypt_secret
from app.db.session import get_db
from app.models.system import AuditLog, WebhookSubscription
from app.models.user import ConnectedAccount, User
from app.services.calendar.live_provider import LiveGoogleCalendarProvider
from app.services.gmail.provider import GmailEmailProvider
from app.services.gmail.token_manager import get_valid_gmail_token
from app.services.oauth_state import oauth_state_store

router = APIRouter(prefix="/integrations", tags=["Integrations"])


@router.get("/status")
async def integration_status(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    settings = get_settings()
    accounts = (await db.scalars(select(ConnectedAccount).where(ConnectedAccount.user_id == current_user.id))).all()
    account_ids = [a.id for a in accounts]
    subs = (await db.scalars(select(WebhookSubscription).where(WebhookSubscription.connected_account_id.in_(account_ids)))) .all() if account_ids else []
    return {
        "google": {
            "mode": "live" if settings.is_google_configured else "not_configured",
            "credentials_configured": settings.is_google_configured,
            "connected_accounts": [{"id": a.id, "email": a.account_email, "status": a.status, "last_synced_at": a.last_synced_at} for a in accounts if a.provider == "google"],
        },
        "gmail": {
            "mode": "live" if settings.is_google_configured else "not_configured",
            "credentials_configured": settings.is_google_configured,
            "pubsub_configured": bool(settings.gmail_pubsub_topic and settings.gmail_pubsub_audience and settings.gmail_pubsub_service_account_email),
            "scopes": settings.gmail_scopes,
            "connected_accounts": [{"id": a.id, "email": a.account_email, "status": a.status, "scopes": a.scopes or "", "last_synced_at": a.last_synced_at, "history_id": a.delta_link} for a in accounts if a.provider == "google_gmail"],
            "watches": [{"id": x.id, "provider_watch_id": x.provider_watch_id, "expires_at": x.expires_at, "status": x.status} for x in subs if x.provider_watch_id.startswith("gmail-watch:")],
        },
        "ai": {"provider": settings.ai_provider, "model": settings.ai_model},
    }


@router.get("/google/authorize")
async def google_authorize(current_user: User = Depends(require_roles("ceo", "admin"))):
    settings = get_settings()
    if not settings.is_google_configured:
        raise HTTPException(
            status_code=400,
            detail="Google OAuth credentials (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET) are not configured in .env",
        )
    state = await oauth_state_store.issue_state("google", current_user.id)
    return {"authorize_url": LiveGoogleCalendarProvider.build_authorize_url(state), "state": state}


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not settings.is_google_configured:
        raise HTTPException(status_code=400, detail="Google OAuth not configured")

    user_id = await oauth_state_store.consume_state("google", state)
    if not user_id:
        db.add(
            AuditLog(
                actor_type="system",
                event_type="oauth_state_validation_failed",
                entity_type="connected_account",
                summary="Rejected Google OAuth callback with invalid, expired, or reused state",
            )
        )
        await db.commit()
        raise HTTPException(status_code=400, detail="Invalid, expired, or already-used OAuth state")

    token_data = await LiveGoogleCalendarProvider.exchange_code_for_tokens(code)
    user = await db.scalar(select(User).where(User.id == user_id))
    if not user:
        raise HTTPException(status_code=404, detail="Authorized user not found")

    expires_in = int(token_data.get("expires_in", 3600))
    account = await db.scalar(
        select(ConnectedAccount).where(
            ConnectedAccount.user_id == user.id, ConnectedAccount.provider == "google"
        )
    )
    if not account:
        account = ConnectedAccount(
            user_id=user.id,
            provider="google",
            account_email=user.email,
        )
        db.add(account)

    account.encrypted_access_token = encrypt_secret(token_data["access_token"])
    if token_data.get("refresh_token"):
        account.encrypted_refresh_token = encrypt_secret(token_data["refresh_token"])
    account.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    account.scopes = token_data.get("scope", settings.google_scopes)
    account.status = "active"

    db.add(
        AuditLog(
            actor_user_id=user.id,
            actor_type="user",
            event_type="google_oauth_connected",
            entity_type="connected_account",
            entity_id=account.id,
            summary="Google Calendar OAuth 2.0 account connected",
        )
    )
    await db.commit()
    if "application/json" in request.headers.get("accept", ""):
        return {"status": "connected", "provider": "google"}
    return RedirectResponse(url=f"{settings.dashboard_public_url}?oauth=google&status=connected")


@router.get("/gmail/authorize")
async def gmail_authorize(current_user: User = Depends(require_roles("ceo", "admin"))):
    settings = get_settings()
    if not settings.is_google_configured:
        raise HTTPException(
            status_code=400,
            detail="Google OAuth credentials (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET) are not configured in .env",
        )
    state = await oauth_state_store.issue_state("google_gmail", current_user.id)
    return {"authorize_url": GmailEmailProvider.build_authorize_url(state), "state": state}


@router.get("/gmail/callback")
async def gmail_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not settings.is_google_configured:
        raise HTTPException(status_code=400, detail="Google OAuth not configured")

    user_id = await oauth_state_store.consume_state("google_gmail", state)
    if not user_id:
        db.add(
            AuditLog(
                actor_type="system",
                event_type="oauth_state_validation_failed",
                entity_type="connected_account",
                summary="Rejected Gmail OAuth callback with invalid, expired, or reused state",
            )
        )
        await db.commit()
        raise HTTPException(status_code=400, detail="Invalid, expired, or already-used OAuth state")

    token_data = await GmailEmailProvider.exchange_code_for_tokens(code)
    user = await db.scalar(select(User).where(User.id == user_id))
    if not user:
        raise HTTPException(status_code=404, detail="Authorized user not found")

    gmail_provider = GmailEmailProvider()
    profile = await gmail_provider.get_profile(token_data["access_token"])
    gmail_email = profile.get("email") or user.email

    expires_in = int(token_data.get("expires_in", 3600))
    account = await db.scalar(
        select(ConnectedAccount).where(
            ConnectedAccount.user_id == user.id,
            ConnectedAccount.provider == "google_gmail",
            ConnectedAccount.account_email == gmail_email,
        )
    )
    if not account:
        account = ConnectedAccount(
            user_id=user.id,
            provider="google_gmail",
            account_email=gmail_email,
        )
        db.add(account)

    account.encrypted_access_token = encrypt_secret(token_data["access_token"])
    if token_data.get("refresh_token"):
        account.encrypted_refresh_token = encrypt_secret(token_data["refresh_token"])
    account.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    account.scopes = token_data.get("scope", settings.gmail_scopes)
    account.status = "active"
    if profile.get("history_id") and not account.delta_link:
        account.delta_link = str(profile["history_id"])

    db.add(
        AuditLog(
            actor_user_id=user.id,
            actor_type="user",
            event_type="gmail_oauth_connected",
            entity_type="connected_account",
            entity_id=account.id,
            summary=f"Gmail OAuth 2.0 account connected ({gmail_email}) with granted scopes recorded",
        )
    )
    await db.commit()
    if "application/json" in request.headers.get("accept", ""):
        return {"status": "connected", "provider": "google_gmail", "email": gmail_email}
    return RedirectResponse(url=f"{settings.dashboard_public_url}?oauth=gmail&status=connected")


@router.post("/gmail/watch")
async def start_gmail_watch(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "admin")),
):
    settings = get_settings()
    if not settings.gmail_pubsub_topic:
        raise HTTPException(status_code=400, detail="GMAIL_PUBSUB_TOPIC is not configured in .env")
    token, account = await get_valid_gmail_token(db, user_id=current_user.id)
    gmail = GmailEmailProvider()
    history_id, exp = await gmail.watch_mailbox(token, settings.gmail_pubsub_topic)

    sub_key = f"gmail-watch:{account.id}"
    sub = await db.scalar(
        select(WebhookSubscription).where(WebhookSubscription.provider_watch_id == sub_key)
    )
    if not sub:
        sub = WebhookSubscription(
            connected_account_id=account.id,
            provider_watch_id=sub_key,
            resource=settings.gmail_pubsub_topic,
            change_type="messageAdded",
            notification_url=settings.gmail_pubsub_audience or "pubsub-push",
            client_state_hash="oidc-jwt",
            expires_at=exp,
            status="active",
        )
        db.add(sub)
    else:
        sub.expires_at = exp
        sub.status = "active"

    if history_id and not account.delta_link:
        account.delta_link = history_id

    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="gmail_watch_started",
            entity_type="webhook_subscription",
            entity_id=sub.id,
            summary=f"Started Gmail Pub/Sub watch for {account.account_email}",
        )
    )
    await db.commit()
    return {"status": "active", "expires_at": exp, "history_id": history_id}


@router.post("/gmail/reconcile")
async def reconcile_gmail(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    from app.services.reconciliation import sync_gmail_account_history

    _, account = await get_valid_gmail_token(db, user_id=current_user.id)
    return await sync_gmail_account_history(db, account.id)


@router.delete("/{provider}")
async def disconnect_integration(provider: str, db: AsyncSession = Depends(get_db), current_user: User = Depends(require_roles("ceo", "admin"))):
    provider_map = {"google": "google", "gmail": "google_gmail"}
    if provider not in provider_map:
        raise HTTPException(status_code=404, detail="Integration not found")
    accounts = (await db.scalars(select(ConnectedAccount).where(ConnectedAccount.user_id == current_user.id, ConnectedAccount.provider == provider_map[provider], ConnectedAccount.status != "revoked"))).all()
    for account in accounts:
        account.status = "revoked"
        account.encrypted_access_token = ""
        account.encrypted_refresh_token = ""
    db.add(AuditLog(actor_user_id=current_user.id, actor_type="user", event_type=f"{provider}_oauth_disconnected", entity_type="connected_account", summary=f"Disconnected {provider} integration ({len(accounts)} account(s))"))
    await db.commit()
    return {"status": "disconnected", "provider": provider, "revoked_count": len(accounts)}

