"""Persistent session reservations and private ballots."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import ReturnDocument


MAX_WAITLIST = 500
MAX_VOTERS = 25_000
INVITE_MINUTES = 30


def utcnow():
    return datetime.now(timezone.utc)


def future_time(value, now):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
    except ValueError:
        raise ValueError("Use an ISO date with a UTC offset, for example 2026-12-01T18:00:00-05:00.") from None
    if not now + timedelta(minutes=1) <= parsed <= now + timedelta(days=365):
        raise ValueError("Choose a date between one minute and one year from now.")
    return parsed.astimezone(timezone.utc)


def shorten(value, limit, field, *, required=False):
    clean = (value or "").strip()
    if len(clean) > limit or (required and not clean):
        raise ValueError(f"{field} must contain {'1–' if required else 'at most '}{limit} characters.")
    return clean


def poll_options(value):
    options = [shorten(option, 75, "Each option", required=True) for option in value.split("|")]
    if not 2 <= len(options) <= 10 or len({option.casefold() for option in options}) != len(options):
        raise ValueError("Enter 2–10 different options, separated by |.")
    return options


def next_transition(row, stamp=None):
    values = [row["ends"]]
    if not row.get("registration_closed"):
        values.append(row["starts"])
        values.extend(invite["expires"] for invite in row["invites"].values())
    closes = (row.get("checkin") or {}).get("closes")
    if stamp and closes and stamp < closes:
        values.append(closes)
    return min(values)


def session_action(row, action, user, now, invitation_id=None):
    if row["state"] != "open":
        return {}, "This session is closed."
    stamp = now.isoformat()
    attendees, waiting, invites = list(row["attendees"]), list(row["waiting"]), dict(row["invites"])
    deadline_passed = stamp >= row["ends"]
    if action in {"end", "cancel"} or deadline_passed:
        cancelled = action == "cancel" and not deadline_passed
        return {
            "state": "cancelled" if cancelled else "closed",
            "registration_closed": True, "waiting": [], "invites": {},
            "next_transition": None,
        }, "Session cancelled." if cancelled else "Session closed."
    registration_closed = stamp >= row["starts"]
    if registration_closed:
        waiting.clear()
        invites.clear()
    else:
        invites = {uid: value for uid, value in invites.items() if stamp < value["expires"]}

    def promote():
        while not registration_closed and waiting and len(attendees) + len(invites) < row["capacity"]:
            uid = waiting.pop(0)
            expires = min(row["starts"], (now + timedelta(minutes=INVITE_MINUTES)).isoformat())
            invites[uid] = {"id": uuid4().hex, "expires": expires, "notify_after": stamp, "notified": False}

    def enter():
        if registration_closed:
            return "Registration is closed."
        if user in attendees:
            return "You already have a confirmed place."
        if user in invites:
            return "You have a pending invitation. Use **My place** to respond."
        if user in waiting:
            return f"You are number {waiting.index(user) + 1} on the waitlist."
        if len(attendees) + len(invites) < row["capacity"]:
            attendees.append(user)
            return "Your place is confirmed."
        if len(waiting) >= MAX_WAITLIST:
            return "The waitlist is full."
        waiting.append(user)
        return f"The session is full. You joined the waitlist at position {len(waiting)}."

    promote()
    message = None
    if action == "join":
        message = enter()
    elif action == "leave":
        if user in attendees:
            attendees.remove(user)
            message = "You gave up your place."
        elif user in waiting:
            waiting.remove(user)
            message = "You left the waitlist."
        elif user in invites:
            invites.pop(user)
            message = "You declined your invitation."
        else:
            message = "You have no place or invitation for this session."
    elif action in {"accept", "decline"}:
        invite = invites.get(user)
        if not invite or invite["id"] != invitation_id:
            message = "This invitation has expired or was already answered."
        else:
            invites.pop(user)
            if action == "accept":
                attendees.append(user)
            message = "Your place is confirmed." if action == "accept" else "You declined your invitation."
    promote()
    values = {"attendees": attendees, "waiting": waiting, "invites": invites,
              "registration_closed": registration_closed}
    values["next_transition"] = next_transition({**row, **values}, stamp)
    return {key: value for key, value in values.items() if row.get(key) != value}, message


def checkin_action(row, action, user, now, minutes=15):
    stamp = now.isoformat()
    window = row.get("checkin")
    if action == "open":
        if row["state"] != "open" or not row["starts"] <= stamp < row["ends"]:
            return {}, "Open check-in while the session is in progress."
        if window:
            return {}, "This session already has a check-in window."
        closes = min((now + timedelta(minutes=minutes)).isoformat(), row["ends"])
        window = {"closes": closes, "registered": list(row["attendees"]), "present": []}
        updates, _ = session_action(row, "tick", "", now)
        next_time = next_transition({**row, **updates, "checkin": window}, stamp)
        return {**updates, "checkin": window, "next_transition": next_time}, "Check-in opened."
    if not window or row["state"] != "open" or stamp >= window["closes"]:
        return {}, "There is no active check-in window."
    if action == "close":
        return {"checkin.closes": stamp, "next_transition": row["ends"]}, "Check-in closed."
    if user not in window["registered"] or user not in row["attendees"]:
        return {}, "Only attendees with a confirmed place can check in."
    if user in window["present"]:
        return {}, "Your attendance is already recorded."
    return {"checkin.present": [*window["present"], user]}, "Attendance recorded."


def poll_action(row, action, user, now, option=None):
    if row["state"] != "open":
        return {}, "This poll is closed."
    deadline_passed = now.isoformat() >= row["closes"]
    if action in {"close", "cancel"} or deadline_passed:
        state = "cancelled" if action == "cancel" and not deadline_passed else "closed"
        return {"state": state, "ended_at": now.isoformat()}, "Poll cancelled." if state == "cancelled" else "Poll closed."
    if action != "vote":
        return {}, None
    if not 0 <= option < len(row["options"]):
        return {}, "That answer does not exist."
    saved = row["ballots"]
    if user not in saved and len(saved) >= MAX_VOTERS:
        return {}, "This poll reached its ballot limit."
    if saved.get(user) == option:
        return {}, "That is already your saved answer."
    return {f"ballots.{user}": option}, "Your answer was saved."


def tally(row):
    counts = [0 for _ in row["options"]]
    for option in row["ballots"].values():
        counts[option] += 1
    return counts


@dataclass
class Change:
    row: dict | None
    message: str | None


def change(collection, query, action, *, refresh=True):
    """Update one event document optimistically without repeating side effects."""
    for _ in range(12):
        row = collection.find_one(query)
        if not row:
            return Change(None, "This event is unavailable here.")
        updates, message = action(row)
        if not updates:
            return Change(row, message)
        if refresh and not all(key.startswith("ballots.") for key in updates):
            updates |= {"needs_refresh": True, "refresh_after": utcnow().isoformat()}
        saved = collection.find_one_and_update(
            {**query, "revision": row["revision"]},
            {"$set": updates, "$inc": {"revision": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if saved:
            return Change(saved, message)
    return Change(None, "This event is busy. Try again in a moment.")
