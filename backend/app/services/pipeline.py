import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional

from dateutil import parser as date_parser
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import AsyncSessionLocal
from app.models.calendar import Meeting
from app.models.email import EmailAnalysis, EmailCategory, EmailMessage, EmailThread
from app.models.system import AuditLog, ProcessingJob
from app.models.user import ConnectedAccount
from app.models.work import Commitment, Task
from app.models.workflow import NotificationRecord, SuggestedReply
from app.services.ai.provider import get_ai_provider
from app.services.calendar.factory import get_calendar_provider
from app.services.calendar.scheduling import check_availability_and_suggest
from app.services.calendar.token_manager import get_valid_google_token
from app.services.event_bus import event_bus
from app.services.gmail.token_manager import get_valid_gmail_token
from app.services.email.factory import get_email_provider_for_account

logger = get_logger(__name__)


def _parse_iso_optional(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    try:
        dt = date_parser.isoparse(val)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


async def process_email_by_provider_id(
    provider_message_id: str,
    job_id: Optional[str] = None,
    db_override: Optional[AsyncSession] = None,
    connected_account_id: Optional[str] = None,
) -> Optional[str]:
    """
    Core background worker pipeline:
    Provider retrieval -> Thread retrieval -> AI Analysis -> DB persistence ->
    Security gate -> Commitments -> Organization -> Calendar Intelligence ->
    Draft Creation -> Alerts -> SSE Dashboard Broadcast.
    """
    if db_override is not None:
        return await _run_pipeline(db_override, provider_message_id, job_id, connected_account_id)

    async with AsyncSessionLocal() as db:
        return await _run_pipeline(db, provider_message_id, job_id, connected_account_id)


async def _run_pipeline(
    db: AsyncSession,
    provider_message_id: str,
    job_id: Optional[str],
    connected_account_id: Optional[str] = None,
) -> Optional[str]:
    settings = get_settings()
    job = None
    if job_id:
        job = await db.scalar(select(ProcessingJob).where(ProcessingJob.id == job_id))
    if not job:
        job = await db.scalar(
            select(ProcessingJob).where(ProcessingJob.provider_message_id == provider_message_id)
        )
    if job:
        if job.status == "completed":
            logger.info("skipping_already_completed_job", provider_message_id=provider_message_id)
            return None
        if not connected_account_id and job.idempotency_key.startswith("gmail:"):
            parts = job.idempotency_key.split(":", 2)
            if len(parts) == 3:
                connected_account_id = parts[1]
        job.status = "running"
        job.attempts += 1
        job.started_at = datetime.now(timezone.utc)
        await db.commit()

    try:
        target_account: Optional[ConnectedAccount] = None
        if connected_account_id:
            target_account = await db.scalar(
                select(ConnectedAccount).where(ConnectedAccount.id == connected_account_id)
            )

        owner_user_id = target_account.user_id if target_account else None
        if not target_account or target_account.provider != "google_gmail":
            raise RuntimeError("Email processing is restricted to connected Gmail accounts")
        gmail_token, gmail_account = await get_valid_gmail_token(db, target_account.id)
        gmail_provider = get_email_provider_for_account(target_account)

        # 1. Retrieve complete email & conversation thread
        gm = await gmail_provider.get_message(gmail_token, provider_message_id)
        thread_msgs = await gmail_provider.get_conversation_messages(gmail_token, gm.conversation_id)
        if not thread_msgs:
            thread_msgs = [gm]

        # 2. Upsert EmailThread
        thread = await db.scalar(
            select(EmailThread).where(EmailThread.conversation_id == gm.conversation_id)
        )
        participants = sorted(
            {gm.sender_email, *gm.to_recipients, *gm.cc_recipients} - {""}
        )
        if not thread:
            thread = EmailThread(
                conversation_id=gm.conversation_id,
                subject=gm.subject,
                participants_json=participants,
                last_message_at=gm.received_at,
                message_count=len(thread_msgs),
            )
            db.add(thread)
            await db.flush()
        else:
            candidates = [
                (m.received_at.replace(tzinfo=timezone.utc) if m.received_at.tzinfo is None else m.received_at)
                for m in thread_msgs
            ]
            if thread.last_message_at:
                candidates.append(
                    thread.last_message_at.replace(tzinfo=timezone.utc)
                    if thread.last_message_at.tzinfo is None
                    else thread.last_message_at
                )
            thread.last_message_at = max(candidates)
            thread.message_count = max(thread.message_count, len(thread_msgs))

        # 3. Upsert EmailMessage
        body_hash = hashlib.sha256(gm.body_text.encode("utf-8", errors="ignore")).hexdigest()
        email_rec = await db.scalar(
            select(EmailMessage).where(EmailMessage.provider_message_id == gm.provider_message_id)
        )
        if not email_rec:
            email_rec = EmailMessage(
                provider_message_id=gm.provider_message_id,
                internet_message_id=gm.internet_message_id,
                thread_id=thread.id,
                connected_account_id=gmail_account.id if gmail_account else None,
                sender_name=gm.sender_name,
                sender_email=gm.sender_email,
                to_recipients_json=gm.to_recipients,
                cc_recipients_json=gm.cc_recipients,
                subject=gm.subject,
                body_preview=gm.body_preview,
                body_text=gm.body_text,
                body_hash=body_hash,
                has_attachments=bool(gm.attachments),
                attachments_metadata_json=[
                    {
                        "name": a.name,
                        "content_type": a.content_type,
                        "size": a.size,
                        "is_inline": a.is_inline,
                    }
                    for a in gm.attachments
                ],
                direction=gm.direction,
                is_read=gm.is_read,
                mailbox_folder=gm.mailbox_folder,
                categories_json=gm.categories,
                received_at=gm.received_at,
                processing_status="processing",
            )
            db.add(email_rec)
            await db.flush()

        # Prevent outbound email processing loops
        ceo_addresses = {settings.initial_ceo_email.lower()}
        if gmail_account and gmail_account.account_email:
            ceo_addresses.add(gmail_account.account_email.lower())
        is_outbound = gm.direction == "outgoing" or gm.sender_email.lower() in ceo_addresses
        if is_outbound:
            email_rec.direction = "outgoing"
            email_rec.processing_status = "completed"
            if job:
                job.status = "completed"
                job.completed_at = datetime.now(timezone.utc)
            db.add(
                AuditLog(
                    actor_type="system",
                    event_type="outbound_email_skipped_loop_guard",
                    entity_type="email_message",
                    entity_id=email_rec.id,
                    summary=f"Recorded outbound message '{gm.subject[:80]}' without triggering incoming reply/alert loop",
                )
            )
            await db.commit()
            return email_rec.id

        # 4. Run AI Executive Intelligence
        ai_provider = get_ai_provider()
        structured = await ai_provider.analyze_email(gm, thread_msgs)

        cat_rec = await db.scalar(
            select(EmailCategory).where(EmailCategory.name == structured.category)
        )

        existing_analysis = await db.scalar(
            select(EmailAnalysis).where(EmailAnalysis.email_id == email_rec.id)
        )
        if not existing_analysis:
            analysis = EmailAnalysis(
                email_id=email_rec.id,
                category_id=cat_rec.id if cat_rec else None,
                primary_category=structured.category,
                secondary_tags_json=structured.secondary_tags,
                organization=structured.organization,
                main_purpose=structured.main_purpose,
                important_information_json=structured.important_information,
                required_action=structured.required_action,
                responsible_person=structured.responsible_person,
                deadline=_parse_iso_optional(structured.deadline),
                priority=structured.priority,
                priority_reasons_json=structured.priority_reasons,
                reply_required=structured.reply_required,
                ceo_decision_required=structured.ceo_decision_required,
                escalation_required=structured.escalation_required,
                suggested_action=structured.suggested_action,
                confidence=structured.confidence,
                security_status=structured.security_status,
                security_reasons_json=structured.security_reasons,
                confirmed_facts_json=structured.confirmed_facts,
                inferred_info_json=structured.inferred_info,
                ai_recommendations_json=structured.ai_recommendations,
                raw_structured_json=structured.model_dump(),
                model_provider=ai_provider.provider_name,
                model_name=ai_provider.model_name,
            )
            db.add(analysis)
        else:
            analysis = existing_analysis

        # 5. Security Gate: Suspicious/Spam/Phishing never triggers business actions
        if structured.security_status != "clean":
            email_rec.processing_status = "skipped_spam"
            db.add(
                AuditLog(
                    actor_type="ai",
                    event_type="security_threat_quarantined",
                    entity_type="email_message",
                    entity_id=email_rec.id,
                    summary=f"Quarantined {structured.security_status} email from {gm.sender_email}",
                    metadata_json={
                        "security_status": structured.security_status,
                        "reasons": structured.security_reasons,
                    },
                )
            )
            if job:
                job.status = "completed"
                job.completed_at = datetime.now(timezone.utc)
            await db.commit()
            await event_bus.publish(
                "email_quarantined",
                {
                    "owner_user_id": owner_user_id,
                    "entity_id": email_rec.id,
                    "security_status": structured.security_status,
                },
            )
            return email_rec.id

        # 6. Commitment & Task Extraction
        for c in structured.extracted_commitments:
            commitment = Commitment(
                owner_user_id=owner_user_id,
                source_email_id=email_rec.id,
                title=c.title[:300],
                description=c.description,
                responsible_person=c.responsible_person,
                related_organization=c.related_organization or structured.organization,
                deadline=_parse_iso_optional(c.deadline),
                priority=c.priority,
                status="Pending",
            )
            db.add(commitment)
            await db.flush()
            db.add(
                Task(
                    owner_user_id=owner_user_id,
                    commitment_id=commitment.id,
                    source_email_id=email_rec.id,
                    title=c.title[:300],
                    description=c.description,
                    assignee=c.responsible_person,
                    priority=c.priority,
                    status="open",
                    due_at=commitment.deadline,
                )
            )

        # Gmail is connected with gmail.readonly. Mailbox labels, folders and read state
        # are never mutated; categories remain internal AI classifications only.
        if cat_rec:
            email_rec.categories_json = [cat_rec.name]

        # 8. Google Calendar Intelligence for Meeting Requests
        alt_slots: list[dict] = []
        has_conflict = False
        if structured.meeting_request.is_meeting_request:
            proposed_dt = _parse_iso_optional(structured.meeting_request.proposed_start_iso) or (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).replace(hour=10, minute=0, second=0, microsecond=0)
            duration = structured.meeting_request.duration_minutes or 30
            tz_name = structured.meeting_request.timezone or "Asia/Kolkata"
            try:
                cal_provider = get_calendar_provider()
                g_token, _ = await get_valid_google_token(db, user_id=owner_user_id)
                has_conflict, conflicts, alt_slots = await check_availability_and_suggest(
                    cal_provider, g_token, proposed_dt, duration, tz_name
                )
            except Exception as calendar_exc:
                has_conflict, conflicts, alt_slots = False, [], []
                logger.warning("google_calendar_unavailable_meeting_saved_without_conflict_check", error=str(calendar_exc))
            meeting_rec = Meeting(
                owner_user_id=owner_user_id,
                source_email_id=email_rec.id,
                title=structured.meeting_request.title or f"Meeting: {gm.subject[:120]}",
                organizer_email=gm.sender_email,
                attendees_json=structured.meeting_request.attendees or [gm.sender_email],
                proposed_start=proposed_dt,
                proposed_end=proposed_dt + timedelta(minutes=duration),
                duration_minutes=duration,
                timezone=tz_name,
                has_conflict=has_conflict,
                conflicts_json=conflicts,
                alternative_slots_json=alt_slots,
                status="alternative_suggested" if has_conflict else "proposed",
            )
            db.add(meeting_rec)

        # 9. Store suggested reply locally; Gmail readonly cannot create mailbox drafts.
        if structured.reply_required and structured.suggested_reply:
            draft_body = structured.suggested_reply.body_text
            if has_conflict and alt_slots:
                slot_lines = "\n".join(
                    f"- {s['start']} ({s['timezone']})" for s in alt_slots
                )
                draft_body += (
                    "\n\nRegarding the proposed meeting time, there is a scheduling conflict on my calendar. "
                    f"Would any of these alternative slots work for you?\n{slot_lines}"
                )

            to_list = structured.suggested_reply.to_recipients or [gm.sender_email]
            cc_list = structured.suggested_reply.cc_recipients or []
            draft_id = None
            db.add(
                SuggestedReply(
                    email_id=email_rec.id,
                    recipients_json=to_list,
                    cc_json=cc_list,
                    subject=structured.suggested_reply.subject,
                    body_text=draft_body,
                    provider_draft_id=draft_id,
                    status="pending_approval",
                )
            )
            db.add(
                AuditLog(
                    actor_type="ai",
                    event_type="draft_reply_created",
                    entity_type="email_message",
                    entity_id=email_rec.id,
                    summary=f"Stored suggested reply locally for review; sending is disabled ({draft_id})",
                    metadata_json={"draft_id": draft_id, "recipients": to_list},
                )
            )

        # 10. Urgent Email Alerts (CRITICAL / HIGH) with deduplication
        if structured.priority in ("critical", "high"):
            dedup_key = f"alert:{email_rec.id}:{structured.priority}"
            existing_notif = await db.scalar(
                select(NotificationRecord).where(NotificationRecord.dedup_key == dedup_key)
            )
            if not existing_notif:
                reason = "; ".join(structured.priority_reasons) or structured.main_purpose
                notif = NotificationRecord(
                    email_id=email_rec.id,
                    dedup_key=dedup_key,
                    channel="dashboard",
                    priority=structured.priority,
                    title=f"[{structured.priority.upper()}] {gm.subject[:200]}",
                    summary=(
                        f"Sender: {structured.sender}\n"
                        f"Organization: {structured.organization or 'External'}\n"
                        f"Reason: {reason}\n"
                        f"Required Action: {structured.required_action or 'Review required'}"
                    ),
                    delivery_status="dashboard_only",
                    sent_at=datetime.now(timezone.utc),
                )
                db.add(notif)
                await db.flush()

        email_rec.processing_status = "completed"
        if job:
            job.status = "completed"
            job.completed_at = datetime.now(timezone.utc)

        db.add(
            AuditLog(
                actor_type="ai",
                event_type="email_processed",
                entity_type="email_message",
                entity_id=email_rec.id,
                summary=f"Processed email '{gm.subject[:80]}' -> {structured.category} ({structured.priority})",
                metadata_json={
                    "category": structured.category,
                    "priority": structured.priority,
                    "confidence": structured.confidence,
                },
            )
        )
        await db.commit()

        # 11. Real-time SSE broadcast (minimal non-confidential metadata only)
        await event_bus.publish(
            "email_processed",
            {
                "owner_user_id": owner_user_id,
                "entity_id": email_rec.id,
                "priority": structured.priority,
            },
        )
        return email_rec.id

    except Exception as exc:
        logger.error("pipeline_processing_failed", provider_message_id=provider_message_id, error=str(exc))
        if job:
            job.status = "failed"
            job.last_error = str(exc)
            await db.commit()
        raise
