import base64
from datetime import datetime, timedelta, timezone
from email import message_from_bytes

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import encrypt_secret
from app.models.email import EmailAnalysis, EmailMessage, EmailThread
from app.models.system import AuditLog
from app.models.user import ConnectedAccount, User
from app.models.workflow import ApprovalRecord, SuggestedReply
from app.services.gmail.provider import GmailEmailProvider, _build_mime_raw


def test_mime_threading_headers():
    raw_b64 = _build_mime_raw(
        to_recipients=["founder@startup.example"],
        cc_recipients=["team@aicraise.org"],
        subject="Re: Term Sheet",
        body_text="Thank you for the update.",
        in_reply_to="<orig-123@mail.gmail.com>",
    )
    padded = raw_b64 + "=" * (-len(raw_b64) % 4)
    parsed = message_from_bytes(base64.urlsafe_b64decode(padded))
    assert parsed["To"] == "founder@startup.example"
    assert parsed["Cc"] == "team@aicraise.org"
    assert parsed["Subject"] == "Re: Term Sheet"
    assert parsed["In-Reply-To"] == "<orig-123@mail.gmail.com>"
    assert parsed["References"] == "<orig-123@mail.gmail.com>"


@pytest.mark.asyncio
async def test_ai_gmail_reply_workflow_isolation_and_scope_guard(
    client: AsyncClient, db_session: AsyncSession, ceo_token: str, monkeypatch
):
    headers = {"Authorization": f"Bearer {ceo_token}"}
    ceo = await db_session.scalar(select(User).where(User.email == "ceo@aicraise.org"))
    assert ceo is not None

    # 1. Create CEO's Gmail account (initially readonly only)
    acc = ConnectedAccount(
        user_id=ceo.id,
        provider="google_gmail",
        account_email="ceo.gmail@gmail.com",
        encrypted_access_token=encrypt_secret("mock-gmail-access"),
        encrypted_refresh_token=encrypt_secret("mock-gmail-refresh"),
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        scopes="https://www.googleapis.com/auth/gmail.readonly",
        status="active",
    )
    db_session.add(acc)
    await db_session.flush()

    thread = EmailThread(
        conversation_id="gmail-thread-999",
        subject="Partnership Proposal",
        participants_json=["partner@corp.example", "ceo.gmail@gmail.com"],
        last_message_at=datetime.now(timezone.utc),
        message_count=1,
    )
    db_session.add(thread)
    await db_session.flush()

    email_msg = EmailMessage(
        provider_message_id="gmail-msg-999",
        internet_message_id="<msg999@corp.example>",
        thread_id=thread.id,
        connected_account_id=acc.id,
        sender_name="Partner Lead",
        sender_email="partner@corp.example",
        to_recipients_json=["ceo.gmail@gmail.com"],
        cc_recipients_json=[],
        subject="Partnership Proposal",
        body_preview="Can we discuss a CSR partnership?",
        body_text="Dear CEO, Could we schedule a call to discuss a CSR partnership?",
        received_at=datetime.now(timezone.utc),
        processing_status="completed",
    )
    db_session.add(email_msg)
    await db_session.flush()

    db_session.add(
        EmailAnalysis(
            email_id=email_msg.id,
            primary_category="Corporate Partnerships and CSR",
            main_purpose="CSR partnership inquiry",
            priority="high",
            security_status="clean",
            confidence=0.92,
        )
    )
    await db_session.commit()

    # 2. Generate AI reply (Concise tone + custom instructions)
    gen_resp = await client.post(
        "/api/v1/replies/generate",
        headers=headers,
        json={
            "email_id": email_msg.id,
            "tone": "Concise",
            "custom_instructions": "Ask them to send the concept note first.",
        },
    )
    assert gen_resp.status_code == 200, gen_resp.text
    reply_id = gen_resp.json()["id"]
    assert "Ask them to send the concept note first." in gen_resp.json()["body_text"]

    # 3. Missing gmail.compose scope blocks save-draft & approve-send with 403
    save_blocked = await client.post(
        f"/api/v1/replies/{reply_id}/save-draft",
        headers=headers,
        json={"body_text": "Edited body"},
    )
    assert save_blocked.status_code == 403
    assert "gmail.compose" in save_blocked.json()["detail"]

    send_blocked = await client.post(
        f"/api/v1/replies/{reply_id}/approve-send",
        headers=headers,
        json={"edited_body_text": "Edited body"},
    )
    assert send_blocked.status_code == 403

    # 4. Tenant isolation: another admin cannot access or send CEO's reply
    await client.post(
        "/api/v1/auth/users",
        headers=headers,
        json={
            "email": "other.admin@aicraise.org",
            "full_name": "Other Admin",
            "password": "OtherAdmin!2026",
            "role": "admin",
        },
    )
    other_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "other.admin@aicraise.org", "password": "OtherAdmin!2026"},
    )
    other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
    iso_resp = await client.post(
        f"/api/v1/replies/{reply_id}/approve-send",
        headers=other_headers,
        json={},
    )
    assert iso_resp.status_code == 403

    # 5. Upgrade account scope to include gmail.compose and mock Gmail draft + send APIs
    acc.scopes = (
        "https://www.googleapis.com/auth/gmail.readonly "
        "https://www.googleapis.com/auth/gmail.compose"
    )
    await db_session.commit()

    captured_send: dict = {}

    async def _mock_create_draft(self, **kwargs):
        return "gmail-draft-abc"

    async def _mock_send_msg(self, **kwargs):
        captured_send.update(kwargs)
        return {"id": "gmail-sent-xyz", "threadId": kwargs.get("thread_id"), "labelIds": ["SENT"]}

    async def _mock_status(self, token, msg_id):
        return {"id": msg_id, "thread_id": "gmail-thread-999", "label_ids": ["SENT"]}

    monkeypatch.setattr(GmailEmailProvider, "create_gmail_draft", _mock_create_draft)
    monkeypatch.setattr(GmailEmailProvider, "send_gmail_message", _mock_send_msg)
    monkeypatch.setattr(GmailEmailProvider, "get_sent_message_status", _mock_status)

    save_ok = await client.post(
        f"/api/v1/replies/{reply_id}/save-draft",
        headers=headers,
        json={"body_text": "Edited executive reply: Please share the concept note."},
    )
    assert save_ok.status_code == 200
    assert save_ok.json()["provider_draft_id"] == "gmail-draft-abc"

    send_ok = await client.post(
        f"/api/v1/replies/{reply_id}/approve-send",
        headers=headers,
        json={"comment": "CEO approved"},
    )
    assert send_ok.status_code == 200
    assert send_ok.json()["gmail_message_id"] == "gmail-sent-xyz"
    assert captured_send["thread_id"] == "gmail-thread-999"
    assert captured_send["in_reply_to"] == "<msg999@corp.example>"
    assert captured_send["draft_id"] == "gmail-draft-abc"

    # Duplicate send blocked
    dup_send = await client.post(
        f"/api/v1/replies/{reply_id}/approve-send",
        headers=headers,
        json={},
    )
    assert dup_send.status_code == 400

    # Outbound EmailMessage, Thread count, ApprovalRecord & AuditLog updated
    await db_session.refresh(thread)
    assert thread.message_count == 2
    assert await db_session.scalar(
        select(ApprovalRecord).where(ApprovalRecord.target_id == reply_id)
    ) is not None
    assert await db_session.scalar(
        select(AuditLog).where(AuditLog.event_type == "gmail_reply_sent")
    ) is not None

    # Status endpoint
    st = await client.get(f"/api/v1/replies/{reply_id}/status", headers=headers)
    assert st.status_code == 200
    assert st.json()["status"] == "approved_sent"
    assert st.json()["gmail_status"]["id"] == "gmail-sent-xyz"
