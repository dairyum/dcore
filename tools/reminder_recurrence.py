"""Weekly reminder times in an explicit IANA timezone."""
import re
from datetime import datetime, timedelta, timezone

import pytz


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DAY_NUMBERS = {name.lower(): index for index, name in enumerate(WEEKDAYS)}
DAY_NUMBERS.update({name[:3].lower(): index for index, name in enumerate(WEEKDAYS)})


def parse_schedule(days, clock, zone_name):
    try:
        days = sorted({DAY_NUMBERS[word.strip().lower()] for word in (days or "").split(",")})
    except KeyError as exc:
        raise ValueError("Enter weekdays separated by commas, such as Mon,Wed,Fri.") from exc
    clock = (clock or "").strip()
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
        raise ValueError("Enter a local time in HH:MM using the 24-hour clock, such as 18:30.")
    try:
        zone = pytz.timezone((zone_name or "").strip())
    except (AttributeError, pytz.UnknownTimeZoneError) as exc:
        raise ValueError("Enter an IANA timezone such as America/Bogota, Europe/Madrid, or UTC.") from exc
    return {"days": days, "clock": clock, "timezone": zone.zone}


def aware(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def next_occurrence(schedule, after):
    """Find the first future instant, using one occurrence on a repeated local hour."""
    after = aware(after)
    zone = pytz.timezone(schedule["timezone"])
    start = after.astimezone(zone).date()
    clock = datetime.strptime(schedule["clock"], "%H:%M").time()
    for offset in range(15):
        day = start + timedelta(days=offset)
        if day.weekday() not in schedule["days"]:
            continue
        wall_time = datetime.combine(day, clock)
        try:
            candidate = zone.localize(wall_time, is_dst=None)
        except pytz.NonExistentTimeError:
            # A spring-forward gap does not correspond to a local occurrence.
            continue
        except pytz.AmbiguousTimeError:
            candidate = min(zone.localize(wall_time, is_dst=True), zone.localize(wall_time, is_dst=False))
        candidate = candidate.astimezone(timezone.utc)
        if candidate > after:
            return candidate
    raise ValueError("No valid occurrence was found. Check the weekdays and timezone.")


def schedule_label(schedule):
    return f"{', '.join(WEEKDAYS[day][:3] for day in schedule['days'])} · {schedule['clock']} · {schedule['timezone']}"
