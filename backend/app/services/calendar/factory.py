from app.core.config import get_settings
from app.services.calendar.base import CalendarProvider
from app.services.calendar.live_provider import LiveGoogleCalendarProvider


def get_calendar_provider() -> CalendarProvider:
    if not get_settings().is_google_configured:
        raise RuntimeError("Google Calendar is not connected/configured")
    return LiveGoogleCalendarProvider()
