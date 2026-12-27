"""What Claude can prepare when the user asks for it. Like the other tools, these only read: the page shows
what they prepare, and only the user's click saves it (docs/adr/0001-only-a-click-changes-data.md). Nothing here can
send an email: the user copies a draft.

The docstrings of the tools are written for Claude.
"""

import re
import uuid
from datetime import UTC, date, datetime
from email.utils import getaddresses

import gmail
from mail_tools import MailTools
from search import fetch_email_doc

PROPOSALS = 10  # in one reply
_UNKNOWN_TASK = "Give the number of a saved item from get_tasks, like T1."
_CLOCK_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def _people(header: str) -> list[tuple[str, str]]:
    return [(name, address) for name, address in getaddresses([header]) if address]


def _by_user(email: dict, accounts: list[str]) -> bool:
    return any(address.lower() in map(str.lower, accounts) for _, address in _people(email["sender"]))


def _recipient(email: dict, accounts: list[str]) -> str | None:
    """Who a reply to this email goes to. The app looks it up, so no email can make Claude write to someone else."""
    if not _by_user(email, accounts):
        return email["sender"]
    others = [(name, address) for name, address in _people(email.get("to") or "") if address.lower() not in map(str.lower, accounts)]
    return (f"{others[0][0]} <{others[0][1]}>" if others[0][0] else others[0][1]) if others else None


class ActionTools(MailTools):
    """The tools for a message that asks for something. `prepared` has what the page will show, in its own format."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tasks: list[dict] = []  # the task with the number T1 is tasks[0]
        self.prepared: list[dict] = []

    def _task_number(self, item: dict) -> str:
        known = [t["id"] for t in self.tasks]
        if item["id"] not in known:
            self.tasks.append(item)
            known.append(item["id"])
        return f"T{known.index(item['id']) + 1} "

    async def write_draft(self, email: int, text: str, others: list[int] | None = None) -> str:
        """Write a reply to an email for the user. The page shows them the text and a button to copy it. The app adds the address, and nothing is sent. A second text for the same email replaces the first.

        Args:
            email: the number of the email it answers. Read its conversation first. To remind someone who hasn't answered, the user's own email
            text: the whole reply as plain text, from the greeting to the user's first name
            others: the numbers of all emails from other conversations that the text has something from, like a day or a place. Read them first. The page shows them, so the user can check it
        """
        text = text.strip()
        if not text:
            return "Give the whole text of the reply."
        if not self._is_known(email):
            return "Give the number of an email that you already have."
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        answered = await fetch_email_doc(self.db, self.session_id, self.ids[email - 1], accounts)
        if not answered:
            return "The app doesn't have this email anymore."
        if not {e["id"] for e in await self._conversation(answered, accounts)} <= self.read:
            return f"Read the conversation of email [{email}] first."
        used = [answered]
        for number in others or []:
            found = await self._read_before(number)
            if isinstance(found, str):
                return found
            if found not in used:
                used.append(found)
        to = _recipient(answered, accounts)
        if not to:
            return "The user wrote this email to nobody else, so there is no one to reply to."
        draft = {"id": str(uuid.uuid4()), "kind": "draft", "email_id": answered["id"], "stored": True, "to": to,
                 "subject": answered.get("subject", ""), "text": text, "account": answered["accountEmail"], "thread_id": answered["threadId"],
                 "emails": [{"id": e["id"], "from": None if _by_user(e, accounts) else e["sender"]} for e in used]}
        self.prepared = [p for p in self.prepared if (p["kind"], p["email_id"]) != ("draft", answered["id"])] + [draft]
        return f"Written, for {to}. The page shows the text and the address, so don't repeat them. Nothing has been sent, and only the user can send it."

    async def propose_done(self, task: str) -> str:
        """Prepare to mark a saved task as done, or an answer the user was waiting for as received. The page shows the user a button for it.

        Args:
            task: its number from get_tasks, like T1
        """
        item = self._task(task)
        if not item:
            return _UNKNOWN_TASK
        if item["kind"] == "appointment":
            return "This is an appointment. It ends by itself when its day has passed, so there is nothing to mark as done."
        return self._propose({"kind": "done", "task_id": item["id"], "what": item["what"], "waiting": item["kind"] == "waiting",
                              "due": item["due"], "time": item["time"], "email_id": item["email_id"],
                              "stored": await self._is_stored(item["email_id"])}, "Mark as done", item["what"])

    async def propose_event(self, task: str | None = None, title: str | None = None, day: date | None = None,
                            time: str | None = None, notes: str | None = None, email: int | None = None) -> str:
        """Prepare an event for the user's calendar. The page shows the user a button for it. For something that get_tasks lists, give only task: the app fills in the rest. For anything else, give title and day.

        Args:
            task: the number of a saved item from get_tasks, like T1
            title: what it is, in a few words, like "Flight to Denver"
            day: its day, like 2026-01-31. If it lasts several days, the first one
            time: when it starts, on a 24-hour clock, like 14:30. Leave it out if you don't know it
            notes: a place, a booking number, or what to bring, in one or two lines. If it lasts several days, also when it ends
            email: the number of the email it comes from. Read that email first. Leave it out if the event is only in what the user wrote
        """
        if task:  # the saved words, day, and time win over what Claude gives
            item = self._task(task)
            if not item:
                return _UNKNOWN_TASK
            if not item["due"]:
                return f"{task} has no day in what is saved. If the user or an email says the day, give title and day instead of task."
            title, day, time, notes = item["what"], date.fromisoformat(item["due"]), item["time"], None
            source = {"email_id": item["email_id"], "sender": item["sender"], "stored": await self._is_stored(item["email_id"])}
        else:
            source = {"email_id": None, "sender": None, "stored": False}
        title = " ".join((title or "").split())
        if not title or not day:
            return "Give task, or title and day."
        if time and not _CLOCK_RE.fullmatch(time):
            return "Give time on a 24-hour clock, like 09:30 or 14:30."
        today = datetime.now(UTC).astimezone(self.user_time).date()
        if day < today:
            return f"{day:%a} {day} has passed: today is {today:%a} {today}."
        if email is not None and not task:
            found = await self._read_before(email)
            if isinstance(found, str):
                return found
            source = {"email_id": found["id"], "sender": found["sender"], "stored": True}
        return self._propose({"kind": "event", "title": title, "date": day.isoformat(), "time": time or None,
                              "notes": (notes or "").strip() or None, **source},
                             "Add to calendar", f"{title}, {day:%a} {day} {time or ''}".rstrip())

    async def _read_before(self, number: int) -> dict | str:
        """The email with this number, or why Claude can't use it: it has to have read it for this question."""
        if not self._is_known(number):
            return "Give the number of an email that you already have."
        if self.ids[number - 1] not in self.read:
            return f"Read email [{number}] first."
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        return await fetch_email_doc(self.db, self.session_id, self.ids[number - 1], accounts) or "The app doesn't have this email anymore."

    def _task(self, number: str) -> dict | None:
        return next((t for n, t in enumerate(self.tasks, 1) if number.strip().upper() == f"T{n}"), None)

    async def _is_stored(self, email_id: str) -> bool:
        """Whether the page can still open this email. A task can outlive it."""
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        return bool(await fetch_email_doc(self.db, self.session_id, email_id, accounts))

    def _propose(self, proposal: dict, button: str, name: str) -> str:
        if not any(all(p.get(k) == v for k, v in proposal.items() if k != "notes") for p in self.prepared):
            if sum(p["kind"] != "draft" for p in self.prepared) >= PROPOSALS:
                return f"Not prepared: there can be only {PROPOSALS} in one reply. Tell the user that there are more, and that they can ask for them next."
            self.prepared.append({"id": str(uuid.uuid4()), **proposal})
        return f"Prepared: {name}. The page shows it with the button \"{button}\". Nothing has changed until the user clicks it."
