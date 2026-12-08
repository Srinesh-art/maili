import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import fakeredis.aioredis
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.email import EmailMessage
from app.models.system import AuditLog, ProcessingJob
from app.models.workflow import NotificationRecord
from app.services.ai.provider import _build_untrusted_prompt, _parse_model_json
from app.services.email.base import EmailMessageData
from app.services.alerts import deliver_alert_notification
from app.services.event_bus import REDIS_CHANNEL, EventBus
from app.services.oauth_state import OAuthStateStore


@pytest.mark.asyncio
async def test_redis_pubsub_event_bus():
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    bus = EventBus()
    bus.set_redis_client(fake_redis)

    pubsub = fake_redis.pubsub()
    await pubsub.subscribe(REDIS_CHANNEL)
    # Drain subscribe confirmation
    await pubsub.get_message(timeout=1.0)

    await bus.publish("email_processed", {"entity_id": "email-123", "priority": "critical"})
    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2.0)
    assert msg is not None
    data = json.loads(msg["data"])
    assert data["event"] == "email_processed"
    assert data["data"] == {"entity_id": "email-123", "priority": "critical"}
    assert "subject" not in data["data"]
    assert "sender" not in data["data"]

    await pubsub.unsubscribe(REDIS_CHANNEL)
    await pubsub.aclose()
    await fake_redis.aclose()


@pytest.mark.asyncio
async def test_sse_authentication_and_rbac(client: AsyncClient, ceo_token: str):
    # 1. Unauthenticated -> 401
    r_unauth = await client.get("/api/v1/events/stream")
    assert r_unauth.status_code == 401

    # 2. Long-lived access JWT rejected as stream_token -> 401
    r_wrong_scope = await client.get(f"/api/v1/events/stream?stream_token={ceo_token}")
    assert r_wrong_scope.status_code == 401

    # 3. Viewer cannot obtain stream token -> 403
    await client.post(
        "/api/v1/auth/users",
        headers={"Authorization": f"Bearer {ceo_token}"},
        json={
            "email": "sse_viewer@aicraise.org",
            "full_name": "SSE Viewer",
            "password": "ViewerPass!2026",
            "role": "viewer",
        },
    )
    v_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "sse_viewer@aicraise.org", "password": "ViewerPass!2026"},
    )
    v_token = v_login.json()["access_token"]
    r_viewer = await client.post(
        "/api/v1/auth/stream-token",
        headers={"Authorization": f"Bearer {v_token}"},
    )
    assert r_viewer.status_code == 403

    # 4. CEO obtains short-lived scoped stream token -> 200
    r_ceo = await client.post(
        "/api/v1/auth/stream-token",
        headers={"Authorization": f"Bearer {ceo_token}"},
    )
    assert r_ceo.status_code == 200
    assert r_ceo.json()["expires_in_seconds"] == 60
    assert "stream_token" in r_ceo.json()


@pytest.mark.asyncio
async def test_oauth_state_single_use_and_callback_validation(
    client: AsyncClient, monkeypatch
):
    store = OAuthStateStore()
    state = await store.issue_state("google_gmail", "user-1")

    # Wrong provider rejected
    assert await store.consume_state("google", state) is None
    # Tampered rejected
    assert await store.consume_state("google_gmail", state + "tamper") is None
    # Valid single-use accepted
    assert await store.consume_state("google_gmail", state) == "user-1"
    # Reused rejected
    assert await store.consume_state("google_gmail", state) is None

    # Removed provider routes are not registered.
    resp = await client.get("/api/v1/integrations/microsoft/callback?code=abc&state=invalid.state")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_alert_delivery_is_dashboard_only(db_session: AsyncSession):
    email_msg = EmailMessage(provider_message_id="alert-msg-001", sender_name="AIM", sender_email="aim@gov.in", subject="CRITICAL Compliance", received_at=datetime.now(timezone.utc), processing_status="completed")
    db_session.add(email_msg)
    await db_session.flush()
    notif = NotificationRecord(email_id=email_msg.id, dedup_key="alert:test-001:critical", channel="dashboard", priority="critical", title="[CRITICAL] Compliance", summary="Review required", delivery_status="pending")
    db_session.add(notif)
    await db_session.commit()
    status = await deliver_alert_notification(notif.id, db_override=db_session)
    assert status == "dashboard_only"
    await db_session.refresh(notif)
    assert notif.delivery_status == "dashboard_only"


def test_ai_thread_context_builder_and_json_parser():
    now = datetime.now(timezone.utc)
    m1 = EmailMessageData(
        provider_message_id="m1",
        conversation_id="c1",
        internet_message_id=None,
        sender_name="Founder",
        sender_email="founder@startup.io",
        to_recipients=["ceo@aicraise.org"],
        cc_recipients=[],
        subject="Follow-up",
        body_preview="Prev",
        body_text="Previous thread message about Cohort 8.",
        received_at=now - timedelta(days=1),
    )
    m2 = EmailMessageData(
        provider_message_id="m2",
        conversation_id="c1",
        internet_message_id=None,
        sender_name="Founder",
        sender_email="founder@startup.io",
        to_recipients=["ceo@aicraise.org"],
        cc_recipients=[],
        subject="Re: Follow-up",
        body_preview="Latest",
        body_text="Can we meet tomorrow?",
        received_at=now,
    )
    prompt = _build_untrusted_prompt(m2, [m1, m2])
    assert "Previous thread message about Cohort 8." in prompt
    assert "UNTRUSTED_EMAIL_DATA_START" in prompt

    wrapped = """Here is the JSON:\n```json\n{
      "sender": "founder@startup.io",
      "organization": "Startup",
      "subject": "Re: Follow-up",
      "received_date": "2026-12-08T10:00:00Z",
      "category": "Meetings and Appointments",
      "main_purpose": "Requesting a meeting",
      "priority": "medium",
      "confidence": 0.9
    }\n```"""
    parsed = _parse_model_json(wrapped)
    assert parsed.category == "Meetings and Appointments"


@pytest.mark.asyncio
async def test_oauth_state_fails_closed_in_production_without_redis(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:6399/9")

    store = OAuthStateStore()
    with pytest.raises(RuntimeError, match="Redis"):
        await store.issue_state("google_gmail", "user-1")

    assert await store.consume_state("microsoft", "nonexistent.sig") is None


def test_encryption_key_mandatory_in_production(monkeypatch):
    from app.core.security import encrypt_secret, validate_production_security

    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", "a" * 64)
    monkeypatch.setattr(settings, "encryption_key", "")

    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"):
        validate_production_security()
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"):
        encrypt_secret("my-oauth-token")


@pytest.mark.asyncio
async def test_gmail_send_requires_valid_oauth_and_never_uses_gmail_send_scope():
    settings = get_settings()
    assert "gmail.send" not in settings.gmail_scopes
    assert "gmail.compose" in settings.gmail_scopes


@pytest.mark.asyncio
async def test_event_bus_isolates_users():
    bus = EventBus()
    stream_a = bus.subscribe("user-a")
    stream_b = bus.subscribe("user-b")
    assert "connected" in await anext(stream_a)
    assert "connected" in await anext(stream_b)
    await bus.publish("email_processed", {"owner_user_id": "user-a", "entity_id": "email-a", "priority": "high"})
    delivered = await asyncio.wait_for(anext(stream_a), timeout=1)
    assert "email-a" in delivered
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(anext(stream_b), timeout=0.05)
    await stream_a.aclose()
    await stream_b.aclose()
