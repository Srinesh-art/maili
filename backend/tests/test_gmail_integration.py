import base64
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import encrypt_secret
from app.models.system import AuditLog, ProcessingJob
from app.models.user import ConnectedAccount, User
from app.models.workflow import SuggestedReply
from app.services.gmail.provider import GmailEmailProvider, GmailHistoryExpiredError
from app.services.gmail.pubsub_auth import verify_pubsub_oidc_token
from app.services.gmail.token_manager import OAuthRefreshError, get_valid_gmail_token
from app.services.email.base import EmailMessageData
from app.services.email.factory import get_email_provider_for_account
from app.services.pipeline import process_email_by_provider_id
from app.services.reconciliation import _recover_undispatched_queued_jobs, sync_gmail_account_history


@pytest.mark.asyncio
async def test_google_account_isolation_and_minimum_scopes(
    client: AsyncClient, db_session: AsyncSession, ceo_token: str
):
    ceo = await db_session.scalar(select(User).where(User.email == "ceo@aicraise.org"))
    assert ceo is not None

    cal_acc = ConnectedAccount(
        user_id=ceo.id,
        provider="google",
        account_email="ceo.personal@gmail.com",
        encrypted_access_token=encrypt_secret("cal-access"),
        encrypted_refresh_token=encrypt_secret("cal-refresh"),
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        scopes="https://www.googleapis.com/auth/calendar.readonly",
        status="active",
        delta_link="cal-sync-token",
    )
    gmail_acc = ConnectedAccount(
        user_id=ceo.id,
        provider="google_gmail",
        account_email="ceo.personal@gmail.com",
        encrypted_access_token=encrypt_secret("gmail-access"),
        encrypted_refresh_token=encrypt_secret("gmail-refresh"),
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        scopes="https://www.googleapis.com/auth/gmail.readonly",
        status="active",
        delta_link="10050",
    )
    db_session.add_all([cal_acc, gmail_acc])
    await db_session.commit()

    # Provider resolution is account-specific
    assert get_email_provider_for_account(gmail_acc).provider_name == "google_gmail"
    with pytest.raises(RuntimeError, match="Only connected Gmail"):
        get_email_provider_for_account(None)

    # Disconnecting Gmail leaves Google Calendar untouched
    del_resp = await client.delete(
        "/api/v1/integrations/gmail",
        headers={"Authorization": f"Bearer {ceo_token}"},
    )
    assert del_resp.status_code == 200
    await db_session.refresh(cal_acc)
    await db_session.refresh(gmail_acc)
    assert cal_acc.status == "active"
    assert gmail_acc.status == "revoked"

    # Minimum readonly + compose scopes (gmail.send never requested)
    settings = get_settings()
    assert "https://www.googleapis.com/auth/gmail.readonly" in settings.gmail_scopes
    assert "https://www.googleapis.com/auth/gmail.compose" in settings.gmail_scopes
    assert "gmail.send" not in GmailEmailProvider.build_authorize_url("test-state")


@pytest.mark.asyncio
async def test_gmail_oauth_failure_classification(db_session: AsyncSession, monkeypatch):
    ceo = await db_session.scalar(select(User).where(User.email == "ceo@aicraise.org"))
    acc = ConnectedAccount(
        user_id=ceo.id,
        provider="google_gmail",
        account_email="expired.test@gmail.com",
        encrypted_access_token=encrypt_secret("old-access"),
        encrypted_refresh_token=encrypt_secret("old-refresh"),
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        scopes="https://www.googleapis.com/auth/gmail.readonly",
        status="active",
    )
    db_session.add(acc)
    await db_session.commit()
    await db_session.refresh(acc)

    import app.services.gmail.token_manager as tm

    # 1. Transient network error keeps status 'active'
    async def _net_err(_):
        raise httpx.ConnectError("network down")

    monkeypatch.setattr(tm, "_refresh_gmail_oauth_token", _net_err)
    with pytest.raises(RuntimeError, match="Transient"):
        await get_valid_gmail_token(db_session, acc.id)
    await db_session.refresh(acc)
    assert acc.status == "active"

    # 2. invalid_client marks 'config_error', not 'expired'
    async def _bad_client(_):
        raise OAuthRefreshError(401, "invalid_client")

    monkeypatch.setattr(tm, "_refresh_gmail_oauth_token", _bad_client)
    with pytest.raises(RuntimeError, match="invalid_client"):
        await get_valid_gmail_token(db_session, acc.id)
    await db_session.refresh(acc)
    assert acc.status == "config_error"

    # 3. invalid_grant explicitly marks 'expired'
    acc.status = "active"
    await db_session.commit()

    async def _invalid_grant(_):
        raise OAuthRefreshError(400, "invalid_grant")

    monkeypatch.setattr(tm, "_refresh_gmail_oauth_token", _invalid_grant)
    with pytest.raises(RuntimeError, match="invalid_grant"):
        await get_valid_gmail_token(db_session, acc.id)
    await db_session.refresh(acc)
    assert acc.status == "expired"


@pytest.mark.asyncio
async def test_gmail_multipage_history_and_404_full_recovery(
    db_session: AsyncSession, monkeypatch
):
    settings = get_settings()
    monkeypatch.setattr(settings, "celery_enabled", True)

    ceo = await db_session.scalar(select(User).where(User.email == "ceo@aicraise.org"))
    acc = ConnectedAccount(
        user_id=ceo.id,
        provider="google_gmail",
        account_email="sync.test@gmail.com",
        encrypted_access_token=encrypt_secret("valid-access"),
        encrypted_refresh_token=encrypt_secret("valid-refresh"),
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        scopes="https://www.googleapis.com/auth/gmail.readonly",
        status="active",
        delta_link="100",
    )
    db_session.add(acc)
    await db_session.commit()
    await db_session.refresh(acc)

    # Mock multi-page history.list (3 pages)
    async def _mock_multipage(self, token, start_hid):
        return ["gmsg-1", "gmsg-2", "gmsg-3"], "350"

    monkeypatch.setattr(GmailEmailProvider, "list_history_added_messages", _mock_multipage)

    dispatched: list[tuple[str, str, str | None]] = []
    import app.workers.celery_app as celery_mod

    monkeypatch.setattr(
        celery_mod.task_process_email,
        "delay",
        lambda mid, jid, aid=None: dispatched.append((mid, jid, aid)),
    )

    res = await sync_gmail_account_history(db_session, acc.id)
    assert res["discovered"] == 3
    assert res["queued"] == 3
    assert res["history_id"] == "350"
    assert len(dispatched) == 3

    # Verify mailbox-specific idempotency keys
    jobs = (await db_session.scalars(select(ProcessingJob))).all()
    keys = {j.idempotency_key for j in jobs}
    assert f"gmail:{acc.id}:gmsg-1" in keys
    assert f"gmail:{acc.id}:gmsg-3" in keys

    # Duplicate sync returns queued=0
    res_dup = await sync_gmail_account_history(db_session, acc.id)
    assert res_dup["queued"] == 0

    # HTTP 404 expired historyId triggers full inbox sync
    async def _expired_hist(self, token, start_hid):
        raise GmailHistoryExpiredError("404")

    async def _full_inbox(self, token):
        return ["gmsg-3", "gmsg-4", "gmsg-5"], "999"

    monkeypatch.setattr(GmailEmailProvider, "list_history_added_messages", _expired_hist)
    monkeypatch.setattr(GmailEmailProvider, "list_all_inbox_message_ids", _full_inbox)

    res_full = await sync_gmail_account_history(db_session, acc.id)
    assert res_full["full_sync"] is True
    assert res_full["queued"] == 2  # gmsg-4 and gmsg-5 only
    assert res_full["history_id"] == "999"

    # Durable recovery of stale queued jobs
    stale_job = ProcessingJob(
        idempotency_key=f"gmail:{acc.id}:gmsg-stale",
        job_type="process_email",
        provider_message_id="gmsg-stale",
        status="queued",
        created_at=datetime.now(timezone.utc) - timedelta(minutes=2),
    )
    db_session.add(stale_job)
    await db_session.commit()
    recovered = await _recover_undispatched_queued_jobs(db_session)
    assert recovered >= 1


@pytest.mark.asyncio
async def test_gmail_pubsub_oidc_auth_and_outbound_loop_guard(
    client: AsyncClient, db_session: AsyncSession, monkeypatch
):
    settings = get_settings()
    monkeypatch.setattr(settings, "gmail_pubsub_audience", "https://exec.aicraise.org/api/v1/webhooks/gmail/pubsub")
    monkeypatch.setattr(settings, "gmail_pubsub_service_account_email", "pubsub-push@aicraise.iam.gserviceaccount.com")

    # 1. Missing token -> 401
    r1 = await client.post("/api/v1/webhooks/gmail/pubsub", json={"message": {"data": "e30="}})
    assert r1.status_code == 401

    # 2. Valid RS256 OIDC JWT verification
    priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv_key.public_key()))
    pub_jwk["kid"] = "test-kid-1"
    jwks = {"keys": [pub_jwk]}

    valid_token = jwt.encode(
        {
            "iss": "https://accounts.google.com",
            "aud": settings.gmail_pubsub_audience,
            "email": settings.gmail_pubsub_service_account_email,
            "email_verified": True,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        priv_key,
        algorithm="RS256",
        headers={"kid": "test-kid-1"},
    )
    claims = await verify_pubsub_oidc_token(f"Bearer {valid_token}", jwks_override=jwks)
    assert claims["email"] == settings.gmail_pubsub_service_account_email

    # Wrong service account -> PermissionError
    bad_token = jwt.encode(
        {
            "iss": "https://accounts.google.com",
            "aud": settings.gmail_pubsub_audience,
            "email": "attacker@evil.iam.gserviceaccount.com",
            "email_verified": True,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        priv_key,
        algorithm="RS256",
        headers={"kid": "test-kid-1"},
    )
    with pytest.raises(PermissionError):
        await verify_pubsub_oidc_token(f"Bearer {bad_token}", jwks_override=jwks)

    # 3. Outbound loop guard for Gmail account
    ceo = await db_session.scalar(select(User).where(User.email == "ceo@aicraise.org"))
    acc = ConnectedAccount(
        user_id=ceo.id,
        provider="google_gmail",
        account_email="ceo.gmail@gmail.com",
        encrypted_access_token=encrypt_secret("tok"),
        encrypted_refresh_token=encrypt_secret("ref"),
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        scopes="https://www.googleapis.com/auth/gmail.readonly",
        status="active",
    )
    db_session.add(acc)
    await db_session.commit()
    await db_session.refresh(acc)

    async def _get_outbound(self, token, mid, db=None):
        return EmailMessageData(
            provider_message_id=mid,
            conversation_id="g-thread-1",
            internet_message_id="<out@gmail.com>",
            sender_name="CEO",
            sender_email="ceo.gmail@gmail.com",
            to_recipients=["external@partner.com"],
            cc_recipients=[],
            subject="Sent from Gmail",
            body_preview="Test",
            body_text="Test",
            received_at=datetime.now(timezone.utc),
            direction="outgoing",
        )

    monkeypatch.setattr(GmailEmailProvider, "get_message", _get_outbound)
    monkeypatch.setattr(GmailEmailProvider, "get_conversation_messages", AsyncMock(return_value=[]))

    eid = await process_email_by_provider_id(
        "gmsg-outbound-1", db_override=db_session, connected_account_id=acc.id
    )
    assert eid is not None
    assert await db_session.scalar(select(SuggestedReply).where(SuggestedReply.email_id == eid)) is None
    assert await db_session.scalar(select(AuditLog).where(AuditLog.event_type == "outbound_email_skipped_loop_guard")) is not None
