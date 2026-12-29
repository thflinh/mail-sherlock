"""What Claude can look up in the user's mail. Every tool only reads, and only what eligible_filter allows.

Claude never gets an email's ID. The first email a tool finds is [1], the next new one is [2], and so on,
so Claude can only open or cite emails that a tool found for this question.

The docstrings of the tools are written for Claude.
"""

import re
from datetime import UTC, date, datetime, time, timedelta, timezone

import cases
import gmail
import tasks
from claude import sent_to, written_by
from email_scope import eligible_filter
from evidence import fit_evidence, with_dates
from search import fetch_email_doc, semantic_search

LISTED = 50  # emails in one list. The count above it is always the real one
FOUND = 10  # emails from one search
READ_AT_ONCE = 5
_NO_TEXT = {"_id": 0, "body": 0, "body_sections": 0}


def _sender_pattern(name: str) -> str:
    """Matches a sender by part of the name or address, but not from the middle of a word: "Lee" isn't in "Sleep Co".
    Addresses have no spaces: "Bluefin Labs" writes from bluefinlabs.example."""
    return r"(?<!\w)" + r"\s*".join(re.escape(c) for c in "".join(name.split()))


class MailTools:
    """The tools for one question. The session comes from the request, never from Claude."""

    def __init__(self, db, session_id: str, question: str, utc_offset: int = 0):
        """`utc_offset` is in minutes: a day in the tools is the user's day."""
        self.db, self.session_id, self.question = db, session_id, question
        self.user_time = timezone(timedelta(minutes=utc_offset))
        self.ids: list[str] = []  # the email with the number 1 is ids[0]
        self.texts: dict[str, str] = {}  # the longest text Claude got of each email
        self.shown: list[dict] = []  # the lists the user asked to see, as database queries
        self.read: set[str] = set()  # the emails Claude has read, not only seen in a list
        self.looked = False  # whether Claude has looked for any email

    async def list_emails(
        self,
        first_day: date | None = None,
        last_day: date | None = None,
        unread: bool = False,
        attachment: bool = False,
        sender: str | None = None,
        account: str | None = None,
        sent: bool = False,
        show: bool = False,
    ) -> str:
        """List the emails that fit every limit you set, newest first, with their exact number. Use it for days, unread mail, attachments, everything from someone, and every "how many".

        Args:
            first_day: the first day to include, like 2026-01-31
            last_day: the last day to include. For a single day, the same as first_day
            unread: only emails the user hasn't opened
            attachment: only emails with a file attached
            sender: only emails from this person or company, by any part of the name or address
            account: only emails in this account of the user, by its full address
            sent: the emails the user wrote, instead of the ones they got
            show: put this whole list on the page. Set it if the user asks to see emails or which ones there are ("show me", "which emails", "what did I get"), not for a count, a summary, or a look around
        """
        self.looked = True
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        if account and account not in accounts:  # "0 emails" would be a wrong answer to a typing mistake
            return f"{account} isn't an account of the user. Their accounts: {', '.join(accounts)}"
        query = eligible_filter(
            self.session_id, accounts, account_email=account, unread_only=unread, has_attachment=attachment,
            after=self._start_of(first_day) if first_day else None,
            before=self._start_of(last_day + timedelta(days=1)) if last_day else None,
        )
        by_user = [{"accountEmail": a, "sender": {"$regex": re.escape(a), "$options": "i"}} for a in accounts]
        if by_user:
            query["$or" if sent else "$nor"] = by_user
        if sender:
            query["sender"] = {"$regex": _sender_pattern(sender), "$options": "i"}
        count = await self.db["emails"].count_documents(query)
        emails = await self.db["emails"].find(query, _NO_TEXT).sort("message_timestamp", -1).limit(LISTED).to_list(length=None)
        if show and emails:
            self.shown.append(query)
        entries = await self._entries([(e, e.get("snippet") or "") for e in emails])
        title = f"Emails that fit: {count}" + (f". These are the newest {LISTED}:" if count > LISTED else "")
        note = ["The page shows the user this list. Write one sentence about it, and don't repeat what is in it."] if show and emails else []
        return "\n\n".join([title, *note, *entries])

    async def search_emails(self, words: str, sender: str | None = None) -> str:
        """Find emails by what they are about. You get the 10 closest, best first, each with the part that fits best. Some can have nothing to do with it, and there can be more.

        Args:
            words: what the email says, in a few words
            sender: the person or company who wrote it, if you know. "me" is the user
        """
        self.looked = True
        # The question is the one Claude has now. The user's can be about something that is already found.
        # It sees all 10 with their text, so another call to put them in order isn't worth its price.
        found = await semantic_search(self.db, words, self.session_id, top_k=FOUND, rerank=False,
                                      intent={"search_query": words, "question": words, "sender": sender})
        if not found["results"]:
            return "No emails found."
        return "\n\n".join(await self._entries([(e, e.get("passage") or e.get("snippet") or "") for e in found["results"]]))

    async def read_emails(self, numbers: list[int]) -> str:
        """Read the text of up to 5 emails. A very long one is cut to the parts that fit the user's question.

        Args:
            numbers: the numbers of the emails, from the results of other tools
        """
        if not 1 <= len(numbers) <= READ_AT_ONCE or not all(self._is_known(n) for n in numbers):
            return f"Give 1 to {READ_AT_ONCE} numbers of emails that you already have."
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        ids = [self.ids[n - 1] for n in dict.fromkeys(numbers)]
        return await self._read([await fetch_email_doc(self.db, self.session_id, i, accounts) for i in ids])

    async def read_conversation(self, number: int) -> str:
        """Read all emails of one conversation, oldest first, with the user's own replies. Use it to see if something was answered, changed, or done.

        Args:
            number: the number of any email in it
        """
        if not self._is_known(number):
            return "Give the number of an email that you already have."
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        email = await fetch_email_doc(self.db, self.session_id, self.ids[number - 1], accounts)
        if not email:
            return await self._read([])
        return await self._read(await self._conversation(email, accounts))

    async def get_tasks(self) -> str:
        """Get the user's open tasks, appointments, and questions that nobody has answered. The app found them in the emails and saved them. Use it for what the user has to do, what is due, and who owes them a reply."""
        rows = await gmail.get_account_rows(self.db, session_id=self.session_id)
        if not rows or not rows[0].get("tasks_on"):
            return "Task finding is off, so nothing is saved. The user can turn it on in the Today tab."
        items = await tasks.list_open(self.db, rows[0])
        # A task can outlive its email, and then there is nothing left to open or cite.
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        mine = {**eligible_filter(self.session_id, accounts), "id": {"$in": [i["email_id"] for i in items]}}
        stored = {e["id"] for e in await self.db["emails"].find(mine, {"id": 1}).to_list(length=None)}
        lines = []
        for i in sorted(items, key=lambda i: (i["due"] or "9999", i["time"] or "")):
            number = ""
            if i["email_id"] in stored:
                number = f" [{self._number(i['email_id'])}]"
                self.texts.setdefault(i["email_id"], i["quote"])
            if i["kind"] == "waiting":
                details = f"asked {', '.join(i['to'])} {i['days']} days ago, no answer yet"
            else:
                sender = "you" if any(a.lower() in i["sender"].lower() for a in accounts) else i["sender"]
                details = " | ".join(filter(None, [self._day(i), i["why"], f"From: {sender}"]))
            lines.append(f"- {self._task_number(i)}{i['kind']}: {i['what']} | {details}{number}")
        return "\n".join(lines) or "Nothing is open."

    async def get_cases(self, company: str | None = None) -> str:
        """Get the user's job applications, each with its stage, its next date, and its last news. The app saved this from the emails, also from ones it no longer has.

        Args:
            company: only the applications at this company, by any part of its name, each with everything that happened. Leave it out to get all applications
        """
        self.looked = True
        saved = await cases.list_all(self.db, self.session_id, datetime.now(UTC))
        if not saved:
            return "No application is saved yet. Look in the emails."
        found = [c for c in saved if re.search(_sender_pattern(company), c["company"], re.IGNORECASE)] if company else saved
        if not found:
            return f"No application at {company} is saved. These are: {', '.join(dict.fromkeys(c['company'] for c in saved))}. Look in the emails too."
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        ids = [line["email_id"] for c in found for line in (c["lines"] if company else c["lines"][:1])]
        stored = self.db["emails"].find({**eligible_filter(self.session_id, accounts), "id": {"$in": ids}}, {"_id": 0, "id": 1, "body": 1, "snippet": 1})
        texts = {e["id"]: e.get("body") or e.get("snippet") or "" for e in await stored.to_list(length=None)}

        def event(line: dict) -> str:
            day = f" ({'canceled' if line['change'] == 'canceled' else self._day(line)})" if line["due"] or line["change"] == "canceled" else ""
            number = ""
            if line["email_id"] in texts:
                number = f" [{self._number(line['email_id'])}]"
                self.texts.setdefault(line["email_id"], texts[line["email_id"]])
            return f"{datetime.fromisoformat(line['at']).astimezone(self.user_time):%a %Y-%m-%d}, from {line['sender'] or 'the user'}: {line['says']}{day}{number}"

        parts = []
        for c in found:
            stage = f"closed, {c['reason'].replace('_', ' ')}" if c["reason"] else c["stage"]
            following = f" | Next: {c['next']['what']}, {self._day(c['next'])}" if c["next"] else ""
            parts.append(f"- {', '.join(filter(None, (c['company'], c['role'])))} | Stage: {stage}{following}")
            if company:
                parts += [f"  - {event(line)}" for line in reversed(c["lines"])]
            elif c["lines"]:
                parts[-1] += f" | Last news: {event(c['lines'][0])}"
        return "\n".join([*parts, "", "If an event has no number, the app doesn't have its email anymore. When you use one, say that you have it from the saved case."])

    async def shown_list(self) -> tuple[list[str], int]:
        """The emails of all lists the user asked to see, newest first, and how many there are without the cut at LISTED."""
        query = {"$or": self.shown}
        emails = await self.db["emails"].find(query, {"id": 1}).sort("message_timestamp", -1).limit(LISTED).to_list(length=None)
        return [e["id"] for e in emails], await self.db["emails"].count_documents(query)

    async def _conversation(self, email: dict, accounts: list[str]) -> list[dict]:
        mine = eligible_filter(self.session_id, accounts, account_email=email.get("accountEmail"))
        emails = self.db["emails"].find({**mine, "threadId": email["threadId"]}, {"_id": 0})
        return await emails.sort("message_timestamp", 1).to_list(length=None)

    def _task_number(self, item: dict) -> str:
        """Only action_tools.py needs one: Claude can't do anything with a task here."""
        return ""

    @staticmethod
    def _day(item: dict) -> str:
        return f"{date.fromisoformat(item['due']):%a} {item['due']} {item['time'] or ''}".strip() if item["due"] else "no date"

    def _start_of(self, day: date) -> datetime:
        return datetime.combine(day, time(), self.user_time).astimezone(UTC)

    def _is_known(self, number: int) -> bool:
        return 1 <= number <= len(self.ids)

    def _number(self, email_id: str) -> int:
        if email_id not in self.ids:
            self.ids.append(email_id)
        return self.ids.index(email_id) + 1

    async def _entries(self, emails: list[tuple[dict, str]]) -> list[str]:
        """Each email with its text, and with how many later ones its conversation has: what it says can be out of date."""
        accounts = await gmail.list_connected_emails(self.db, session_id=self.session_id)
        mine = {**eligible_filter(self.session_id, accounts), "threadId": {"$in": [e["threadId"] for e, _ in emails]}}
        fields = {"accountEmail": 1, "threadId": 1, "message_timestamp": 1}
        related = await self.db["emails"].find(mine, fields).to_list(length=None)
        return [self._entry(e, text, sum(
            all(r[k] == e[k] for k in ("accountEmail", "threadId")) and r["message_timestamp"] > e["message_timestamp"] for r in related
        )) for e, text in emails]

    def _entry(self, email: dict, text: str, later: int) -> str:
        self.texts[email["id"]] = max(self.texts.get(email["id"], ""), text, key=len)
        email = with_dates({**email, "body": text}, self.user_time)
        at = email["message_timestamp"].replace(tzinfo=UTC).astimezone(self.user_time)
        about = [f"[{self._number(email['id'])}] From: {written_by(email)}{sent_to(email)}", f"Sent: {at:%a} {at:%Y-%m-%d %H:%M}",
                 f"Subject: {email.get('subject', '')}"]
        if email.get("isUnread"):
            about.append("unread")
        if email.get("hasAttachment"):
            about.append(f"Attached: {', '.join(email.get('attachment_names') or ['a file'])}")
        if later:
            about.append(f"{later} later in this conversation")
        return f"{' | '.join(about)}\n{email['body']}"

    async def _read(self, emails: list[dict | None]) -> str:
        fitted = await fit_evidence(self.db, self.question, [e for e in emails if e])
        self.read |= {e["id"] for e in fitted}
        return "\n\n".join(await self._entries([(e, e["body"]) for e in fitted])) or "The app doesn't have this email anymore."
