from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx
from dateutil import parser as date_parser

from app.core.config import get_settings
from app.services.calendar.base import BusySlot, CreatedCalendarEvent

GCAL_BASE = "https://www.googleapis.com/calendar/v3"


class LiveGoogleCalendarProvider:
    @staticmethod
    def build_authorize_url(state: str) -> str:
        settings = get_settings()
        params = urlencode(
            {
                "client_id": settings.google_client_id,
                "redirect_uri": settings.google_redirect_uri,
                "response_type": "code",
                "scope": settings.google_scopes,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
            }
        )
        return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"

    @staticmethod
    async def exchange_code_for_tokens(code: str) -> dict[str, Any]:
        settings = get_settings()
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "code": code,
                    "redirect_uri": settings.google_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            resp.raise_for_status()
            return resp.json()

    @staticmethod
    async def refresh_access_token(refresh_token: str) -> dict[str, Any]:
        settings = get_settings()
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def list_events(
        self, access_token: str, time_min: datetime, time_max: datetime
    ) -> list[BusySlot]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{GCAL_BASE}/calendars/primary/events",
                headers={"Authorization": f"Bearer {access_token}"},
                params={
                    "timeMin": time_min.isoformat(),
                    "timeMax": time_max.isoformat(),
                    "singleEvents": "true",
                    "orderBy": "startTime",
                },
            )
            resp.raise_for_status()
            items = resp.json().get("items", [])

        slots: list[BusySlot] = []
        for item in items:
            start_raw = item.get("start", {}).get("dateTime")
            end_raw = item.get("end", {}).get("dateTime")
            if start_raw and end_raw:
                slots.append(
                    BusySlot(
                        start=date_parser.isoparse(start_raw),
                        end=date_parser.isoparse(end_raw),
                        summary=item.get("summary", "Busy"),
                        event_id=item.get("id"),
                    )
                )
        return slots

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
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{GCAL_BASE}/calendars/primary/events",
                headers={"Authorization": f"Bearer {access_token}"},
                json={
                    "summary": summary,
                    "description": description,
                    "start": {"dateTime": start_time.isoformat(), "timeZone": timezone_str},
                    "end": {"dateTime": end_time.isoformat(), "timeZone": timezone_str},
                    "attendees": [{"email": a} for a in attendees],
                },
            )
            resp.raise_for_status()
            data = resp.json()
        return CreatedCalendarEvent(
            google_event_id=data["id"],
            summary=data.get("summary", summary),
            start_time=start_time,
            end_time=end_time,
            html_link=data.get("htmlLink"),
            attendees=attendees,
        )
