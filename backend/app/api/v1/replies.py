import hashlib
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.email import EmailAnalysis, EmailMessage, EmailThread
from app.models.system import AuditLog
from app.models.user import ConnectedAccount, User
from app.models.work import Commitment
from app.models.workflow import ApprovalRecord, SuggestedReply
from app.services.ai.reply_generator import ReplyTone, generate_ai_reply
from app.services.event_bus import event_bus
from app.services.gmail.provider import GmailEmailProvider
from app.services.gmail.token_manager import get_valid_gmail_token

router = APIRouter(prefix="/replies", tags=["Email Response & Approval"])


class ReplyGenerateRequest(BaseModel):
    email_id: str
    tone: ReplyTone = "Professional"
    custom_instructions: Optional[str] = Field(default=None, max_length=1000)


class ReplyEditRequest(BaseModel):
    recipients: Optional[list[str]] = None
    cc: Optional[list[str]] = None
    subject: Optional[str] = None
    body_text: str = Field(min_length=1)


class ReplyDecisionRequest(BaseModel):
    comment: Optional[str] = None
    edited_body_text: Optional[str] = None
    subject: Optional[str] = None
    recipients: Optional[list[str]] = None
    cc: Optional[list[str]] = None


def _has_gmail_compose_scope(account: ConnectedAccount) -> bool:
    scopes = set((account.scopes or "").split())
    return bool(
        scopes.intersection(
            {
                "https://www.googleapis.com/auth/gmail.compose",
                "https://www.googleapis.com/auth/gmail.modify",
                "https://mail.google.com/",
            }
        )
    )


async def _load_authorized_reply_and_account(
    db: AsyncSession, reply_id: str, current_user: User
) -> tuple[SuggestedReply, EmailMessage, ConnectedAccount]:
    reply = await db.scalar(select(SuggestedReply).where(SuggestedReply.id == reply_id))
    if not reply:
        raise HTTPException(status_code=404, detail="Draft reply not found")

    email_msg = await db.scalar(select(EmailMessage).where(EmailMessage.id == reply.email_id))
    if not email_msg or not email_msg.connected_account_id:
        raise HTTPException(status_code=404, detail="Source email or connected account not found")

    account = await db.scalar(
        select(ConnectedAccount).where(
            ConnectedAccount.id == email_msg.connected_account_id,
            ConnectedAccount.user_id == current_user.id,
        )
    )
    if not account:
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to act on another user's connected mailbox.",
        )
    return reply, email_msg, account


@router.get("")
async def list_replies(
    status: Optional[str] = Query(default=None),
    email_id: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = (
        select(SuggestedReply, EmailMessage, EmailAnalysis)
        .join(EmailMessage, EmailMessage.id == SuggestedReply.email_id)
        .outerjoin(EmailAnalysis, EmailAnalysis.email_id == EmailMessage.id)
        .where(
            EmailMessage.connected_account_id.in_(
                select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id)
            )
        )
        .order_by(desc(SuggestedReply.created_at))
    )
    if status:
        stmt = stmt.where(SuggestedReply.status == status)
    if email_id:
        stmt = stmt.where(SuggestedReply.email_id == email_id)

    rows = (await db.execute(stmt)).all()
    return [
        {
            "id": r.id,
            "email_id": r.email_id,
            "recipients": r.recipients_json,
            "cc": r.cc_json,
            "subject": r.subject,
            "body_text": r.edited_body_text or r.body_text,
            "original_ai_body": r.body_text,
            "provider_draft_id": r.provider_draft_id,
            "status": r.status,
            "sent_at": r.sent_at,
            "original_email": {
                "sender_name": m.sender_name,
                "sender_email": m.sender_email,
                "subject": m.subject,
                "body_text": m.body_text,
                "received_at": m.received_at,
            },
            "analysis": (
                {
                    "primary_category": a.primary_category,
                    "priority": a.priority,
                    "main_purpose": a.main_purpose,
                    "suggested_action": a.suggested_action,
                }
                if a
                else None
            ),
        }
        for r, m, a in rows
    ]


@router.post("/generate")
async def generate_reply_draft(
    payload: ReplyGenerateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    email_msg = await db.scalar(
        select(EmailMessage).where(
            EmailMessage.id == payload.email_id,
            EmailMessage.connected_account_id.in_(
                select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id)
            ),
        )
    )
    if not email_msg:
        raise HTTPException(status_code=404, detail="Email not found")

    analysis = await db.scalar(select(EmailAnalysis).where(EmailAnalysis.email_id == email_msg.id))
    if analysis and analysis.security_status != "clean":
        raise HTTPException(
            status_code=403,
            detail="Cannot generate AI reply for a quarantined spam/phishing email.",
        )

    thread_msgs: list[EmailMessage] = [email_msg]
    if email_msg.thread_id:
        thread_msgs = (
            await db.scalars(
                select(EmailMessage)
                .where(EmailMessage.thread_id == email_msg.thread_id)
                .order_by(EmailMessage.received_at.asc())
            )
        ).all()

    commitments = (
        await db.scalars(
            select(Commitment).where(Commitment.source_email_id == email_msg.id)
        )
    ).all()

    generated = await generate_ai_reply(
        email_msg=email_msg,
        thread_messages=thread_msgs,
        commitments=commitments,
        analysis=analysis,
        tone=payload.tone,
        custom_instructions=payload.custom_instructions,
    )

    existing_pending = await db.scalar(
        select(SuggestedReply).where(
            SuggestedReply.email_id == email_msg.id,
            SuggestedReply.status == "pending_approval",
        )
    )
    if existing_pending:
        existing_pending.subject = generated["subject"]
        existing_pending.body_text = generated["body_text"]
        existing_pending.edited_body_text = generated["body_text"]
        existing_pending.recipients_json = generated["to_recipients"]
        existing_pending.cc_json = generated["cc_recipients"]
        reply = existing_pending
    else:
        reply = SuggestedReply(
            email_id=email_msg.id,
            recipients_json=generated["to_recipients"],
            cc_json=generated["cc_recipients"],
            subject=generated["subject"],
            body_text=generated["body_text"],
            edited_body_text=generated["body_text"],
            status="pending_approval",
        )
        db.add(reply)
        await db.flush()

    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="ai",
            event_type="ai_reply_generated",
            entity_type="suggested_reply",
            entity_id=reply.id,
            summary=f"Generated {payload.tone} AI reply draft for '{email_msg.subject[:60]}'",
        )
    )
    await db.commit()
    await db.refresh(reply)
    return {
        "id": reply.id,
        "email_id": reply.email_id,
        "recipients": reply.recipients_json,
        "cc": reply.cc_json,
        "subject": reply.subject,
        "body_text": reply.edited_body_text or reply.body_text,
        "provider_draft_id": reply.provider_draft_id,
        "status": reply.status,
    }


@router.patch("/{reply_id}")
async def edit_draft_reply(
    reply_id: str,
    payload: ReplyEditRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    reply, _, _ = await _load_authorized_reply_and_account(db, reply_id, current_user)
    if reply.status != "pending_approval":
        raise HTTPException(status_code=400, detail="Only pending drafts can be edited")

    if payload.recipients is not None:
        reply.recipients_json = payload.recipients
    if payload.cc is not None:
        reply.cc_json = payload.cc
    if payload.subject is not None:
        reply.subject = payload.subject
    reply.edited_body_text = payload.body_text

    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="draft_reply_edited",
            entity_type="suggested_reply",
            entity_id=reply.id,
            summary=f"Edited draft reply '{reply.subject[:60]}'",
        )
    )
    await db.commit()
    return {"status": "updated", "id": reply.id}


@router.post("/{reply_id}/save-draft")
async def save_gmail_draft(
    reply_id: str,
    payload: ReplyEditRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    reply, email_msg, account = await _load_authorized_reply_and_account(db, reply_id, current_user)
    if reply.status != "pending_approval":
        raise HTTPException(status_code=400, detail="Only pending drafts can be saved")

    if payload.recipients is not None:
        reply.recipients_json = payload.recipients
    if payload.cc is not None:
        reply.cc_json = payload.cc
    if payload.subject is not None:
        reply.subject = payload.subject
    reply.edited_body_text = payload.body_text

    if account.provider != "google_gmail":
        await db.commit()
        return {"status": "saved_locally", "id": reply.id, "provider_draft_id": reply.provider_draft_id}

    if not _has_gmail_compose_scope(account):
        await db.commit()
        raise HTTPException(
            status_code=403,
            detail="Gmail compose permission is required to save drafts in Gmail. Please reconnect Gmail to grant gmail.compose.",
        )

    thread_conv_id = None
    if email_msg.thread_id:
        thread_obj = await db.scalar(select(EmailThread).where(EmailThread.id == email_msg.thread_id))
        thread_conv_id = thread_obj.conversation_id if thread_obj else None

    access_token, _ = await get_valid_gmail_token(db, account.id)
    gmail = GmailEmailProvider()
    final_body = reply.edited_body_text or reply.body_text
    if reply.provider_draft_id:
        draft_id = await gmail.update_gmail_draft(
            access_token=access_token,
            draft_id=reply.provider_draft_id,
            thread_id=thread_conv_id,
            in_reply_to=email_msg.internet_message_id,
            to_recipients=reply.recipients_json,
            cc_recipients=reply.cc_json,
            subject=reply.subject,
            body_text=final_body,
        )
        event_type = "gmail_draft_updated"
    else:
        draft_id = await gmail.create_gmail_draft(
            access_token=access_token,
            thread_id=thread_conv_id,
            in_reply_to=email_msg.internet_message_id,
            to_recipients=reply.recipients_json,
            cc_recipients=reply.cc_json,
            subject=reply.subject,
            body_text=final_body,
        )
        event_type = "gmail_draft_created"

    reply.provider_draft_id = draft_id
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type=event_type,
            entity_type="suggested_reply",
            entity_id=reply.id,
            summary=f"Saved Gmail draft ({draft_id}) for '{reply.subject[:60]}'",
        )
    )
    await db.commit()
    return {"status": "saved_in_gmail", "id": reply.id, "provider_draft_id": draft_id}


@router.post("/{reply_id}/approve-send")
async def approve_and_send_reply(
    reply_id: str,
    payload: ReplyDecisionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "admin")),
):
    reply, email_msg, account = await _load_authorized_reply_and_account(db, reply_id, current_user)
    if reply.status != "pending_approval":
        raise HTTPException(status_code=400, detail=f"Draft is already {reply.status}")

    analysis = await db.scalar(select(EmailAnalysis).where(EmailAnalysis.email_id == email_msg.id))
    if analysis and analysis.security_status != "clean":
        raise HTTPException(
            status_code=403,
            detail="Cannot send reply to a quarantined spam/phishing email.",
        )

    if account.provider != "google_gmail":
        raise HTTPException(
            status_code=400,
            detail="Reply sending is supported for connected Gmail accounts.",
        )

    if not _has_gmail_compose_scope(account):
        raise HTTPException(
            status_code=403,
            detail="Gmail compose permission is missing. Please reconnect Gmail to authorize gmail.compose before sending.",
        )

    if payload.edited_body_text is not None:
        reply.edited_body_text = payload.edited_body_text
    if payload.subject is not None:
        reply.subject = payload.subject
    if payload.recipients is not None:
        reply.recipients_json = payload.recipients
    if payload.cc is not None:
        reply.cc_json = payload.cc

    final_body = (reply.edited_body_text or reply.body_text).strip()
    if not final_body:
        raise HTTPException(status_code=400, detail="Reply body cannot be empty")
    if not reply.recipients_json:
        raise HTTPException(status_code=400, detail="At least one recipient is required")

    thread_obj = None
    thread_conv_id = None
    if email_msg.thread_id:
        thread_obj = await db.scalar(select(EmailThread).where(EmailThread.id == email_msg.thread_id))
        thread_conv_id = thread_obj.conversation_id if thread_obj else None

    access_token, _ = await get_valid_gmail_token(db, account.id)
    gmail = GmailEmailProvider()
    sent_resp = await gmail.send_gmail_message(
        access_token=access_token,
        thread_id=thread_conv_id,
        in_reply_to=email_msg.internet_message_id,
        to_recipients=reply.recipients_json,
        cc_recipients=reply.cc_json,
        subject=reply.subject,
        body_text=final_body,
        draft_id=reply.provider_draft_id,
    )
    sent_gmail_id = str(sent_resp.get("id", ""))
    if not sent_gmail_id:
        raise HTTPException(status_code=502, detail="Gmail API did not confirm sent message ID")

    now = datetime.now(timezone.utc)
    reply.status = "approved_sent"
    reply.sent_at = now
    reply.provider_draft_id = sent_gmail_id

    # Record outbound EmailMessage & update thread conversation state
    outbound_msg = EmailMessage(
        provider_message_id=sent_gmail_id,
        internet_message_id=f"<{sent_gmail_id}@mail.gmail.com>",
        thread_id=email_msg.thread_id,
        connected_account_id=account.id,
        sender_name=current_user.full_name,
        sender_email=account.account_email,
        to_recipients_json=reply.recipients_json,
        cc_recipients_json=reply.cc_json,
        subject=reply.subject,
        body_preview=final_body[:240],
        body_text=final_body,
        body_hash=hashlib.sha256(final_body.encode("utf-8")).hexdigest(),
        has_attachments=False,
        attachments_metadata_json=[],
        direction="outgoing",
        is_read=True,
        mailbox_folder="Sent",
        categories_json=["SENT"],
        received_at=now,
        processing_status="completed",
    )
    db.add(outbound_msg)
    if thread_obj:
        thread_obj.last_message_at = now
        thread_obj.message_count += 1

    db.add(
        ApprovalRecord(
            approved_by_user_id=current_user.id,
            action_type="send_reply",
            target_id=reply.id,
            decision="approved",
            comment=payload.comment,
            payload_snapshot_json={
                "recipients": reply.recipients_json,
                "cc": reply.cc_json,
                "subject": reply.subject,
                "gmail_message_id": sent_gmail_id,
                "thread_id": thread_conv_id,
            },
        )
    )
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="gmail_reply_sent",
            entity_type="suggested_reply",
            entity_id=reply.id,
            summary=f"Sent approved Gmail reply ({sent_gmail_id}) to {', '.join(reply.recipients_json)}",
            metadata_json={"gmail_message_id": sent_gmail_id, "thread_id": thread_conv_id},
        )
    )
    await db.commit()
    await event_bus.publish("reply_sent", {"owner_user_id": current_user.id, "reply_id": reply.id})
    return {
        "status": "approved_sent",
        "id": reply.id,
        "gmail_message_id": sent_gmail_id,
        "sent_at": reply.sent_at,
    }


@router.get("/{reply_id}/status")
async def get_reply_status(
    reply_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    reply, _, account = await _load_authorized_reply_and_account(db, reply_id, current_user)
    gmail_status = None
    if reply.status == "approved_sent" and reply.provider_draft_id and account.provider == "google_gmail":
        try:
            token, _ = await get_valid_gmail_token(db, account.id)
            gmail_status = await GmailEmailProvider().get_sent_message_status(
                token, reply.provider_draft_id
            )
        except Exception:
            gmail_status = None

    return {
        "id": reply.id,
        "status": reply.status,
        "provider_draft_id": reply.provider_draft_id,
        "sent_at": reply.sent_at,
        "gmail_status": gmail_status,
    }


@router.post("/{reply_id}/reject")
async def reject_draft_reply(
    reply_id: str,
    payload: ReplyDecisionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    reply, _, _ = await _load_authorized_reply_and_account(db, reply_id, current_user)
    if reply.status != "pending_approval":
        raise HTTPException(status_code=400, detail=f"Draft is already {reply.status}")

    reply.status = "rejected"
    db.add(
        ApprovalRecord(
            approved_by_user_id=current_user.id,
            action_type="reject_reply",
            target_id=reply.id,
            decision="rejected",
            comment=payload.comment,
        )
    )
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="draft_reply_rejected",
            entity_type="suggested_reply",
            entity_id=reply.id,
            summary=f"Rejected draft reply '{reply.subject[:60]}'",
        )
    )
    await db.commit()
    await event_bus.publish("reply_rejected", {"owner_user_id": current_user.id, "reply_id": reply.id})
    return {"status": "rejected", "id": reply.id}
