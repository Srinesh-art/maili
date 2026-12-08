from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.services.calendar.base import BusySlot, CalendarProvider


async def check_availability_and_suggest(
    provider: CalendarProvider,
    access_token: str,
    proposed_start: datetime,
    duration_minutes: int,
    tz_name: str = "Asia/Kolkata",
) -> tuple[bool, list[dict], list[dict]]:
    """
    Returns (has_conflict, conflicts_list, alternative_slots_list).
    """
    tz = ZoneInfo(tz_name)
    start_utc = proposed_start if proposed_start.tzinfo else proposed_start.replace(tzinfo=tz)
    end_utc = start_utc + timedelta(minutes=duration_minutes)

    window_start = start_utc - timedelta(hours=2)
    window_end = start_utc + timedelta(days=2)
    busy_slots: list[BusySlot] = await provider.list_events(access_token, window_start, window_end)

    conflicts = [
        {
            "summary": b.summary,
            "start": b.start.isoformat(),
            "end": b.end.isoformat(),
        }
        for b in busy_slots
        if b.end > start_utc and b.start < end_utc
    ]

    if not conflicts:
        return False, [], []

    # Find up to 3 free alternative slots during business hours (09:30 - 18:00 local)
    alternatives: list[dict] = []
    candidate = start_utc + timedelta(minutes=30)
    max_checks = 48
    checks = 0
    while len(alternatives) < 3 and checks < max_checks:
        checks += 1
        local_cand = candidate.astimezone(tz)
        if 9 <= local_cand.hour < 18 and local_cand.weekday() < 5:
            cand_end = candidate + timedelta(minutes=duration_minutes)
            is_busy = any(b.end > candidate and b.start < cand_end for b in busy_slots)
            if not is_busy:
                alternatives.append(
                    {
                        "start": candidate.isoformat(),
                        "end": cand_end.isoformat(),
                        "timezone": tz_name,
                    }
                )
                candidate = cand_end + timedelta(minutes=30)
                continue
        candidate += timedelta(minutes=30)

    return True, conflicts, alternatives
