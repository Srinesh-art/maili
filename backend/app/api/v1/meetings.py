from datetime import datetime, timedelta, timezone
from typing import Optional

from dateutil import parser as date_parser
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.calendar import CalendarEvent, Meeting
from app.models.system import AuditLog
from app.models.user import User
from app.models.workflow import ApprovalRecord
from app.services.calendar.factory import get_calendar_provider
from app.services.calendar.token_manager import get_valid_google_token
from app.services.event_bus import event_bus

router = APIRouter(prefix="/meetings", tags=["Meetings & Google Calendar"])


class ConfirmMeetingRequest(BaseModel):
    selected_start_iso: Optional[str] = None
    comment: Optional[str] = None


@router.get("")
async def list_meetings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    meetings = (await db.scalars(select(Meeting).where(Meeting.owner_user_id == current_user.id).order_by(desc(Meeting.created_at)))).all()
    events = (await db.scalars(select(CalendarEvent).join(Meeting, CalendarEvent.meeting_id == Meeting.id).where(Meeting.owner_user_id == current_user.id))).all()
    event_by_meeting = {e.meeting_id: e for e in events if e.meeting_id}
    return [
        {
            "id": m.id,
            "source_email_id": m.source_email_id,
            "title": m.title,
            "organizer_email": m.organizer_email,
            "attendees": m.attendees_json,
            "proposed_start": m.proposed_start,
            "proposed_end": m.proposed_end,
            "duration_minutes": m.duration_minutes,
            "timezone": m.timezone,
            "has_conflict": m.has_conflict,
            "conflicts": m.conflicts_json,
            "alternative_slots": m.alternative_slots_json,
            "status": m.status,
            "calendar_event": (
                {
                    "id": event_by_meeting[m.id].id,
                    "google_event_id": event_by_meeting[m.id].google_event_id,
                    "html_link": event_by_meeting[m.id].html_link,
                }
                if m.id in event_by_meeting
                else None
            ),
        }
        for m in meetings
    ]


@router.post("/{meeting_id}/confirm-and-create")
async def confirm_and_create_calendar_event(
    meeting_id: str,
    payload: ConfirmMeetingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    meeting = await db.scalar(select(Meeting).where(Meeting.id == meeting_id, Meeting.owner_user_id == current_user.id))
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting.status == "event_created":
        raise HTTPException(status_code=400, detail="Calendar event already created for this meeting")

    start_dt = (
        date_parser.isoparse(payload.selected_start_iso)
        if payload.selected_start_iso
        else meeting.proposed_start
    )
    if not start_dt:
        raise HTTPException(status_code=400, detail="No start time provided for calendar event")
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    end_dt = start_dt + timedelta(minutes=meeting.duration_minutes)

    cal_provider = get_calendar_provider()
    g_token, _ = await get_valid_google_token(db, user_id=current_user.id)
    created = await cal_provider.create_event(
        access_token=g_token,
        summary=meeting.title,
        description=f"Scheduled via AIC RAISE Executive Intelligence. Organizer: {meeting.organizer_email}",
        start_time=start_dt,
        end_time=end_dt,
        attendees=meeting.attendees_json,
        timezone_str=meeting.timezone,
    )

    cal_event = CalendarEvent(
        meeting_id=meeting.id,
        google_event_id=created.google_event_id,
        summary=created.summary,
        start_time=created.start_time,
        end_time=created.end_time,
        attendees_json=created.attendees,
        html_link=created.html_link,
        status="confirmed",
    )
    db.add(cal_event)
    meeting.status = "event_created"
    meeting.proposed_start = start_dt
    meeting.proposed_end = end_dt

    db.add(
        ApprovalRecord(
            approved_by_user_id=current_user.id,
            action_type="create_calendar_event",
            target_id=meeting.id,
            decision="approved",
            comment=payload.comment,
            payload_snapshot_json={"start": start_dt.isoformat(), "end": end_dt.isoformat()},
        )
    )
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="calendar_event_created",
            entity_type="meeting",
            entity_id=meeting.id,
            summary=f"CEO authorized Google Calendar event '{meeting.title}' ({created.google_event_id})",
        )
    )
    await db.commit()
    await event_bus.publish("meeting_updated", {"owner_user_id": current_user.id, "meeting_id": meeting.id, "status": meeting.status})
    return {
        "status": "event_created",
        "google_event_id": created.google_event_id,
        "html_link": created.html_link,
    }
