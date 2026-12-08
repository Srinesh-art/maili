import uuid
from datetime import datetime, timedelta, timezone

from app.services.calendar.base import BusySlot, CreatedCalendarEvent


class MockGoogleCalendarProvider:
    """Simulated Google Calendar provider for local development & testing."""

    def __init__(self) -> None:
        now = datetime.now(timezone.utc)
        # Seed a busy slot tomorrow at 10:00 AM UTC / 10:00 AM IST-aligned so conflict detection is testable
        tomorrow = (now + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
        self._events: list[BusySlot] = [
            BusySlot(
                start=tomorrow.replace(hour=4, minute=30),  # 10:00 AM IST
                end=tomorrow.replace(hour=5, minute=30),    # 11:00 AM IST
                summary="AIC RAISE Board Review (Mock)",
                event_id="mock-gcal-001",
            ),
            BusySlot(
                start=tomorrow.replace(hour=10, minute=0),
                end=tomorrow.replace(hour=11, minute=0),
                summary="Mentor Sync (Mock)",
                event_id="mock-gcal-002",
            ),
        ]

    async def list_events(
        self, access_token: str, time_min: datetime, time_max: datetime
    ) -> list[BusySlot]:
        return [
            e
            for e in self._events
            if e.end > time_min and e.start < time_max
        ]

    async def create_event(
        self,
        access_token: str,
        summary: str,
        description: str,
        start_time: datetime,
        end_time: datetime,
        attendees: list[str],
        timezone_str: str = "Asia/Kolkata",
    ) -> CreatedCalendarEvent:
        event_id = f"mock-gcal-{uuid.uuid4().hex[:10]}"
        self._events.append(
            BusySlot(start=start_time, end=end_time, summary=summary, event_id=event_id)
        )
        return CreatedCalendarEvent(
            google_event_id=event_id,
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            html_link=f"https://calendar.google.com/mock-event/{event_id}",
            attendees=attendees,
        )


mock_calendar_provider = MockGoogleCalendarProvider()
