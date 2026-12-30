"""Finding tasks in new mail: what is asked, what is saved, what it costs, and when it is deleted."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
import search
import tasks
from claude import SETTINGS
from evals import harness
from googleapiclient.errors import HttpError
from httplib2 import Response
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
ME, DANA = "alice@example.com", "Dana Cole <dana@mail.example>"
NOW = datetime.now(UTC)
BUSY = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.example"))
LEASE = "Please send me the signed lease by Friday."


class Claude:
    """Plays one answer per conversation: fields of the answer, or an exception. With none left, it finds nothing.

    `same_as` of an item is its answer when the app then asks which items were saved before. `over` has what it
    says when the app asks which items from other conversations are over.
    """

    def __init__(self, *answers):
        self.answers, self.calls, self.messages = list(answers), [], self
        self.same, self.compared = [], []
        self.over, self.asked = [], []

    async def parse(self, **call):
        if call["output_format"] is tasks._Matches:
            self.compared.append(call["messages"][0]["content"])
            if isinstance(self.same, Exception):
                raise self.same
            return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Matches(same=self.same))
        if call["output_format"] is tasks._Ends:
            self.asked.append(call["messages"][0]["content"])
            if isinstance(self.over, Exception):
                raise self.over
            return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Ends(over=self.over))
        self.calls.append(call)
        answer = self.answers.pop(0) if self.answers else {}
        if isinstance(answer, Exception):
            raise answer
        same = [(n, i.pop("same_as")) for n, i in enumerate(answer.get("items", []), 1)]
        if not isinstance(self.same, Exception):
            self.same = [{"new": n, "saved": saved} for n, saved in same if saved is not None]
        self.over = answer.pop("over", [])
        stopped = answer.pop("stop_reason", "end_turn")
        return SimpleNamespace(stop_reason=stopped, parsed_output=tasks._Answer(**{"finished": [], "items": [], **answer}))

    @property
    def prompts(self) -> list[str]:
        return [c["messages"][0]["content"] for c in self.calls]


def item(quote: str, what: str = "Send Dana the signed lease", email: int = 1, **fields) -> dict:
    return {"kind": "task", "email": email, "quote": quote, "what": what, "why": None, "date_words": None,
            "due": None, "time": None, "replaces": None, "same_as": None, **fields}


def day(days: int) -> str:
    return (NOW + timedelta(days=days)).date().isoformat()


class App:
    """One user's mailbox and database. `sync` runs the app's real sync with a scripted Claude."""

    def __init__(self, monkeypatch, tasks_on: bool = True):
        self.monkeypatch, self.gmail, self.db = monkeypatch, harness.FakeGmail([]), AsyncMongoMockClient()["test"]
        self.run(self.db["gmail_accounts"].insert_one(
            {"email": ME, "owner_session": "alice", "token_json": "{}", **({"tasks_on": True} if tasks_on else {})}))
        monkeypatch.setattr(main, "BATCH_SECONDS", 0)

    @staticmethod
    def run(awaitable):
        async def wait():
            return await awaitable

        return asyncio.run(wait())

    def receive(self, email_id: str, text: str, age_days: float = 1, thread: str = "t1", sender: str = DANA,
                labels: tuple = ("INBOX",), **fields):
        fixture = {"id": email_id, "thread": thread, "account": ME, "age_days": age_days, "from": sender,
                   "subject": "Lease", "labels": list(labels), "text": text, **fields}
        self.gmail._by_id[email_id] = harness.to_gmail_message(fixture, NOW)

    def sync(self, *answers) -> Claude:
        claude = Claude(*answers)
        self.monkeypatch.setattr(tasks, "client", claude)

        async def scenario():
            with harness.fake_google(main, {ME: self.gmail}):
                await main.sync_account(self.db, ME, "alice")

        asyncio.run(scenario())
        assert self.account()["sync_problem"] is None
        return claude

    def account(self) -> dict:
        return self.run(self.db["gmail_accounts"].find_one({"email": ME}))

    def saved(self) -> list[dict]:
        return self.run(self.db["tasks"].find({}).sort("created_at", 1).to_list(length=None))


@pytest.fixture
def app(monkeypatch):
    return App(monkeypatch)


# ── What is saved ─────────────────────────────────────────────────────────────


def test_a_task_is_saved_with_its_source(app):
    app.receive("m1", LEASE)
    app.sync({"items": [item("please send me the\nsigned lease by Friday", why="The lease starts soon", date_words="by Friday",
                             due=day(2), time="17:00")]})
    [task] = app.saved()
    assert (task["what"], task["why"], task["due"], task["time"]) == (
        "Send Dana the signed lease", "The lease starts soon", day(2), "17:00")
    assert (task["email_id"], task["thread_id"], task["sender"], task["subject"], task["owner_session"], task["status"]) == (
        "m1", "t1", DANA, "Lease", "alice", "open")


@pytest.mark.parametrize("quote", ["Please pay $500 today", "", "...", "Send the deposit"])
def test_a_task_that_no_email_mentions_is_not_saved(app, quote):
    app.receive("m1", LEASE)
    app.sync({"items": [item(quote), item("signed lease by Friday")]})
    assert [t["quote"] for t in app.saved()] == ["signed lease by Friday"]


def test_a_quote_matches_with_other_punctuation_and_a_wrong_number(app):
    app.receive("m1", "Hi!", age_days=2)
    app.receive("m2", "It’s due soon – please\nsend the “final” form.")
    app.sync({"items": [item("It's due soon - please send the \"final\" form", email=n) for n in (1, 2, 7, 0, -1)]})
    assert [t["email_id"] for t in app.saved()] == ["m2"] * 5


def test_a_time_needs_a_day_and_a_clock(app):
    app.receive("m1", LEASE)
    app.sync({"items": [item(LEASE, due=due, time=time) for due, time in (
        (day(2), "09:30"), (day(2), "noon"), (day(2), "25:00"), (None, "09:30"))]})
    assert [t["time"] for t in app.saved()] == ["09:30", None, None, None]


@pytest.mark.parametrize(("words", "claude_said", "expected"), [
    ("Tuesday, December 29, at 9:00 AM", None, "2026-12-29"),  # the email was sent on Wednesday, December 16
    ("by Jan. 4", None, "2027-01-04"),
    ("on February 30", None, None),
    ("in the summer", None, None),
    ("between December 28 and January 3", "2027-01-03", "2027-01-03"),
    ("on Wednesday", "2026-12-16", "2026-12-23"),
    ("WEDNESDAY at 10 AM", "2026-12-16", "2026-12-23"),
    ("next Wednesday", "2026-12-23", "2026-12-23"),
    ("today, Wednesday", "2026-12-16", "2026-12-16"),
    ("Wednesday, December 16", "2026-12-16", "2026-12-16"),
    ("Wednesday 12/16", "2026-12-16", "2026-12-16"),
    ("before he arrives", "2026-12-16", "2026-12-16"),
    (None, "2026-12-16", "2026-12-16"),
])
def test_dates_are_checked_against_the_emails_words(words, claude_said, expected):
    found = tasks._due(tasks._Item(**item("x", date_words=words, due=claude_said)), date(2026, 12, 16))
    assert found == (date.fromisoformat(expected) if expected else None)


def test_the_user_can_only_wait_for_what_they_asked(app):
    app.receive("m1", "Could you send me the lease?", age_days=3)
    app.receive("m2", "Sure. When can I pick up the keys?", age_days=2, sender=f"Alice <{ME}>", labels=("SENT",), to=DANA)
    app.sync({"items": [item("Could you send me the lease?", kind="waiting"),
                        item("When can I pick up the keys?", email=2, kind="waiting")]})
    [waiting] = app.saved()
    assert (waiting["email_id"], waiting["to"]) == ("m2", DANA)


# ── New mail in the same conversation ─────────────────────────────────────────


def test_a_later_email_can_finish_a_task_or_move_its_deadline(app):
    app.receive("m1", LEASE, age_days=2.5)
    app.sync({"items": [item(LEASE, due=day(1)), item("signed lease", what="Sign the lease")]})
    app.receive("m2", "You can have until Monday.", age_days=2)
    claude = app.sync({"finished": [0, 9], "items": [item("You can have until Monday", email=2, due=day(4), replaces=1),
                                                     item("You can sign it later", replaces=2)]})  # not in the email
    assert f"Saved open items:\n1. Send Dana the signed lease (task, {day(1)})\n2. Sign the lease (task, no date)\n\n" in claude.prompts[0]
    assert [(t["what"], t["due"], t["status"]) for t in app.saved()] == [
        ("Send Dana the signed lease", day(1), "done"), ("Sign the lease", None, "open"),
        ("Send Dana the signed lease", day(4), "open")]

    app.receive("m3", "Thanks, got it.")
    claude = app.sync({"finished": [1, 2]})
    assert f"1. Sign the lease (task, no date)\n2. Send Dana the signed lease (task, {day(4)})\n\n" \
           f"Saved items that are over:\n- Send Dana the signed lease (task, {day(1)})\n\n" in claude.prompts[0]
    assert {t["status"] for t in app.saved()} == {"done"}


def test_only_new_mail_adds_tasks(app):
    """Otherwise a task the user finished would come back with the next email."""
    app.receive("m1", LEASE, age_days=2)
    app.sync({"items": [item(LEASE)]})
    app.receive("m2", "Lovely weather today.")
    claude = app.sync({"items": [item(LEASE)]})
    assert len(app.saved()) == 1
    assert "[1] From: Dana" in claude.prompts[0] and "[2] NEW From: Dana" in claude.prompts[0]


def test_claude_sees_who_wrote_to_whom_and_when(app):
    app.receive("m1", LEASE, to=f"Omar <omar@mail.example>, Alice <{ME.upper()}>", age_days=3)
    app.receive("m3", "Omar, please sign it.", to="Omar <omar@mail.example>", cc=f"Lee <lee@mail.example>, {ME}", age_days=0.5)
    app.receive("m2", f"Will do.\n\nOn Monday, Dana wrote:\n> {LEASE}", sender=f"Alice <{ME}>", to=DANA, labels=("SENT",))
    [call] = (claude := app.sync()).calls
    [prompt] = claude.prompts
    sent = NOW - timedelta(days=3)
    assert f"[1] NEW From: {DANA} | To: Omar, you | Sent: {sent:%a} {sent:%Y-%m-%d %H:%M} | Subject: Lease\n{LEASE}" in prompt
    assert "[2] NEW From: you | To: Dana Cole |" in prompt
    assert f"[3] NEW From: {DANA} | To: Omar | Cc: Lee, you | Sent:" in prompt
    assert prompt.count(LEASE) == 1  # not again in the reply that quotes it
    first, last = sent.date(), (NOW - timedelta(days=0.5)).date() + timedelta(days=14)
    assert f"Calendar: {first:%a} {first}, " in prompt and f", {last:%a} {last}\n" in prompt
    assert SETTINGS.items() <= call.items() and call["output_format"] is tasks._Answer


def test_claude_knows_the_users_name(app):
    """A group email says "Alice: book the room", and To can be the address alone."""
    app.receive("m1", "Alice: book the room.")
    app.run(app.db["emails"].insert_one({"owner_session": "bob", "id": "b1", "sender": f"Ally from work <{ME}>"}))
    assert "The user is" not in app.sync().prompts[0]
    app.receive("m2", "Hi!", thread="t2", sender=f"Alice Moore <{ME.title()}>", to=DANA, labels=("SENT",))
    app.receive("m3", "Alice: book the room.", thread="t3")
    assert all(" The user is Alice Moore.\nCalendar: " in p for p in app.sync().prompts)


def test_the_senders_own_date_counts_unless_it_cannot_be_right():
    received = datetime(2026, 12, 15, 3, 30)
    for header, expected in {
        "Mon, 14 Dec 2026 21:30:00 -0600": "2026-12-14",  # still Monday where it was written
        "Thu, 01 Jan 1970 00:00:00 +0000": "2026-12-15",
        "Tue, 15 Dec 2026 03:30:00 -0000": "2026-12-15",
        "yesterday": "2026-12-15", "": "2026-12-15",
    }.items():
        assert str(tasks._sent({"date": header, "message_timestamp": received}).date()) == expected, header


def test_a_long_conversation_is_cut_from_its_oldest_end(app):
    for i in range(6):
        app.receive(f"m{i}", f"start{i} " + f"word{i} " * 3000 + f"end{i}", age_days=6 - i)
    [prompt] = app.sync().prompts
    assert len(prompt) < tasks.CONVERSATION_CHARS + 2000
    assert "start5" in prompt and "start3" in prompt and "start0" not in prompt and "end5" not in prompt


# ── The same thing in another conversation ────────────────────────────────────

GORILLA, HR = "TestGorilla <no-reply@gorilla.example>", "Acme Jobs <jobs@acme.example>"
TEST = "Complete the Acme coding test"


def open_tasks(app) -> list[tuple]:
    """What the user sees of each, and all the emails it comes from."""
    return [(t["what"], t["due"], t["time"], [t["email_id"], *(e["email_id"] for e in t.get("other_emails", []))])
            for t in app.saved() if t["status"] == "open"]


def invite(app, *answers, due: str | None = day(3), time: str | None = "20:00") -> Claude:
    """The first email about the test, which is checked and saved."""
    app.receive("invite", "Take the coding test by Sunday.", age_days=2.5, thread="invite", sender=GORILLA, subject="Coding test")
    return app.sync({"items": [item("Take the coding test by Sunday", what=TEST, due=due, time=time)]})


def remind(app, sender: str = GORILLA, age_days: float = 1, name: str = "reminder", **fields) -> Claude:
    """A later email about it, in a conversation of its own. Claude says that it's the first saved item."""
    app.receive(name, "Your test is waiting.", age_days=age_days, thread=name, sender=sender)
    return app.sync({"items": [item("Your test is waiting", what="Finish the assessment", **{"same_as": 1, **fields})]})


def test_reminders_in_other_conversations_are_one_task(app):
    """Also if they arrive together, from two senders, and one names no day."""
    app.receive("later", "Your assessment is waiting.", age_days=0.5, thread="t3", sender=GORILLA)
    app.receive("hr", "Reminder: the test\ncloses on Sunday.", age_days=1, thread="t2", sender=HR)
    app.receive("invite", "Take the coding test by Sunday.", age_days=2, thread="t1", sender=GORILLA, subject="Coding test")
    claude = app.sync({"items": [item("Take the coding test by Sunday", what=TEST, due=day(3), time="20:00")]},
                      {"items": [item("the test\ncloses on Sunday", what="Do the online test", due=day(3), time="20:00", same_as=1)]},
                      {"items": [item("Your assessment is waiting", what="Finish the assessment", same_as=1)]})
    assert open_tasks(app) == [(TEST, day(3), "20:00", ["invite", "hr", "later"])]
    saved = f"Saved items:\n1. {TEST} (task, {day(3)} 20:00) | From: no-reply@gorilla.example\n\nNew items:\n"
    assert claude.compared == [
        saved + f"1. Do the online test (task, {day(3)} 20:00) | From: jobs@acme.example | Email: the test closes on Sunday",
        saved + "1. Finish the assessment (task, no date) | From: no-reply@gorilla.example | Email: Your assessment is waiting"]
    assert not any(TEST in p for p in claude.prompts)  # a list of saved items makes Claude overlook new ones


def test_nothing_is_compared_without_a_reason(app):
    assert invite(app).compared == []  # nothing saved
    app.receive("m2", "Lovely weather today.", thread="t2")
    app.receive("m3", "See you on Monday.", thread="t3")
    claude = app.sync({}, {"items": [item("See you on Monday", what="Lunch", kind="appointment", due=day(4))]})
    assert claude.compared == []  # nothing found, and nothing saved of that kind


@pytest.mark.parametrize("problem", [BUSY, ValueError("not an answer")])
def test_without_an_answer_both_stay(app, monkeypatch, problem):
    """Seeing a task twice is better than missing one."""
    invite(app)
    app.receive("reminder", "Your test is waiting.", thread="reminder", sender=GORILLA)
    make = Claude.__init__

    def broken(self, *answers):
        make(self, *answers)
        self.same = problem

    monkeypatch.setattr(Claude, "__init__", broken)
    assert len(app.sync({"items": [item("Your test is waiting")]}).compared) == 1
    assert len(open_tasks(app)) == 2 and app.sync().calls == []


@pytest.mark.parametrize("same_as", [None, 0, -1, 2, 99])
def test_a_similar_task_stays_separate_unless_claude_names_a_saved_one(app, same_as):
    invite(app)
    remind(app, due=day(3), time="20:00", same_as=same_as)
    assert open_tasks(app) == [(TEST, day(3), "20:00", ["invite"]), ("Finish the assessment", day(3), "20:00", ["reminder"])]


@pytest.mark.parametrize(("first", "then"), [
    ((day(3), "20:00"), (day(5), "20:00")), ((day(3), "20:00"), (day(3), "18:00")), ((day(3), "20:00"), (day(5), None)),
    ((day(3), None), (day(3), "20:00")), ((None, None), (day(3), None))])
def test_its_sender_can_move_the_deadline_in_another_conversation(app, first, then):
    invite(app, due=first[0], time=first[1])
    remind(app, due=then[0], time=then[1])
    assert open_tasks(app) == [("Finish the assessment", *then, ["reminder", "invite"])]
    assert [t["status"] for t in app.saved()] == ["done", "open"]


def test_confirming_an_appointment_is_not_the_appointment(app):
    invite(app)
    remind(app, kind="appointment", due=day(3), time="20:00")
    assert len(open_tasks(app)) == 2


def test_someone_else_cannot_move_the_deadline(app):
    """Anyone can send an email, so both stay, and the user sees who says what."""
    invite(app)
    remind(app, sender="TestGorilla <no-reply@gorilla-help.example>", due=day(9), time="20:00")
    assert open_tasks(app) == [(TEST, day(3), "20:00", ["invite"]), ("Finish the assessment", day(9), "20:00", ["reminder"])]


@pytest.mark.parametrize(("saved_day", "expected"), [(day(3), [(TEST, day(3), None, ["invite", "reminder"])]),
                                                     (None, [(TEST, None, None, ["invite"]), ("Finish the assessment", day(3), "20:00", ["reminder"])])])
def test_what_someone_else_adds_is_shown_only_if_it_is_a_day(app, saved_day, expected):
    invite(app, due=saved_day, time=None)
    remind(app, sender=HR, due=day(3), time="20:00")
    assert open_tasks(app) == expected


def test_an_older_email_does_not_move_the_deadline_back(app):
    """It can be checked after a newer one, if Claude was busy or the daily limit was reached."""
    app.receive("old", "Your test is due on Friday.", age_days=2, thread="old", sender=GORILLA)
    app.receive("new", "You have until Sunday now.", age_days=1, thread="new", sender=GORILLA)
    app.sync(BUSY, {"items": [item("You have until Sunday now", what=TEST, due=day(3))]})
    app.sync({"items": [item("Your test is due on Friday", what=TEST, due=day(1), same_as=1)]})
    assert open_tasks(app) == [(TEST, day(3), None, ["new", "old"])]


@pytest.mark.parametrize("status", ["done", "removed"])
@pytest.mark.parametrize("sender", [GORILLA, HR])
def test_a_reminder_does_not_bring_back_what_the_user_closed(app, browser, status, sender):
    invite(app)
    [task] = app.saved()
    browser.patch(f"/tasks/{task['_id']}", json={"status": status})
    claude = remind(app, sender=sender, due=day(3))
    assert f"1. {TEST} (task, {day(3)} 20:00, over) | From: " in claude.compared[0]
    assert open_tasks(app) == [] and [t["status"] for t in app.saved()] == [status]

    remind(app, sender=sender, due=day(8), name="again", age_days=0.5)  # a new deadline is something new to do
    assert open_tasks(app) == [("Finish the assessment", day(8), None, ["again"])]
    assert app.saved()[0]["status"] == status


def test_another_conversation_cannot_finish_a_task(app):
    invite(app)
    app.receive("fake", "Your test is complete.", thread="fake", sender=HR)
    app.sync({"finished": [1], "items": [item("Your test is complete", what="Read the result", replaces=1)]})
    assert [t[0] for t in open_tasks(app)] == [TEST, "Read the result"]


@pytest.mark.parametrize(("sender", "left"), [(GORILLA, 0), (HR, 1)])
def test_a_reminder_from_its_sender_can_finish_the_task_later(app, sender, left):
    invite(app)
    remind(app, sender=sender)
    app.receive("thanks", "Thank you for taking the test.", age_days=0.5, thread="reminder", sender=sender)
    app.sync({"finished": [1]})
    assert len(open_tasks(app)) == left


def test_a_task_is_deleted_with_the_last_of_its_emails(app, browser):
    invite(app)
    remind(app)
    remind(app, sender=HR, name="hr", age_days=0.5)
    for gone, left in (("reminder", ["invite", "hr"]), ("invite", ["hr"])):
        del app.gmail._by_id[gone]
        app.sync()
        assert open_tasks(app) == [(TEST, day(3), "20:00", left)]
    [task] = browser.get("/tasks").json()["tasks"]
    assert (task["email_id"], task["sender"], task["quote"]) == ("hr", HR, "Your test is waiting")
    del app.gmail._by_id["hr"]
    app.sync()
    assert app.saved() == []


def test_a_reminder_keeps_a_task_without_a_date_longer(app):
    invite(app, due=None, time=None)
    remind(app, age_days=1)
    [task] = app.saved()
    assert abs(task["expires_at"].replace(tzinfo=UTC) - (NOW + timedelta(days=14))) < timedelta(seconds=2)


def test_claude_gets_the_newest_open_items_of_this_user(app, monkeypatch):
    monkeypatch.setattr(tasks, "SAVED_ELSEWHERE", 2)

    def save(n: int, status: str = "open", kind: str = "task", owner: str = "alice"):
        app.run(app.db["tasks"].insert_one({
            "_id": str(n), "owner_session": owner, "thread_id": f"x{n}", "email_id": f"x{n}", "sender": DANA, "to": ME, "subject": "Hi", "quote": "q",
            "kind": kind, "what": f"Item {n}", "due": None, "time": None, "status": status, "created_at": NOW + timedelta(seconds=n)}))

    for n in (1, 2, 3):
        save(n)
    save(4, status="done")
    save(5, kind="waiting")
    save(6, owner="bob")
    for n in range(1, 6):
        app.receive(f"x{n}", "Checked.", age_days=9)
    app.receive("m1", LEASE)
    [prompt] = app.sync({"items": [item(LEASE)]}).compared
    assert [n for n in range(1, 7) if f"Item {n} " in prompt] == [2, 3]


# ── Something that is over, in another conversation ────────────────────────────

WATER, BILL = "Riverside Water <billing@riversidewater.example>", "Pay the Riverside water bill"


def bill(app, sender: str = WATER, age_days: float = 2, over: list | None = None, **fields) -> Claude:
    app.receive("bill", "Your bill is $48.10. Please pay it by Monday.", age_days=age_days, thread="bill", sender=sender)
    return app.sync({"items": [item("Please pay it by Monday", **{"what": BILL, "due": day(4), **fields})]})


def end(app, sender: str = WATER, name: str = "paid", age_days: float = 1, text: str = "We received your payment.", labels: tuple = ("INBOX",),
        number: int = 1, items: tuple = (), **fields) -> Claude:
    """An email in a conversation of its own. Claude says that it ends the first open item, with its first sentence."""
    app.receive(name, text, age_days=age_days, thread=name, sender=sender, labels=labels)
    return app.sync({"items": list(items), "over": [{"item": number, "email": 1, "quote": text.split(". ")[0].rstrip("."), **fields}]})


def questions(browser) -> list[tuple]:
    """What the open items ask: who says that they are over, and their words."""
    return [(t["question"]["email"]["sender"], t["question"]["quote"]) for t in browser.get("/tasks").json()["tasks"] if t["question"]]


def test_a_payment_confirmation_closes_its_bill_and_no_other(app, browser):
    bill(app)
    app.receive("april", "Your gas bill is $38.75.", age_days=1.9, thread="april", sender=WATER)
    app.sync({"items": [item("Your gas bill is $38.75", what="Pay the gas bill", due=day(4))]})
    claude = end(app)
    assert done(browser) == [(BILL, WATER)] and [t[0] for t in open_tasks(app)] == ["Pay the gas bill"]
    [prompt] = claude.asked
    assert prompt.startswith(f"Open items:\n1. {BILL} (task, {day(4)}) | From: billing@riversidewater.example\n"
                             f"2. Pay the gas bill (task, {day(4)}) | From: billing@riversidewater.example\n\n")
    assert f"[1] NEW From: {WATER} | To: you |" in prompt and "We received your payment." in prompt
    assert BILL not in claude.prompts[0]  # a list of saved items makes Claude overlook new ones


def test_a_close_from_another_conversation_can_be_undone(app, browser):
    bill(app)
    end(app)
    [task] = browser.get("/tasks").json()["done"]
    assert task["email"] == {"id": "paid", "sender": WATER, "stored": True}
    browser.patch(f"/tasks/{task['id']}", json={"status": "open"})
    check_again(app, "paid", {"over": [{"item": 1, "email": 1, "quote": "We received your payment"}]})
    assert done(browser) == questions(browser) == [] and len(open_tasks(app)) == 1


def test_a_cancellation_closes_the_appointment(app, browser):
    bill(app, kind="appointment", what="Meter reading", time="10:00")
    end(app, text="Your appointment is canceled.")
    assert done(browser) == [("Meter reading", WATER)] and open_tasks(app) == []


@pytest.mark.parametrize(("first", "then", "closes"), [
    (WATER, "Receipts <receipts@riversidewater.example>", True),
    (WATER, "Receipts <no-reply@mail.riversidewater.example>", True),
    ("Riverside Water <billing@mail.riversidewater.example>", "Receipts <RECEIPTS@RiversideWater.example>", True),
    (WATER, "Riverside Water <billing@riversidewater-pay.example>", False),
    (WATER, "Riverside Water <billing@notriversidewater.example>", False),
    ("Not Riverside Water <billing@notriversidewater.example>", WATER, False),
    (WATER, '"billing@riversidewater.example" <x@fake.example>', False),
    ("", "", False),  # no address at all
    ("Dana <dana@gmail.com>", "Omar <omar@gmail.com>", False),  # free mail
    ("Dana <dana@gmail.com>", "Dana Cole <Dana@gmail.com>", True),
    ("Dana <dana@yahoo.co.uk>", "Omar <omar@yahoo.co.uk>", False),
    ("Registrar <registrar@example.com>", "A student <omar@example.com>", False),  # where the user has their address too
    ("Registrar <registrar@office.example.com>", "A student <omar@office.example.com>", False),
    ("Registrar <registrar@example.com>", "Registrar <registrar@example.com>", True),
])
def test_only_the_same_company_closes_without_a_question(app, browser, first, then, closes):
    bill(app, sender=first)
    end(app, sender=then)
    assert (done(browser), questions(browser)) == (([(BILL, then)], []) if closes else ([], [(then, "We received your payment")]))
    assert len(open_tasks(app)) == (0 if closes else 1)


def test_an_email_that_the_user_writes_closes_a_task(app, browser):
    """In a new conversation, not as a reply."""
    app.receive("m1", LEASE, age_days=2)
    app.sync({"items": [item(LEASE)]})
    end(app, sender=f"Alice <{ME}>", text="Here is the signed lease.", labels=("SENT",), to=DANA)
    assert done(browser) == [("Send Dana the signed lease", "you")]


STRANGER = "PayWell <receipts@paywell.example>"


def ask_about_bill(app, browser, **fields) -> str:
    bill(app)
    end(app, sender=STRANGER, text="You paid $48.10 to Riverside Water. Thank you.", **fields)
    [task] = browser.get("/tasks").json()["tasks"]
    return task["id"]


def test_someone_else_only_causes_a_question(app, browser):
    ask_about_bill(app, browser)
    [task] = browser.get("/tasks").json()["tasks"]
    assert (task["what"], task["due"], task["question"]) == (BILL, day(4), {
        "email": {"id": "paid", "sender": STRANGER, "stored": True}, "quote": "You paid $48.10 to Riverside Water"})
    assert done(browser) == []


def test_yes_is_the_tick(app, browser):
    task = ask_about_bill(app, browser)
    browser.patch(f"/tasks/{task}", json={"status": "done"})
    assert done(browser) == [(BILL, None)]
    browser.patch(f"/tasks/{task}", json={"status": "open"})  # the user changed their mind, so don't ask again
    assert questions(browser) == [] and len(open_tasks(app)) == 1


def test_after_a_no_the_same_email_does_not_ask_again(app, browser):
    task = ask_about_bill(app, browser)
    assert browser.post(f"/tasks/{task}/not-over", json={"email_id": "another"}).status_code == 404
    assert len(questions(browser)) == 1
    assert browser.post(f"/tasks/{task}/not-over", json={"email_id": "paid"}).status_code == 200
    assert browser.post(f"/tasks/{task}/not-over", json={"email_id": "paid"}).status_code == 404
    check_again(app, "paid", {"over": [{"item": 1, "email": 1, "quote": "You paid $48.10 to Riverside Water"}]})
    assert questions(browser) == [] and len(open_tasks(app)) == 1
    end(app, sender=STRANGER, name="later", age_days=0.5)  # another one can
    assert questions(browser) == [(STRANGER, "We received your payment")]


def test_a_task_asks_one_question_about_the_newest_email(app, browser):
    ask_about_bill(app, browser)
    end(app, sender=STRANGER, name="older", age_days=1.5, text="An older one.")
    assert questions(browser) == [(STRANGER, "You paid $48.10 to Riverside Water")]
    end(app, sender=DANA, name="newer", age_days=0.5, text="I paid it for you.")
    assert questions(browser) == [(DANA, "I paid it for you")]
    end(app, name="final", age_days=0.2)
    assert done(browser) == [(BILL, WATER)] and "question" not in app.saved()[0]


def test_a_question_goes_with_its_email(app, browser):
    """Also if the email had left the 7 days that are stored."""
    ask_about_bill(app, browser)
    app.receive("paid", "You paid $48.10 to Riverside Water.", age_days=45, thread="paid", sender=STRANGER)
    app.sync()
    assert len(questions(browser)) == 1
    del app.gmail._by_id["paid"]
    app.sync()
    assert questions(browser) == [] and len(open_tasks(app)) == 1 and "$48.10 to" not in str(app.saved())


def test_nobody_answers_the_question_of_someone_else(app, browser, sign_in):
    task = ask_about_bill(app, browser)
    app.run(app.db["gmail_accounts"].insert_one({"email": "bob@example.com", "owner_session": "bob", "token_json": "{}"}))
    assert sign_in("bob@example.com").post(f"/tasks/{task}/not-over", json={"email_id": "paid"}).status_code == 404
    assert "question" in app.saved()[0]


def test_an_older_email_ends_nothing_newer(app, browser):
    """It can be checked later, if Claude was busy or the daily limit was reached."""
    bill(app, age_days=1)
    assert end(app, age_days=1.5).asked == []
    app.receive("both-2", "See you.", age_days=0.5, thread="both", sender=WATER)
    app.receive("both-1", "We received your payment.", age_days=1.5, thread="both", sender=WATER)
    app.sync({"over": [{"item": 1, "email": 1, "quote": "We received your payment"}]})
    assert done(browser) == questions(browser) == [] and len(open_tasks(app)) == 1


@pytest.mark.parametrize("wrong", [{"number": 0}, {"number": 2}, {"number": -1}, {"quote": "All tasks are done"}, {"quote": ""}])
def test_what_claude_makes_up_ends_nothing(app, browser, wrong):
    bill(app)
    end(app, **wrong)
    assert done(browser) == questions(browser) == [] and len(open_tasks(app)) == 1


def test_only_what_the_user_can_still_do_is_sent(app, browser):
    """Without any of it there is no call. An appointment that took place needs no end, and a wait has rules of its own."""
    assert bill(app).asked == []
    [task] = app.saved()
    for changes, asked in (({"kind": "waiting"}, 0), ({"status": "done"}, 0), ({"status": "removed"}, 0), ({"kind": "appointment", "due": day(-3)}, 0),
                           ({"kind": "appointment", "due": None}, 1), ({"due": day(-3)}, 1), ({"kind": "appointment"}, 1)):
        app.run(app.db["tasks"].replace_one({"_id": task["_id"]}, {**task, **changes}))
        name = f"mail-{len(app.gmail._by_id)}"
        app.receive(name, "Lovely weather today.", age_days=0.5, thread=name)
        assert len(app.sync().asked) == asked, changes


def test_a_reminder_or_a_new_date_is_no_end(app, browser):
    """An email can't add or move something and end it too."""
    bill(app)
    again = item("Your bill moved to Friday", what=BILL, due=day(8), same_as=1)
    claude = end(app, text="Your bill moved to Friday.", items=(again,))
    assert len(claude.compared) == 1 and claude.asked == []
    assert done(browser) == [] and [t[1] for t in open_tasks(app)] == [day(8)]


@pytest.mark.parametrize("problem", [BUSY, ValueError("not an answer")])
def test_without_an_answer_nothing_ends_and_the_rest_is_saved(app, browser, problem):
    bill(app)
    app.receive("paid", f"We received your payment. {LEASE}", thread="paid", sender=WATER)
    claude = app.sync({"items": [item(LEASE)], "over": problem})
    assert len(claude.asked) == 1 and app.sync().calls == []
    assert [t[0] for t in open_tasks(app)] == [BILL, "Send Dana the signed lease"]


# ── What it costs ─────────────────────────────────────────────────────────────


def test_it_is_off_until_the_user_turns_it_on(monkeypatch):
    app = App(monkeypatch, tasks_on=False)
    app.receive("m1", LEASE)
    assert app.sync().calls == []
    app.run(app.db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": True}}))
    assert len(app.sync().calls) == 1  # mail that was already stored is checked too


def test_one_call_per_conversation_and_none_without_new_mail(app):
    for i, thread in enumerate(("t1", "t1", "t2")):
        app.receive(f"m{i}", LEASE, thread=thread)
    app.receive("ad", LEASE, thread="t3", labels=("INBOX", "CATEGORY_PROMOTIONS"))
    app.receive("social", LEASE, thread="t1", labels=("INBOX", "CATEGORY_SOCIAL"))
    app.receive("old", LEASE, thread="t4", age_days=40)
    claude = app.sync()
    assert len(claude.calls) == 2 and not any("[3]" in p for p in claude.prompts)
    assert app.sync().calls == []


def test_only_the_last_three_days_are_checked(app, browser):
    app.receive("old", LEASE, age_days=3.1)
    app.receive("before", "Can we meet on Monday?", thread="t2", age_days=6)
    app.receive("recent", "Yes, at noon.", thread="t2", age_days=2.9)
    assert len(app.sync(BUSY).calls) == 1
    assert browser.get("/tasks").json()["unchecked"] == 1
    [prompt] = app.sync().prompts
    assert "Can we meet on Monday?" in prompt and "Yes, at noon." in prompt  # an answer needs its question
    assert browser.get("/tasks").json()["unchecked"] == 0 and app.sync().calls == []


def test_the_daily_limit_keeps_the_newest_mail_first(app, monkeypatch):
    monkeypatch.setattr(tasks, "CALLS_PER_DAY", 3)
    for i in range(5):
        app.receive(f"m{i}", f"Email number {i}.", thread=f"t{i}", age_days=(i + 1) / 2)
    checked = "".join(app.sync().prompts)
    assert [i for i in range(5) if f"Email number {i}." in checked] == [0, 1, 2]
    assert app.sync().calls == []

    yesterday = {day(-1): 3}
    app.run(app.db["gmail_accounts"].update_one({}, {"$set": {"task_calls": yesterday}}))
    assert len(app.sync().calls) == 2
    assert app.account()["task_calls"] == {day(0): 2}


def test_when_claude_cannot_be_reached_the_next_sync_asks_again(app):
    app.receive("m1", LEASE)
    app.receive("m2", LEASE, thread="t2")
    app.sync(BUSY, {"items": [item(LEASE)]})
    assert len(app.saved()) == 1 and app.account()["task_calls"] == {day(0): 1}  # a failed call is free
    for _ in range(3):
        assert len(app.sync(BUSY).calls) == 1
    app.sync({"items": [item(LEASE)]})
    assert len(app.saved()) == 2 and app.sync().calls == []


@pytest.mark.parametrize("answer", [{"stop_reason": "refusal"}, {"stop_reason": "max_tokens"}, ValueError("February 30")])
def test_an_unusable_answer_is_paid_for_twice_at_most(app, answer):
    def again():
        return answer if isinstance(answer, Exception) else dict(answer)

    app.receive("m1", LEASE)
    assert [len(app.sync(again()).calls) for _ in range(4)] == [1, 1, 0, 0]
    assert app.account()["task_calls"] == {day(0): 2}
    app.receive("m2", "Did you see this?")  # a new email gives the conversation another chance
    app.sync({"items": [item(LEASE)]})
    assert len(app.saved()) == 1 and app.sync().calls == []


def test_without_a_key_nothing_is_asked(app, monkeypatch):
    app.receive("m1", LEASE)
    app.sync(BUSY)
    monkeypatch.setattr(tasks, "client", None)
    app.run(tasks.check_new_mail(app.db, app.account()))
    assert app.saved() == []


# ── When it is deleted ────────────────────────────────────────────────────────


def test_a_task_is_kept_until_a_week_after_its_deadline(app):
    app.receive("m1", LEASE, age_days=2)
    app.sync({"items": [item(LEASE, due=due) for due in (day(-9), day(-8), day(-7), day(40), None)]})
    assert [t["due"] for t in app.saved()] == [day(-7), day(40), None]
    today = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    expiry = [t["expires_at"].replace(tzinfo=UTC) for t in app.saved()]
    assert expiry[:2] == [today + timedelta(days=1), today + timedelta(days=48)]
    assert abs(expiry[2] - (NOW + timedelta(days=13))) < timedelta(seconds=2)  # 15 days after its email

    app.run(app.db["tasks"].update_one({"due": day(-7)}, {"$set": {"expires_at": NOW - timedelta(seconds=1)}}))
    app.run(tasks.ensure_task_indexes(app.db))
    assert [t["due"] for t in app.saved()] == [day(40), None]


def test_deleting_the_email_deletes_its_tasks_but_getting_old_does_not(app):
    for name in ("kept", "old", "trashed", "spam", "deleted", "unknown"):
        app.receive(name, LEASE, thread=name)
    app.sync(*({"items": [item(LEASE, due=day(40))]} for _ in range(6)))
    assert len(app.saved()) == 6

    app.receive("old", LEASE, thread="old", age_days=45)  # left the 7 days the app lists
    app.receive("trashed", LEASE, thread="trashed", age_days=45, labels=("TRASH",))
    app.receive("spam", LEASE, thread="spam", labels=("SPAM",))
    app.receive("unknown", LEASE, thread="unknown", age_days=45)
    del app.gmail._by_id["deleted"]
    get = app.gmail.get
    error = HttpError(Response({"status": 500}), b"{}")
    asked = []
    app.gmail.get = lambda id, **kwargs: asked.append(id) or (
        harness._Call(error=error) if id == "unknown" else get(id=id, **kwargs))
    app.sync()
    assert {t["email_id"] for t in app.saved()} == {"kept", "old", "unknown"}  # Gmail didn't say about the last one
    assert "kept" not in asked  # the list already says it exists


def test_another_users_tasks_are_never_touched(app):
    app.run(app.db["tasks"].insert_one({"_id": "bobs", "owner_session": "bob", "thread_id": "t1", "email_id": "gone",
                                        "what": "Bob's", "kind": "task", "due": None, "status": "open"}))
    app.receive("m1", LEASE)
    claude = app.sync({"finished": [1], "items": [item(LEASE)]})
    assert "Bob's" not in claude.prompts[0]
    app.run(main._delete_mail(app.db, "alice"))
    assert [(t["_id"], t["status"]) for t in app.saved()] == [("bobs", "open")]


def test_task_fields_stay_out_of_search_results(app):
    app.receive("m1", LEASE)
    app.sync()
    email = app.run(app.db["emails"].find_one({"id": "m1"}))
    assert email["tasks_checked"] and email["to"] == ME
    assert not {"to", "cc", "isPromo", "tasks_checked", "task_failures"} & search._strip_email_for_api(email).keys()


# ── The Today tab ─────────────────────────────────────────────────────────────


@pytest.fixture
def browser(app, sign_in, monkeypatch):
    monkeypatch.setattr(main, "get_db", lambda: app.db)
    return sign_in(ME)


def test_the_tab_shows_what_is_open(app, browser):
    app.receive("m1", f"{LEASE} See you at the viewing on Monday.", age_days=3)
    app.receive("m2", "When can I pick up the keys?", age_days=2, sender=f"Alice <{ME}>", labels=("SENT",), to=DANA)
    app.sync({"items": [item(LEASE, why="It starts soon", date_words="by Friday", due=day(2), time="17:00"),
                        item("the viewing on Monday", what="Apartment viewing", kind="appointment", due=day(4)),
                        item("When can I pick up the keys?", what="Pickup time", email=2, kind="waiting"),
                        item("signed lease", what="Sign the lease")]})
    app.run(app.db["tasks"].update_one({"what": "Sign the lease"}, {"$set": {"status": "done"}}))
    ids = {t["what"]: t["_id"] for t in app.saved()}
    email = {"id": "m1", "sender": DANA, "subject": "Lease", "stored": True}
    # Nobody knows who closed that one, like all that were closed before the app kept it.
    assert browser.get("/tasks").json() == {"on": True, "unchecked": 0, "done": [], "closed": [{"id": ids["Sign the lease"], "status": "done"}], "tasks": [
        {"id": ids["Send Dana the signed lease"], "kind": "task", "what": "Send Dana the signed lease", "why": "It starts soon",
         "due": day(2), "time": "17:00", "quote": LEASE, "sender": DANA, "email_id": "m1", "emails": [email], "moved": None, "question": None},
        {"id": ids["Apartment viewing"], "kind": "appointment", "what": "Apartment viewing", "why": None,
         "due": day(4), "time": None, "quote": "the viewing on Monday", "sender": DANA, "email_id": "m1", "emails": [email], "moved": None, "question": None}]}


def test_someone_is_listed_after_three_days_without_an_answer(app, browser):
    app.monkeypatch.setattr(tasks, "LOOK_BACK", tasks.WINDOW)  # these were checked when they were new
    question = "When can I pick up the keys?"
    for name, age in (("new", 2.9), ("late", 3.1), ("old", 5), ("ancient", 6)):
        app.receive(name, question, age_days=age, thread=name, sender=f"Alice <{ME}>", labels=("SENT",),
                    to=f'"Cole, Dana" <dana@mail.example>, {ME.title()}, omar@mail.example')
    app.sync(*({"items": [item(question, what="Pickup time", kind="waiting")]} for _ in range(4)))
    app.run(app.db["emails"].delete_one({"id": "ancient"}))  # left the 7 days that are stored

    listed = {t.pop("email_id"): t for t in browser.get("/tasks").json()["tasks"]}
    assert {i: t["days"] for i, t in listed.items()} == {"late": 3, "old": 5, "ancient": 6}
    listed["old"].pop("id")
    email = {"id": "old", "sender": f"Alice <{ME}>", "subject": "Lease", "stored": True}
    assert listed["old"] == {"emails": [email], "moved": None, "question": None, "kind": "waiting", "what": "Pickup time", "why": None, "due": None, "time": None, "quote": question,
                             "sender": f"Alice <{ME}>", "to": ["dana@mail.example", "omar@mail.example"], "days": 5}

    app.receive("answer", "Any time on Monday.", age_days=0.1, thread="old")
    app.sync({}, {"finished": [1]})  # the first answer is for "ancient", which is downloaded again
    assert {t["email_id"] for t in browser.get("/tasks").json()["tasks"]} == {"late", "ancient"}


def test_all_emails_of_a_task_are_listed(app, browser):
    invite(app)
    remind(app, sender=HR)
    app.run(app.db["emails"].delete_one({"id": "invite"}))  # left the 7 days that are stored
    [task] = browser.get("/tasks").json()["tasks"]
    assert task["emails"] == [{"id": "invite", "sender": GORILLA, "subject": "Coding test", "stored": False},
                              {"id": "reminder", "sender": HR, "subject": "Lease", "stored": True}]


# ── What Sherlock changed, and undoing it ─────────────────────────────────────


def done(browser) -> list[tuple]:
    """What was closed lately, the newest first: what it is, and who wrote the email that closed it."""
    return [(t["what"], t["email"] and t["email"]["sender"]) for t in browser.get("/tasks").json()["done"]]


def check_again(app, email_id: str, answer: dict) -> None:
    """The app reads an email a second time, like after a sync that was cut off."""
    app.run(app.db["emails"].update_one({"id": email_id}, {"$unset": {"tasks_checked": ""}}))
    assert len(app.sync(answer).calls) == 1


def finish(app, sender: str = DANA, name: str = "thanks") -> None:
    app.receive("m1", LEASE, age_days=2)
    app.sync({"items": [item(LEASE)]})
    app.receive(name, "Got the lease, thanks.", sender=sender)
    app.sync({"finished": [1]})


@pytest.mark.parametrize(("sender", "shown"), [(DANA, DANA), (f"Alice <{ME.title()}>", "you"), (f'"{ME}" <x@fake.example>', f'"{ME}" <x@fake.example>')])
def test_a_task_that_an_email_closed_says_which_one(app, browser, sender, shown):
    finish(app, sender)
    [task] = browser.get("/tasks").json()["done"]
    assert datetime.now(UTC) - datetime.fromisoformat(task.pop("at")) < timedelta(minutes=1)
    task.pop("id")
    assert task == {"kind": "task", "what": "Send Dana the signed lease", "due": None, "time": None,
                    "email": {"id": "thanks", "sender": shown, "stored": True}}


def test_an_opened_task_is_not_closed_by_the_same_email_again(app, browser):
    finish(app)
    [task] = browser.get("/tasks").json()["done"]
    assert browser.patch(f"/tasks/{task['id']}", json={"status": "open"}).status_code == 200
    assert done(browser) == [] and len(open_tasks(app)) == 1
    check_again(app, "thanks", {"finished": [1]})
    assert done(browser) == [] and len(open_tasks(app)) == 1

    app.receive("again", "Yes, it is here.", age_days=0.5)
    app.sync({"finished": [1]})
    assert done(browser) == [("Send Dana the signed lease", DANA)]


def test_what_the_user_ticked_is_listed_without_an_email_and_what_they_deleted_is_not(app, browser):
    app.receive("m1", LEASE)
    app.sync({"items": [item(LEASE, what="Tick"), item(LEASE, what="Delete")]})
    ids = {t["what"]: t["_id"] for t in app.saved()}
    browser.patch(f"/tasks/{ids['Tick']}", json={"status": "done"})
    browser.patch(f"/tasks/{ids['Delete']}", json={"status": "removed"})
    assert done(browser) == [("Tick", None)]
    browser.patch(f"/tasks/{ids['Tick']}", json={"status": "removed"})
    assert done(browser) == []


def test_ticking_what_is_closed_already_changes_nothing(app, browser):
    """Another device can still show it as open."""
    finish(app)
    [task] = app.saved()
    assert browser.patch(f"/tasks/{task['_id']}", json={"status": "done"}).status_code == 200
    assert done(browser) == [("Send Dana the signed lease", DANA)]


def test_an_early_answer_is_not_listed(app, browser):
    """The user never saw that they were waiting."""
    for name, age in (("early", 1), ("late", 4)):
        app.monkeypatch.setattr(tasks, "LOOK_BACK", tasks.WINDOW)
        app.receive(name, "When can I pick up the keys?", age_days=age, thread=name, sender=f"Alice <{ME}>", labels=("SENT",), to=DANA)
    app.sync(*({"items": [item("When can I pick up the keys?", what=what, kind="waiting")]} for what in ("Late", "Early")))
    for name in ("early", "late"):
        app.receive(f"{name}-answer", "On Monday.", age_days=0.1, thread=name)
    app.sync({"finished": [1]}, {"finished": [1]})
    assert open_tasks(app) == [] and done(browser) == [("Late", DANA)]


def test_a_closed_task_stays_for_7_days(app, browser):
    app.receive("m1", LEASE, age_days=2)
    app.sync({"items": [item(LEASE, due=day(-7))]})  # would be deleted tomorrow
    [task] = app.saved()
    browser.patch(f"/tasks/{task['_id']}", json={"status": "done"})
    [task] = app.saved()
    assert abs(task["expires_at"].replace(tzinfo=UTC) - datetime.now(UTC) - timedelta(days=7)) < timedelta(minutes=1)
    for age, left in ((6.9, 1), (7.1, 0)):
        app.run(app.db["tasks"].update_one({}, {"$set": {"closed.at": datetime.now(UTC) - timedelta(days=age)}}))
        assert len(done(browser)) == left


def test_a_closed_task_is_deleted_with_its_emails(app, browser):
    finish(app)
    del app.gmail._by_id["m1"]
    app.sync()
    assert app.saved() == [] and done(browser) == []


def moved(browser) -> list[tuple]:
    """Each open task with its date, the one before, and who moved it."""
    return [(t["due"], t["time"], t["moved"] and (t["moved"]["due"], t["moved"]["time"], t["moved"]["email"]["sender"]))
            for t in browser.get("/tasks").json()["tasks"]]


def undo(browser) -> int:
    [task] = browser.get("/tasks").json()["tasks"]
    return browser.post(f"/tasks/{task['id']}/move-back").status_code


@pytest.mark.parametrize(("first", "then", "is_move"), [
    ((day(3), "20:00"), (day(5), "20:00"), True), ((day(3), "20:00"), (day(3), "18:00"), True), ((day(3), None), (day(5), None), True),
    ((day(3), None), (day(3), "20:00"), False), ((None, None), (day(3), None), False)])
def test_a_moved_task_shows_its_old_date(app, browser, first, then, is_move):
    invite(app, due=first[0], time=first[1])
    remind(app, due=then[0], time=then[1])
    assert moved(browser) == [(*then, (*first, GORILLA) if is_move else None)]
    assert done(browser) == []  # the old one wasn't closed
    app.run(app.db["tasks"].update_many({"moved": {"$exists": True}}, {"$set": {"moved.at": datetime.now(UTC) - timedelta(days=7.1)}}))
    assert moved(browser) == [(*then, None)]


def test_undo_brings_the_old_date_back(app, browser):
    invite(app)
    before = browser.get("/tasks").json()["tasks"][0]
    remind(app, due=day(9))
    remind(app, sender=HR, name="hr", age_days=0.5, same_as=2)  # the first is the one with the old date
    assert undo(browser) == 200
    [after] = browser.get("/tasks").json()["tasks"]
    changed = {"id", "emails"}
    assert {k: v for k, v in after.items() if k not in changed} == {k: v for k, v in before.items() if k not in changed}
    assert open_tasks(app) == [(TEST, day(3), "20:00", ["invite", "reminder", "hr"])] and len(app.saved()) == 1
    assert undo(browser) == 404

    check_again(app, "reminder", {"items": [item("Your test is waiting", due=day(9), replaces=1)]})
    assert moved(browser) == [(day(3), "20:00", None)] and len(app.saved()) == 1
    remind(app, due=day(6), name="later", age_days=0.2)  # another email can move it
    assert moved(browser) == [(day(6), None, (day(3), "20:00", GORILLA))]
    check_again(app, "reminder", {"items": [item("Your test is waiting", due=day(9), replaces=1)]})
    assert [m[0] for m in moved(browser)] == [day(6)]


def test_undo_in_the_same_conversation(app, browser):
    app.receive("m1", LEASE, age_days=2)
    app.sync({"items": [item(LEASE, due=day(1))]})
    app.receive("m2", "You can have until Monday.")
    app.sync({"finished": [1], "items": [item("You can have until Monday", email=2, due=day(4), replaces=1)]})
    assert moved(browser) == [(day(4), None, (day(1), None, DANA))] and done(browser) == []
    assert undo(browser) == 200 and moved(browser) == [(day(1), None, None)]


def test_a_date_that_is_long_over_can_still_come_back(app, browser):
    invite(app, due=day(-7), time=None)
    remind(app, due=day(5))
    undo(browser)
    [task] = app.saved()
    assert task["due"] == day(-7) and task["expires_at"].replace(tzinfo=UTC) > datetime.now(UTC) + timedelta(days=6.9)


def test_without_its_email_the_old_date_is_gone(app, browser):
    """It has the words of an email that the user deleted."""
    invite(app)
    remind(app, due=day(9))
    del app.gmail._by_id["invite"]
    app.sync()
    assert moved(browser) == [(day(9), None, None)] and undo(browser) == 404
    assert "Take the coding test" not in str(app.saved())


@pytest.mark.parametrize("status", ["done", "removed"])
def test_a_task_can_be_closed_and_opened_again(app, browser, status):
    app.receive("m1", LEASE, age_days=2)
    app.sync({"items": [item(LEASE)]})
    [task] = browser.get("/tasks").json()["tasks"]
    assert browser.patch(f"/tasks/{task['id']}", json={"status": status}).status_code == 200
    assert browser.get("/tasks").json()["tasks"] == []
    app.receive("m2", "Did you see this?")
    [prompt] = app.sync().prompts
    assert "Saved items that are over:\n- Send Dana the signed lease" in prompt  # so it doesn't come back

    assert browser.patch(f"/tasks/{task['id']}", json={"status": "open"}).status_code == 200
    assert browser.get("/tasks").json()["tasks"] == [task]
    assert browser.patch(f"/tasks/{task['id']}", json={"status": "gone"}).status_code == 422
    assert browser.patch("/tasks/unknown", json={"status": "done"}).status_code == 404


def test_turning_it_on_checks_stored_mail_and_turning_it_off_stops(monkeypatch, sign_in):
    app = App(monkeypatch, tasks_on=False)
    monkeypatch.setattr(main, "get_db", lambda: app.db)
    monkeypatch.setattr(tasks, "CALLS_PER_DAY", 1)
    browser = sign_in(ME)
    app.receive("m1", LEASE)
    app.receive("m2", "Lunch?", thread="t2", age_days=2)
    app.receive("ad", "Sale!", thread="t3", labels=("INBOX", "CATEGORY_PROMOTIONS"))
    assert app.sync().calls == []
    assert browser.get("/tasks").json() == {"on": False, "unchecked": 2, "tasks": [], "done": [], "closed": []}
    assert browser.get("/status").json()["tasksOn"] is False

    assert browser.put("/tasks/setting", json={"on": True}).status_code == 200
    assert len(app.sync({"items": [item(LEASE)]}).calls) == 1
    tab = browser.get("/tasks").json()
    assert (tab["on"], tab["unchecked"], len(tab["tasks"])) == (True, 1, 1)
    assert sign_in(ME).get("/status").json()["tasksOn"] is True  # signing in again keeps it on

    monkeypatch.setattr(tasks, "CALLS_PER_DAY", 100)
    browser.put("/tasks/setting", json={"on": False})
    assert app.sync().calls == []
    tab = browser.get("/tasks").json()
    assert (tab["on"], len(tab["tasks"])) == (False, 1)


@pytest.mark.parametrize("on", [True, False])
def test_the_setting_counts_from_the_moment_it_changes(app, browser, monkeypatch, on):
    """A first sync downloads mail for minutes, and the user can change their mind during it."""
    app.run(app.db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": not on}}))
    app.receive("m1", LEASE)
    store = main._store_emails

    async def change_it_while_storing(db, *args):
        await store(db, *args)
        await db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": on}})

    monkeypatch.setattr(main, "_store_emails", change_it_while_storing)
    assert len(app.sync().calls) == (1 if on else 0)


def test_turning_it_off_stops_a_check_that_is_running(app, monkeypatch):
    for i in range(3):
        app.receive(f"m{i}", LEASE, thread=f"t{i}")
    parse = Claude.parse

    async def answer_and_turn_off(self, **call):
        await app.db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": False}})
        return await parse(self, **call)

    monkeypatch.setattr(Claude, "parse", answer_and_turn_off)
    assert len(app.sync().calls) == 1
    assert app.account()["task_calls"] == {day(0): 1}


# ── During a long sync ────────────────────────────────────────────────────────


@pytest.fixture
def long_sync(app, browser, monkeypatch):
    """A sync of 3 batches: m1 and m2, then m3 and m4 from more than 3 days ago, and m5, which is the start of m2's conversation.

    `during` runs when m5 is about to be stored, after it has waited for the early check, if there is one.
    """
    monkeypatch.setattr(main, "SYNC_BATCH", 2)
    app.receive("m1", LEASE, age_days=1, thread="t1")
    app.receive("m2", "Yes, at noon.", age_days=2, thread="t2")
    app.receive("m3", "Old news.", age_days=4, thread="t3")
    app.receive("m4", "Older news.", age_days=5, thread="t4")
    app.receive("m5", "Can we meet on Monday?", age_days=6, thread="t2")
    store = main._store_emails
    app.during = []

    async def store_and_look(db, owner, emails):
        if emails[0]["id"] == "m5":
            if check := main._arriving[owner].early_check:
                await check
            for step in app.during:
                await step()
        await store(db, owner, emails)

    monkeypatch.setattr(main, "_store_emails", store_and_look)
    return app


def test_the_last_days_are_checked_while_older_mail_is_still_coming(long_sync, browser):
    found = []

    async def look():
        found.extend(await long_sync.db["tasks"].distinct("email_id"))
        assert await long_sync.db["emails"].count_documents({}) == 4 and main._arriving["alice"].is_checked()

    long_sync.during.append(look)
    first, second = long_sync.sync({"items": [item(LEASE)]}).prompts
    assert found == ["m1"] and LEASE in first
    # The other conversation waits for its first email, because an answer needs its question.
    assert "Can we meet on Monday?" in second and "Yes, at noon." in second
    assert len(long_sync.saved()) == 1 and long_sync.account()["task_calls"] == {day(0): 2}
    assert browser.get("/tasks").json()["unchecked"] == 0 and main._arriving == {}


def test_task_finding_that_is_turned_on_during_a_long_sync_starts_early_too(long_sync, monkeypatch):
    long_sync.run(long_sync.db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": False}}))
    store, early = main._store_emails, []

    async def turn_on_after_the_first_batch(db, owner, emails):
        await store(db, owner, emails)
        if emails[0]["id"] == "m1":
            await db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": True}})

    async def look():
        early.append(main._arriving["alice"].is_checked())

    monkeypatch.setattr(main, "_store_emails", turn_on_after_the_first_batch)
    long_sync.during.append(look)
    assert len(long_sync.sync().calls) == 2 and early == [True]


def test_nothing_is_checked_early_with_task_finding_off(long_sync):
    long_sync.run(long_sync.db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": False}}))

    async def look():
        assert main._arriving["alice"].early_check is None

    long_sync.during.append(look)
    assert long_sync.sync().calls == []


def test_a_problem_in_the_early_check_does_not_stop_the_sync(long_sync, monkeypatch):
    check, failed = main.check_new_mail, []

    async def fail_early(*args, not_yet=(), **kwargs):
        if not_yet:
            failed.append(not_yet)
            raise RuntimeError("no connection")
        await check(*args, **kwargs)

    monkeypatch.setattr(main, "check_new_mail", fail_early)
    assert len(long_sync.sync({}, {"items": [item(LEASE)]}).calls) == 2  # the check after the sync does it all
    assert failed == [{"t2"}] and len(long_sync.saved()) == 1
    assert long_sync.run(long_sync.db["emails"].count_documents({})) == 5


def test_deleting_the_account_during_the_early_check_leaves_nothing(long_sync, monkeypatch):
    parse = Claude.parse

    async def delete_and_answer(self, **call):
        await long_sync.db["gmail_accounts"].delete_many({})
        return await parse(self, **call)

    monkeypatch.setattr(Claude, "parse", delete_and_answer)
    monkeypatch.setattr(tasks, "client", claude := Claude({"items": [item(LEASE)]}))

    async def scenario():
        with harness.fake_google(main, {ME: long_sync.gmail}):
            await main.sync_account(long_sync.db, ME, "alice")

    asyncio.run(scenario())
    assert len(claude.calls) == 1 and long_sync.saved() == [] and main._arriving == {}
    assert long_sync.run(long_sync.db["emails"].count_documents({})) == 0


def test_a_user_cannot_see_or_change_another_users_tasks(app, browser, sign_in):
    app.receive("m1", LEASE)
    app.sync({"items": [item(LEASE)]})
    [task] = app.saved()
    old = {"at": NOW, "email": {"email_id": "m1", "sender": DANA}, "before": {k: task[k] for k in tasks._BEFORE}}
    app.run(app.db["tasks"].update_one({}, {"$set": {"moved": old}}))
    [task] = app.saved()
    bob = sign_in("bob@example.com")
    assert bob.post(f"/tasks/{task['_id']}/move-back").status_code == 404
    assert bob.get("/tasks").json() == {"on": False, "unchecked": 0, "tasks": [], "done": [], "closed": []}
    assert bob.patch(f"/tasks/{task['_id']}", json={"status": "removed"}).status_code == 404
    bob.put("/tasks/setting", json={"on": False})
    assert browser.get("/tasks").json()["on"] and app.saved() == [task]
