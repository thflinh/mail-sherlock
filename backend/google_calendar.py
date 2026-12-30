"""The user's main Google calendar. The app looks only at the hour of an appointment, and saves nothing of what it finds there.
Only the user's click adds, moves, or deletes an event, and only one that the app added itself: the permission from Google
would allow more, so this file has all calls that use it."""

import asyncio
import json
import logging
from datetime import date, datetime, timedelta

import gmail
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

MAIN = "primary"  # what Google calls it
LENGTH = timedelta(hours=1)  # emails rarely say when something ends
RETRIES = 2  # the user is waiting


def is_allowed(account: dict) -> bool:
    return gmail.CALENDAR_SCOPE in json.loads(account.get("token_json") or "{}").get("scopes", [])


def state(account: dict) -> str:
    """ "off" until the user turns it on. "lost" if the app may not open the calendar anymore."""
    saved = account.get("google_calendar", "off")
    return "lost" if saved == "on" and not is_allowed(account) else saved


async def problem(db, account: dict, error: Exception) -> str:
    """What the page says about it: "lost" if only a new permission helps, or "google"."""
    logger.warning("Could not use the Google Calendar of %s: %r", account["email"], error)
    if isinstance(error, HttpError) and error.status_code == 403 and "insufficient" in str(error).lower():
        await db["gmail_accounts"].update_one({"_id": account["_id"], "google_calendar": "on"}, {"$set": {"google_calendar": "lost"}})
        return "lost"
    # Then the app can't open Gmail either, and the page already asks the user to sign in again. That also asks for the calendar.
    return "lost" if isinstance(error, RefreshError) and not error.retryable else "google"


async def _run(db, account: dict, use):
    """`use(events)` in a thread, with Google's calls for events. Raises Google's errors."""
    creds = await gmail.fresh_credentials(db, account)
    return await asyncio.to_thread(lambda: use(gmail.build("calendar", "v3", credentials=creds).events()))


def _google_id(event_id: str) -> str:
    """An event of the app always has the same ID in Google, so Google itself refuses a second copy."""
    return event_id.replace("-", "")


def _times(day: str, time: str | None, time_zone: str | None) -> dict:
    if not time:
        first = date.fromisoformat(day)
        return {"start": {"date": day}, "end": {"date": (first + timedelta(days=1)).isoformat()}}  # Google's end is the day after the last one
    start = datetime.fromisoformat(f"{day}T{time}")
    return {field: {"dateTime": at.isoformat(), "timeZone": time_zone} for field, at in (("start", start), ("end", start + LENGTH))}


async def add(db, account: dict, event: dict, time_zone: str) -> str:
    """Add a copy of an event of the app, and return its ID in Google."""
    google_id = _google_id(event["_id"])
    notes = (event.get("description") or "").replace("<", "").replace(">", "")  # Google shows HTML here
    body = {"id": google_id, "status": "confirmed", "summary": event["title"], "description": f"{notes}\n\nAdded by Mail Sherlock".strip(),
            **_times(event["date"], event["time"], time_zone)}

    def use(events) -> None:
        try:
            events.insert(calendarId=MAIN, body=body).execute(num_retries=RETRIES)
        except HttpError as error:
            if error.status_code != 409:
                raise
            # It is there already, from another device. Or it was deleted, and Google keeps the ID of a deleted event.
            if events.get(calendarId=MAIN, eventId=google_id).execute(num_retries=RETRIES)["status"] == "cancelled":
                events.update(calendarId=MAIN, eventId=google_id, body=body).execute(num_retries=RETRIES)

    await _run(db, account, use)
    return google_id


async def _change(db, account: dict, call) -> None:
    def use(events) -> None:
        try:
            call(events).execute(num_retries=RETRIES)
        except HttpError as error:
            if error.status_code not in (404, 410):  # the user has deleted it in Google
                raise

    await _run(db, account, use)


async def move(db, account: dict, google_id: str, day: str, time: str | None, time_zone: str | None) -> None:
    # None takes the old field away: an all-day event can get a time, and the other way around.
    empty = {"date": None, "dateTime": None, "timeZone": None}
    body = {field: {**empty, **at} for field, at in _times(day, time, time_zone).items()}
    await _change(db, account, lambda events: events.patch(calendarId=MAIN, eventId=google_id, body=body))


async def delete(db, account: dict, google_id: str) -> None:
    await _change(db, account, lambda events: events.delete(calendarId=MAIN, eventId=google_id))


def _takes_time(event: dict) -> bool:
    """Not an all-day event, one that the user is free in, or one they declined."""
    declined = any(a.get("self") and a.get("responseStatus") == "declined" for a in event.get("attendees", []))
    return "dateTime" in event["start"] and event.get("transparency") != "transparent" and not declined


async def at_the_same_time(db, account: dict, start: datetime) -> list[dict]:
    """What is in the calendar in the hour of an appointment, also if it only overlaps."""
    # Google returns what ends after timeMin and starts before timeMax.
    found = await _run(db, account, lambda events: events.list(
        calendarId=MAIN, timeMin=start.isoformat(), timeMax=(start + LENGTH).isoformat(), singleEvents=True, orderBy="startTime",
        fields="items(id,summary,start,end,transparency,attendees(self,responseStatus))").execute(num_retries=RETRIES))
    return [{"id": e["id"], "title": e.get("summary") or "(no title)", "start": e["start"]["dateTime"], "end": e["end"]["dateTime"]}
            for e in found.get("items", []) if _takes_time(e)]
