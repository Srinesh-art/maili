from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Protocol


@dataclass
class BusySlot:
    start: datetime
    end: datetime
    summary: str = "Busy"
    event_id: Optional[str] = None


@dataclass
class CreatedCalendarEvent:
    google_event_id: str
    summary: str
    start_time: datetime
    end_time: datetime
    html_link: Optional[str] = None
    attendees: list[str] = field(default_factory=list)


class CalendarProvider(Protocol):
    async def list_events(
        self, access_token: str, time_min: datetime, time_max: datetime
    ) -> list[BusySlot]: ...

    async def create_event(
        self,
        access_token: str,
        summary: str,
        description: str,
        start_time: datetime,
        end_time: datetime,
        attendees: list[str],
        timezone_str: str = "Asia/Kolkata",
    ) -> CreatedCalendarEvent: ...
