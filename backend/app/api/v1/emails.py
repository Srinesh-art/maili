from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.email import EmailAnalysis, EmailCategory, EmailMessage
from app.models.system import AuditLog
from app.models.user import ConnectedAccount, User
from app.services.event_bus import event_bus

router = APIRouter(prefix="/emails", tags=["Emails & Intelligence"])


class ReadStateUpdate(BaseModel):
    is_read: bool


class CategoryUpdate(BaseModel):
    category: str


class MoveFolderUpdate(BaseModel):
    folder: str


@router.get("")
async def list_emails(
    response: Response,
    priority: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    security_status: Optional[str] = Query(default=None),
    folder: Optional[str] = Query(default=None),
    is_read: Optional[bool] = Query(default=None),
    search: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
    limit: Optional[int] = Query(default=None, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    effective_limit = limit or page_size
    offset = (page - 1) * effective_limit

    stmt = (
        select(EmailMessage, EmailAnalysis)
        .outerjoin(EmailAnalysis, EmailAnalysis.email_id == EmailMessage.id)
    )
    count_stmt = (
        select(func.count(EmailMessage.id))
        .outerjoin(EmailAnalysis, EmailAnalysis.email_id == EmailMessage.id)
    )

    owned_accounts = select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id)
    filters = [EmailMessage.connected_account_id.in_(owned_accounts)]
    if priority:
        filters.append(EmailAnalysis.priority == priority)
    if category:
        filters.append(EmailAnalysis.primary_category == category)
    if security_status:
        filters.append(EmailAnalysis.security_status == security_status)
    if folder:
        if folder.lower() == "sent":
            filters.append(
                or_(EmailMessage.direction == "outgoing", EmailMessage.mailbox_folder == "Sent")
            )
        else:
            filters.append(EmailMessage.mailbox_folder == folder)
    if is_read is not None:
        filters.append(EmailMessage.is_read.is_(is_read))
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                EmailMessage.subject.ilike(pattern),
                EmailMessage.sender_name.ilike(pattern),
                EmailMessage.sender_email.ilike(pattern),
                EmailMessage.body_preview.ilike(pattern),
            )
        )

    for f in filters:
        stmt = stmt.where(f)
        count_stmt = count_stmt.where(f)

    total = (await db.scalar(count_stmt)) or 0
    response.headers["X-Total-Count"] = str(total)

    rows = (
        await db.execute(
            stmt.order_by(desc(EmailMessage.received_at)).offset(offset).limit(effective_limit)
        )
    ).all()

    return [
        {
            "id": msg.id,
            "provider_message_id": msg.provider_message_id,
            "sender_name": msg.sender_name,
            "sender_email": msg.sender_email,
            "subject": msg.subject,
            "body_preview": msg.body_preview,
            "received_at": msg.received_at,
            "is_read": msg.is_read,
            "direction": msg.direction,
            "processing_status": msg.processing_status,
            "mailbox_folder": msg.mailbox_folder,
            "categories": msg.categories_json,
            "has_attachments": msg.has_attachments,
            "attachments": msg.attachments_metadata_json,
            "analysis": (
                {
                    "primary_category": ana.primary_category,
                    "secondary_tags": ana.secondary_tags_json,
                    "organization": ana.organization,
                    "main_purpose": ana.main_purpose,
                    "priority": ana.priority,
                    "priority_reasons": ana.priority_reasons_json,
                    "required_action": ana.required_action,
                    "responsible_person": ana.responsible_person,
                    "deadline": ana.deadline,
                    "reply_required": ana.reply_required,
                    "ceo_decision_required": ana.ceo_decision_required,
                    "escalation_required": ana.escalation_required,
                    "suggested_action": ana.suggested_action,
                    "confidence": ana.confidence,
                    "security_status": ana.security_status,
                    "security_reasons": ana.security_reasons_json,
                }
                if ana
                else None
            ),
        }
        for msg, ana in rows
    ]


@router.get("/{email_id}")
async def get_email_detail(
    email_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    msg = await db.scalar(select(EmailMessage).where(EmailMessage.id == email_id, EmailMessage.connected_account_id.in_(select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id))))
    if not msg:
        raise HTTPException(status_code=404, detail="Email not found")
    analysis = await db.scalar(select(EmailAnalysis).where(EmailAnalysis.email_id == msg.id))
    thread_msgs = []
    if msg.thread_id:
        thread_msgs = (
            await db.scalars(
                select(EmailMessage)
                .where(EmailMessage.thread_id == msg.thread_id, EmailMessage.connected_account_id.in_(select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id)))
                .order_by(EmailMessage.received_at.asc())
            )
        ).all()

    return {
        "id": msg.id,
        "provider_message_id": msg.provider_message_id,
        "sender_name": msg.sender_name,
        "sender_email": msg.sender_email,
        "to_recipients": msg.to_recipients_json,
        "cc_recipients": msg.cc_recipients_json,
        "subject": msg.subject,
        "body_text": msg.body_text,
        "received_at": msg.received_at,
        "is_read": msg.is_read,
        "direction": msg.direction,
        "attachments": msg.attachments_metadata_json,
        "mailbox_folder": msg.mailbox_folder,
        "categories": msg.categories_json,
        "thread": [
            {
                "id": tm.id,
                "sender_name": tm.sender_name,
                "sender_email": tm.sender_email,
                "subject": tm.subject,
                "body_text": tm.body_text,
                "received_at": tm.received_at,
                "direction": tm.direction,
            }
            for tm in thread_msgs
        ],
        "analysis": (
            {
                "primary_category": analysis.primary_category,
                "secondary_tags": analysis.secondary_tags_json,
                "organization": analysis.organization,
                "main_purpose": analysis.main_purpose,
                "important_information": analysis.important_information_json,
                "required_action": analysis.required_action,
                "responsible_person": analysis.responsible_person,
                "deadline": analysis.deadline,
                "priority": analysis.priority,
                "priority_reasons": analysis.priority_reasons_json,
                "reply_required": analysis.reply_required,
                "ceo_decision_required": analysis.ceo_decision_required,
                "escalation_required": analysis.escalation_required,
                "suggested_action": analysis.suggested_action,
                "confidence": analysis.confidence,
                "security_status": analysis.security_status,
                "security_reasons": analysis.security_reasons_json,
                "confirmed_facts": analysis.confirmed_facts_json,
                "inferred_info": analysis.inferred_info_json,
                "ai_recommendations": analysis.ai_recommendations_json,
            }
            if analysis
            else None
        ),
    }


@router.patch("/{email_id}/read")
async def update_email_read_state(
    email_id: str,
    payload: ReadStateUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    msg = await db.scalar(select(EmailMessage).where(EmailMessage.id == email_id, EmailMessage.connected_account_id.in_(select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id))))
    if not msg:
        raise HTTPException(status_code=404, detail="Email not found")
    msg.is_read = payload.is_read
    await db.commit()
    await event_bus.publish("email_updated", {"owner_user_id": current_user.id, "entity_id": msg.id})
    return {"id": msg.id, "is_read": msg.is_read}


@router.patch("/{email_id}/category")
async def update_email_category(
    email_id: str,
    payload: CategoryUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    msg = await db.scalar(select(EmailMessage).where(EmailMessage.id == email_id, EmailMessage.connected_account_id.in_(select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id))))
    if not msg:
        raise HTTPException(status_code=404, detail="Email not found")
    cat = await db.scalar(select(EmailCategory).where(EmailCategory.name == payload.category))
    local_category = cat.name if cat else payload.category
    msg.categories_json = [local_category]

    analysis = await db.scalar(select(EmailAnalysis).where(EmailAnalysis.email_id == msg.id))
    if analysis and cat:
        analysis.primary_category = cat.name
        analysis.category_id = cat.id

    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="email_category_updated",
            entity_type="email_message",
            entity_id=msg.id,
            summary=f"Updated local category to '{payload.category}'",
        )
    )
    await db.commit()
    await event_bus.publish("email_updated", {"owner_user_id": current_user.id, "entity_id": msg.id})
    return {"id": msg.id, "categories": msg.categories_json}


@router.patch("/{email_id}/move")
async def move_email_folder(
    email_id: str,
    payload: MoveFolderUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    msg = await db.scalar(select(EmailMessage).where(EmailMessage.id == email_id, EmailMessage.connected_account_id.in_(select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id))))
    if not msg:
        raise HTTPException(status_code=404, detail="Email not found")

    # This is a local view label only. Gmail remains read-only.
    moved = payload.folder
    msg.mailbox_folder = moved

    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="email_folder_moved",
            entity_type="email_message",
            entity_id=msg.id,
            summary=f"Moved email to folder '{moved}'",
        )
    )
    await db.commit()
    await event_bus.publish("email_updated", {"owner_user_id": current_user.id, "entity_id": msg.id})
    return {"id": msg.id, "mailbox_folder": msg.mailbox_folder}
