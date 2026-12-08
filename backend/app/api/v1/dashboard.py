from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_roles
from app.core.config import get_settings
from app.core.security import decode_stream_token
from app.db.session import get_db
from app.models.calendar import Meeting
from app.models.email import EmailAnalysis, EmailMessage
from app.models.system import AuditLog
from app.models.user import ConnectedAccount, User
from app.models.work import Commitment
from app.models.workflow import NotificationRecord, SuggestedReply
from app.services.event_bus import event_bus

router = APIRouter(tags=["Executive Dashboard & Events"])


@router.get("/dashboard/overview")
async def get_dashboard_overview(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    week_ahead = now + timedelta(days=7)
    owned_accounts = select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id)
    owned_email_ids = select(EmailMessage.id).where(EmailMessage.connected_account_id.in_(owned_accounts))

    total_emails = await db.scalar(select(func.count(EmailMessage.id)).where(EmailMessage.connected_account_id.in_(owned_accounts))) or 0
    critical_emails = (
        await db.scalar(
            select(func.count(EmailAnalysis.id)).where(
                EmailAnalysis.email_id.in_(owned_email_ids),
                EmailAnalysis.priority == "critical",
                EmailAnalysis.security_status == "clean",
            )
        )
        or 0
    )
    high_emails = (
        await db.scalar(
            select(func.count(EmailAnalysis.id)).where(
                EmailAnalysis.email_id.in_(owned_email_ids),
                EmailAnalysis.priority == "high",
                EmailAnalysis.security_status == "clean",
            )
        )
        or 0
    )
    pending_replies = (
        await db.scalar(
            select(func.count(SuggestedReply.id)).join(EmailMessage, EmailMessage.id == SuggestedReply.email_id).where(EmailMessage.connected_account_id.in_(owned_accounts), SuggestedReply.status == "pending_approval")
        )
        or 0
    )
    pending_decisions = (
        await db.scalar(
            select(func.count(EmailAnalysis.id)).where(
                EmailAnalysis.email_id.in_(owned_email_ids),
                EmailAnalysis.ceo_decision_required.is_(True),
                EmailAnalysis.security_status == "clean",
            )
        )
        or 0
    )
    upcoming_deadlines = (
        await db.scalar(
            select(func.count(Commitment.id)).where(
                Commitment.owner_user_id == current_user.id,
                Commitment.status.notin_(["Completed", "Cancelled"]),
                Commitment.deadline.is_not(None),
                Commitment.deadline >= now,
                Commitment.deadline <= week_ahead,
            )
        )
        or 0
    )
    overdue_commitments = (
        await db.scalar(
            select(func.count(Commitment.id)).where(
                Commitment.owner_user_id == current_user.id,
                Commitment.status.notin_(["Completed", "Cancelled"]),
                Commitment.deadline.is_not(None),
                Commitment.deadline < now,
            )
        )
        or 0
    )
    quarantined_threats = (
        await db.scalar(
            select(func.count(EmailAnalysis.id)).where(EmailAnalysis.email_id.in_(owned_email_ids), EmailAnalysis.security_status != "clean")
        )
        or 0
    )

    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    emails_received_today = (
        await db.scalar(
            select(func.count(EmailMessage.id)).where(EmailMessage.connected_account_id.in_(owned_accounts), EmailMessage.received_at >= today_start)
        )
        or 0
    )
    emails_requiring_action = (
        await db.scalar(
            select(func.count(EmailAnalysis.id)).where(
                EmailAnalysis.email_id.in_(owned_email_ids),
                EmailAnalysis.required_action.is_not(None),
                EmailAnalysis.security_status == "clean",
            )
        )
        or 0
    )
    meetings_identified = (
        await db.scalar(select(func.count(Meeting.id)).where(Meeting.owner_user_id == current_user.id)) or 0
    )

    cat_rows = (
        await db.execute(
            select(EmailAnalysis.primary_category, func.count(EmailAnalysis.id)).where(EmailAnalysis.email_id.in_(owned_email_ids)).group_by(
                EmailAnalysis.primary_category
            )
        )
    ).all()
    prio_rows = (
        await db.execute(
            select(EmailAnalysis.priority, func.count(EmailAnalysis.id)).where(EmailAnalysis.email_id.in_(owned_email_ids)).group_by(
                EmailAnalysis.priority
            )
        )
    ).all()

    settings = get_settings()
    return {
        "total_emails_processed": total_emails,
        "emails_received_today": emails_received_today,
        "emails_requiring_action": emails_requiring_action,
        "critical_emails": critical_emails,
        "high_priority_emails": high_emails,
        "pending_replies": pending_replies,
        "pending_approvals": pending_replies,
        "pending_decisions": pending_decisions,
        "upcoming_deadlines": upcoming_deadlines,
        "overdue_commitments": overdue_commitments,
        "quarantined_threats": quarantined_threats,
        "meetings_identified": meetings_identified,
        "category_distribution": {row[0]: row[1] for row in cat_rows},
        "priority_distribution": {row[0]: row[1] for row in prio_rows},
        "mailbox_label": "CONNECTED GMAIL MAILBOX",
    }


@router.get("/dashboard/daily-report")
async def get_daily_executive_report(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    owned_accounts = select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id)
    owned_email_ids = select(EmailMessage.id).where(EmailMessage.connected_account_id.in_(owned_accounts))

    important_rows = (
        await db.execute(
            select(EmailMessage, EmailAnalysis)
            .join(EmailAnalysis, EmailAnalysis.email_id == EmailMessage.id)
            .where(
                EmailMessage.connected_account_id.in_(owned_accounts),
                EmailAnalysis.security_status == "clean",
                EmailAnalysis.priority.in_(["critical", "high"]),
            )
            .order_by(desc(EmailMessage.received_at))
            .limit(10)
        )
    ).all()

    pending_replies_rows = (
        await db.execute(
            select(SuggestedReply, EmailMessage)
            .join(EmailMessage, EmailMessage.id == SuggestedReply.email_id)
            .where(EmailMessage.connected_account_id.in_(owned_accounts), SuggestedReply.status == "pending_approval")
            .order_by(desc(SuggestedReply.created_at))
        )
    ).all()

    decision_rows = (
        await db.execute(
            select(EmailMessage, EmailAnalysis)
            .join(EmailAnalysis, EmailAnalysis.email_id == EmailMessage.id)
            .where(
                EmailAnalysis.email_id.in_(owned_email_ids),
                EmailAnalysis.ceo_decision_required.is_(True),
                EmailAnalysis.security_status == "clean",
            )
            .order_by(desc(EmailMessage.received_at))
        )
    ).all()

    commitments = (
        await db.scalars(
            select(Commitment)
            .where(Commitment.owner_user_id == current_user.id, Commitment.status.notin_(["Completed", "Cancelled"]))
            .order_by(Commitment.deadline.asc().nulls_last())
        )
    ).all()

    meetings = (
        await db.scalars(
            select(Meeting)
            .where(Meeting.owner_user_id == current_user.id, Meeting.status.in_(["proposed", "alternative_suggested", "confirmed"]))
            .order_by(desc(Meeting.created_at))
        )
    ).all()

    return {
        "generated_at": now.isoformat(),
        "important_emails": [
            {
                "id": m.id,
                "sender": f"{m.sender_name} <{m.sender_email}>",
                "organization": a.organization,
                "subject": m.subject,
                "priority": a.priority,
                "category": a.primary_category,
                "suggested_action": a.suggested_action,
            }
            for m, a in important_rows
        ],
        "pending_replies": [
            {
                "reply_id": r.id,
                "email_id": m.id,
                "to": r.recipients_json,
                "subject": r.subject,
            }
            for r, m in pending_replies_rows
        ],
        "decisions_required": [
            {
                "email_id": m.id,
                "subject": m.subject,
                "organization": a.organization,
                "required_action": a.required_action,
                "priority": a.priority,
            }
            for m, a in decision_rows
        ],
        "deadlines": [
            {
                "id": c.id,
                "title": c.title,
                "responsible_person": c.responsible_person,
                "deadline": c.deadline.isoformat() if c.deadline else None,
                "priority": c.priority,
                "status": c.status,
            }
            for c in commitments
            if c.deadline is not None
        ],
        "meeting_requests": [
            {
                "id": mt.id,
                "title": mt.title,
                "organizer_email": mt.organizer_email,
                "proposed_start": mt.proposed_start.isoformat() if mt.proposed_start else None,
                "has_conflict": mt.has_conflict,
                "status": mt.status,
            }
            for mt in meetings
        ],
        "follow_ups": [
            {
                "id": c.id,
                "title": c.title,
                "related_organization": c.related_organization,
                "status": c.status,
            }
            for c in commitments
        ],
        "suggested_ceo_actions": [
            a.suggested_action
            for _, a in important_rows
            if a.suggested_action
        ],
    }


@router.get("/alerts")
async def list_alerts(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    alerts = (
        await db.scalars(
            select(NotificationRecord).join(EmailMessage, EmailMessage.id == NotificationRecord.email_id).where(EmailMessage.connected_account_id.in_(select(ConnectedAccount.id).where(ConnectedAccount.user_id == current_user.id))).order_by(desc(NotificationRecord.created_at)).limit(50)
        )
    ).all()
    return [
        {
            "id": a.id,
            "email_id": a.email_id,
            "priority": a.priority,
            "title": a.title,
            "summary": a.summary,
            "channel": a.channel,
            "sent_at": a.sent_at,
        }
        for a in alerts
    ]


@router.get("/audit-logs")
async def list_audit_logs(
    limit: int = Query(default=100, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    logs = (
        await db.scalars(select(AuditLog).order_by(desc(AuditLog.created_at)).limit(limit))
    ).all()
    return [
        {
            "id": log.id,
            "actor_type": log.actor_type,
            "event_type": log.event_type,
            "entity_type": log.entity_type,
            "entity_id": log.entity_id,
            "summary": log.summary,
            "metadata": log.metadata_json,
            "created_at": log.created_at,
        }
        for log in logs
    ]


@router.get("/events/stream")
async def sse_event_stream(
    stream_token: Optional[str] = Query(default=None),
    aicraise_sse_token: Optional[str] = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
):
    token = aicraise_sse_token or stream_token
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="SSE stream authentication required",
        )
    try:
        payload = decode_stream_token(token)
        user_id = payload.get("sub")
        role = payload.get("role")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired stream token",
        ) from exc

    if role not in ("ceo", "executive_assistant", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient role for executive event stream",
        )

    user = await db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    if not user or user.role not in ("ceo", "executive_assistant", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User not authorized for executive event stream",
        )

    return StreamingResponse(
        event_bus.subscribe(user_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
