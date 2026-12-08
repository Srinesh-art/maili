import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import get_settings
from app.models.user import ConnectedAccount, User
from app.models.email import EmailMessage
from app.core.security import encrypt_secret
from datetime import datetime, timedelta, timezone

@pytest.mark.asyncio
async def test_only_google_integrations_are_exposed(client: AsyncClient, ceo_token: str):
    headers = {"Authorization": f"Bearer {ceo_token}"}
    status = await client.get("/api/v1/integrations/status", headers=headers)
    assert status.status_code == 200
    data = status.json()
    assert set(data) == {"google", "gmail", "ai"}
    assert "microsoft" not in data
    for path in ("/api/v1/integrations/microsoft/authorize", "/api/v1/webhooks/outlook", "/api/v1/simulator/random"):
        response = await client.get(path, headers=headers) if path.endswith("authorize") else await client.post(path, headers=headers, json={})
        assert response.status_code == 404

@pytest.mark.asyncio
async def test_gmail_readonly_and_reply_send_disabled(client: AsyncClient, ceo_token: str, db_session: AsyncSession):
    settings = get_settings()
    assert "https://www.googleapis.com/auth/gmail.readonly" in settings.gmail_scopes
    assert "https://www.googleapis.com/auth/gmail.compose" in settings.gmail_scopes
    assert "gmail.send" not in settings.gmail_scopes
    assert "gmail.modify" not in settings.gmail_scopes
    response = await client.post("/api/v1/replies/not-a-real-reply/approve-send", headers={"Authorization": f"Bearer {ceo_token}"}, json={})
    assert response.status_code == 404  # resource lookup remains tenant-scoped before any send path


@pytest.mark.asyncio
async def test_email_data_isolated_between_users(client: AsyncClient, db_session: AsyncSession, ceo_token: str):
    ceo = await db_session.scalar(select(User).where(User.email == "ceo@aicraise.org"))
    created = await client.post("/api/v1/auth/users", headers={"Authorization": f"Bearer {ceo_token}"}, json={"email": "second.exec@aicraise.org", "full_name": "Second Executive", "password": "SecondPass!2026", "role": "ceo"})
    assert created.status_code == 201, created.text
    second_login = await client.post("/api/v1/auth/login", json={"email": "second.exec@aicraise.org", "password": "SecondPass!2026"})
    second_token = second_login.json()["access_token"]
    second = await db_session.scalar(select(User).where(User.email == "second.exec@aicraise.org"))
    now = datetime.now(timezone.utc)
    acc_a = ConnectedAccount(user_id=ceo.id, provider="google_gmail", account_email="owner.a@gmail.com", encrypted_access_token=encrypt_secret("a-access"), encrypted_refresh_token=encrypt_secret("a-refresh"), token_expires_at=now+timedelta(hours=1), scopes="https://www.googleapis.com/auth/gmail.readonly", status="active")
    acc_b = ConnectedAccount(user_id=second.id, provider="google_gmail", account_email="owner.b@gmail.com", encrypted_access_token=encrypt_secret("b-access"), encrypted_refresh_token=encrypt_secret("b-refresh"), token_expires_at=now+timedelta(hours=1), scopes="https://www.googleapis.com/auth/gmail.readonly", status="active")
    db_session.add_all([acc_a, acc_b])
    await db_session.flush()
    msg_a = EmailMessage(provider_message_id="tenant-a-message", connected_account_id=acc_a.id, sender_name="A", sender_email="a@external.test", subject="Private A", received_at=now, body_text="A")
    msg_b = EmailMessage(provider_message_id="tenant-b-message", connected_account_id=acc_b.id, sender_name="B", sender_email="b@external.test", subject="Private B", received_at=now, body_text="B")
    db_session.add_all([msg_a, msg_b])
    await db_session.commit()
    headers_a = {"Authorization": f"Bearer {ceo_token}"}
    headers_b = {"Authorization": f"Bearer {second_token}"}
    list_a = await client.get("/api/v1/emails", headers=headers_a)
    list_b = await client.get("/api/v1/emails", headers=headers_b)
    assert list_a.status_code == 200 and list_b.status_code == 200
    ids_a = {x["id"] for x in list_a.json()}
    ids_b = {x["id"] for x in list_b.json()}
    assert msg_a.id in ids_a and msg_b.id not in ids_a
    assert msg_b.id in ids_b and msg_a.id not in ids_b
    denied = await client.get(f"/api/v1/emails/{msg_b.id}", headers=headers_a)
    assert denied.status_code == 404
