"""The daily message, which Sherlock writes first: what is due today, what is overdue, what is due soon, and what Sherlock changed.

The app writes it from the tasks and appointments it has already saved. Claude isn't asked, so it's free.
"""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from itertools import groupby

import gmail
from chat import _build_chat_context_dict
from search import fetch_emails_by_ids_ordered
from tasks import count_unchecked, list_changes, list_open

DAYS_AHEAD = timedelta(days=3)
NAMED = 5  # the rest is only counted


def _plain(text: str) -> str:
    """Without line breaks, bold marks, and citation marks: the words come from emails, and the page would show those."""
    return " ".join(re.sub(r"\[\^\d+\]|[*^]", "", text).split())


def _join(things: list[str]) -> str:
    if len(things) < 3:
        return " and ".join(things)
    return f"{', '.join(things[:-1])}, and {things[-1]}"


def _name(item: dict) -> str:
    """In bold, so a comma in it doesn't blur the list. A task starts with a verb, and here it's in the middle of a sentence."""
    what = _plain(item["what"])
    if item["kind"] == "task" and what[1:2].islower():  # not "RSVP"
        what = what[0].lower() + what[1:]
    return f"**{what}**"


def _day(item: dict) -> str:
    due = date.fromisoformat(item["due"])
    return f"{due:%a, %b} {due.day}"


def _clock(item: dict, prefix: str) -> str:
    """The time after `prefix`, or "" if it has none."""
    if not item["time"]:
        return ""
    hour, minute = item["time"].split(":")
    return f"{prefix} {int(hour) % 12 or 12}:{minute} {'AM' if int(hour) < 12 else 'PM'}"


def _today(items: list[dict]) -> list[str]:
    """One sentence for each run of tasks or of appointments, because the order is the order of the day."""
    sentences = []
    for kind, group in groupby(items, key=lambda i: i["kind"]):
        if kind == "task":
            start, prefix = "You also have to" if sentences else "Today you have to", " by"
        else:
            start, prefix = "You also have" if sentences else "Today:", " at"
        sentences.append(f"{start} {_join([_name(i) + _clock(i, prefix) for i in group])}.")
    return sentences


def _text(items: list[dict], today: str) -> str:
    """`items` are in the order of the message."""
    if not items:
        return f"Nothing is due in the next {DAYS_AHEAD.days} days."
    named, more = items[:NAMED], len(items) - NAMED
    sentences = _today([i for i in named if i["due"] == today])
    if overdue := [f"{_name(i)} ({_day(i)}{_clock(i, ',')})" for i in named if i["due"] < today]:
        sentences.append(f"Overdue: {_join(overdue)}.")
    if ahead := [f"{_name(i)} {'by' if i['kind'] == 'task' else 'on'} {_day(i)}{_clock(i, ' at')}" for i in named if i["due"] > today]:
        sentences.append(f"Coming up: {_join(ahead)}.")
    if more > 0:
        sentences.append(f"{more} more {'is' if more == 1 else 'are'} in the Today view.")
    return " ".join(sentences)


def _changed(changes: list[dict], room: int) -> str:
    """What Sherlock closed or moved since the last message, so the user notices a mistake. `room` is how many can be named."""
    named, more = changes[:room], len(changes) - room
    closed = [_name(c) for c in named if c["change"] == "closed"]
    moved = [f"{_name(c)} to {_day(c) + _clock(c, ' at') if c['due'] else 'a day that is still open'}" for c in named if c["change"] == "moved"]
    parts = [f"{verb} {_join(things)}" for verb, things in (("closed", closed), ("moved", moved)) if things]
    if more > 0:
        parts.append(f"changed {more} more" if parts else f"closed or moved {more} {'thing' if more == 1 else 'things'}")
    return f"I {_join(parts)}."


def _due(items: list[dict], today: date) -> list[dict]:
    """What belongs in the message: first today, then overdue, then the next days, each by day and time."""
    first, last = today.isoformat(), (today + DAYS_AHEAD).isoformat()
    due = [i for i in items if i["kind"] != "waiting" and i["due"] and i["due"] <= last
           and (i["kind"] == "task" or i["due"] >= first)]  # an appointment is over, not overdue
    return sorted(due, key=lambda i: (i["due"] != first, i["due"], i["time"] or "99"))


def _greeting(hour: int) -> str:
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


async def write_message(db, account: dict, now: datetime) -> dict:
    """The message for the chat, in the page's own format. `now` is on the user's clock."""
    owner, address = account["owner_session"], account["email"]
    items = _due(await list_open(db, account), now.date())
    text = _text(items, now.date().isoformat())
    last = account.get("daily_message_at")
    changes = await list_changes(db, owner, last) if last else []
    room = NAMED - len(items[:NAMED])
    if changes:
        text += f" {_changed(changes, room)}"
    if account.get("sync_problem") or account.get("sync_failed") or await count_unchecked(db, account):
        text += " Some new mail isn't checked yet."
    name = _plain(await gmail.user_name(db, owner, [address])) or address.split("@")[0].split(".")[0].capitalize()

    # One email for each thing, also if it's the same or no longer stored: "the second one" is the second thing.
    ids = [i["email_id"] for i in [*items[:NAMED], *changes[:room]]]
    quotes = {i["email_id"]: i["quote"] for i in reversed(items[:NAMED])}  # of the first thing from each email
    emails = await fetch_emails_by_ids_ordered(db, owner, list(dict.fromkeys(ids)), [address])
    # 5 is the page's top_k. Without anything named, "the second one" still counts in the list shown before this message.
    context = _build_chat_context_dict("answer", ids, ids[0] if len(set(ids)) == 1 else None, 5, None) if ids else None
    return {
        "id": str(uuid.uuid4()),
        "role": "ai",
        "content": f"{_greeting(now.hour)}, {name.split()[0]}\n\n{text}",
        "mode": "answer",
        "results": [{"from": e["sender"], "account": e["accountEmail"],
                     **{k: e[k] for k in ("id", "subject", "snippet", "date", "isUnread", "hasAttachment")}} for e in emails],
        "citations": [{"n": n, "id": e["id"], "quote": quotes.get(e["id"], "")} for n, e in enumerate(emails, 1)],
        "context": context,
        "at": now.astimezone(UTC).isoformat(timespec="milliseconds"),
        "daily": True,
    }
