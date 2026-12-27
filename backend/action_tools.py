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
import watches
from mail_tools import MailTools
from search import fetch_email_doc

PROPOSALS = 10  # in one reply
_UNKNOWN_TASK = "Give the number of a saved item from get_tasks, like T1."
_CLOCK_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def _people(header: str) -> list[tuple[str, str]]:
    return [(name, address) for name, address in getaddresses([header]) if address]


def _by_user(email: dict, accounts: list[str]) -> bool:
    return any(address.lower() in map(str.lower, accounts) for _, address in _people(email["sender"]))


def recipient(email: dict, accounts: list[str]) -> str | None:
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
        self.stops = False  # whether Claude has picked a watch to stop
        self.watches: list[dict] = []  # the running watch with the number W1 is watches[0]
        self.since = datetime.now(UTC)  # an email that comes during the look-ups is new for a watch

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
        to = recipient(answered, accounts)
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

    async def get_watches(self, show: bool = False) -> str:
        """Get what you are watching for: emails the user expects. The app looks for them in all new mail, and tells the user in the chat when one comes.

        Args:
            show: put them on the page, each with a button to stop it. Set it if the user asks what you are watching for
        """
        self.watches = await watches.running(self.db, self.session_id)
        if not self.watches:
            return "You aren't watching for anything."
        if show and not self.stops:
            for watch in self.watches:
                self._add(watches.stop_item(watch))
        note = ["The page shows them, each with the button \"Stop watching\". Write one sentence about them, and don't repeat what is in the list."] if show else []
        return "\n".join([self._watch_lines(), *note])

    async def propose_watch(self, what: str, every: bool = False) -> str:
        """Prepare to watch for an email that the user expects. The page shows the user a button for it. After their click, the app looks for it in all new mail for up to 30 days, and tells them in the chat.

        Args:
            what: that email in 8 words at most, with who it is from and what it is about, as far as the user said it, like "interview invitation from Amazon" or "email from Dana"
            every: the user wants to hear about every such email, not only the first
        """
        what = watches.described(what)
        if not what:
            return "Say in a few words which email the user expects."
        if not every and not self.looked:
            return "Look for it in the mail first. If it is already there, show it to the user, and don't prepare this."
        if not self.watches:
            self.watches = await watches.running(self.db, self.session_id)
            if self.watches:
                return (f"Not prepared yet, because you are already watching for these:\n{self._watch_lines()}\n"
                        "If the user means one of them, tell them that it is already running. If not, call propose_watch again.")
        if len(self.watches) >= watches.MOST:
            return f"Not prepared: you are already watching for {watches.MOST} things, and that is the most. Tell the user to stop one of them first."
        return self._propose(watches.start_item(what, every, self.since), "Tell me every time" if every else "Tell me when it arrives", what)

    async def propose_stop(self, watch: str) -> str:
        """Prepare to stop watching for something. The page shows the user a button for it.

        Args:
            watch: its number from get_watches, like W1
        """
        found = next((w for n, w in enumerate(self.watches, 1) if watch.strip().upper() == f"W{n}"), None)
        if not found:
            return "Give the number of a watch from get_watches, like W1."
        if not self.stops:  # the user means this one, so the page doesn't need the others that get_watches put there
            self.prepared = [p for p in self.prepared if p["kind"] != "stop"]
        self.stops = True
        return self._propose(watches.stop_item(found), "Stop watching", found["what"])

    def _watch_lines(self) -> str:
        return "\n".join(f"- W{n}: {w['what']}{' (every time)' if w['every'] else ''}, until {w['ends_at']:%a} {w['ends_at']:%Y-%m-%d}"
                         for n, w in enumerate(self.watches, 1))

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

    def _add(self, proposal: dict) -> bool:
        """Put it under the reply, unless it is there already. False if there is no room."""
        if any(all(p.get(k) == v for k, v in proposal.items() if k not in ("id", "notes")) for p in self.prepared):
            return True
        if sum(p["kind"] != "draft" for p in self.prepared) >= PROPOSALS:
            return False
        self.prepared.append({"id": str(uuid.uuid4()), **proposal})
        return True

    def _propose(self, proposal: dict, button: str, name: str) -> str:
        if not self._add(proposal):
            return f"Not prepared: there can be only {PROPOSALS} in one reply. Tell the user that there are more, and that they can ask for them next."
        return f"Prepared: {name}. The page shows it with the button \"{button}\". Nothing has changed until the user clicks it."
