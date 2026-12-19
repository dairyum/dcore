"""Personal quiet hours for opt-in market alerts."""
import asyncio
from datetime import datetime, timedelta, timezone
import re

CATEGORIES = {"price": ("price",), "nft": ("nft",), "all": ("price", "nft")}


def minute_of_day(value):
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("Use 24-hour times such as 22:00 and 08:00.")
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


def schedule(start, end, offset, category):
    first, last = minute_of_day(start), minute_of_day(end)
    if first == last:
        raise ValueError("Start and end must be different.")
    match = re.fullmatch(r"(?:UTC)?([+-])([0-9]{2}):([0-5][0-9])", offset.upper())
    if not match and offset.upper() != "UTC":
        raise ValueError("Use a UTC offset such as UTC-05:00.")
    minutes = 0
    if match:
        minutes = int(match[2]) * 60 + int(match[3])
        if minutes > 14 * 60:
            raise ValueError("Choose a valid UTC offset, between -14:00 and +14:00.")
        minutes *= -1 if match[1] == "-" else 1
    if category not in CATEGORIES:
        raise ValueError("Choose price, nft or all.")
    return {"start": first, "end": last, "offset": minutes, "categories": list(CATEGORIES[category])}


def quiet_until(preference, category, now):
    if not preference or category not in preference.get("categories", []):
        return None
    zone = timezone(timedelta(minutes=preference["offset"]))
    local = now.astimezone(zone)
    current = local.hour * 60 + local.minute
    start, end = preference["start"], preference["end"]
    overnight = start > end
    if (not overnight and start <= current < end) or (overnight and (current >= start or current < end)):
        boundary = local.replace(hour=end // 60, minute=end % 60, second=0, microsecond=0)
        if overnight and current >= start:
            boundary += timedelta(days=1)
        return boundary.astimezone(timezone.utc)
    return None


async def quiet_delivery(db, owner, category):
    preference = await asyncio.to_thread(db["quiet_hours"].find_one, {"_id": str(owner)})
    return quiet_until(preference, category, datetime.now(timezone.utc))


def describe(preference):
    if not preference:
        return "Quiet hours are off."
    def clock(minutes):
        return f"{minutes // 60:02}:{minutes % 60:02}"
    offset = preference["offset"]
    zone = f"UTC{'+' if offset >= 0 else '-'}{clock(abs(offset))}"
    return (f"Quiet hours: **{clock(preference['start'])}–{clock(preference['end'])} {zone}**. "
            f"Alerts: {', '.join(preference['categories'])}.")
