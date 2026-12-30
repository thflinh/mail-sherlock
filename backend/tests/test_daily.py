"""The daily message: what it says, when it comes, and that there is one a day."""

import asyncio
import contextlib
import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import agent
import agent_search
import email_scope
import pytest
import tasks
from evals import harness
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient
from test_chat_replies import FakeClaude as QuickClaude
from test_tasks import Claude, item

main = harness.import_main()
START_SYNC = main.start_sync  # the sign_in fixture replaces it
ME, DANA = "alex@example.com", "Dana Cole <dana@mail.example>"
SATURDAY = date(2026, 12, 26)
NEW_YORK = -5 * 60
SEEN = datetime(2026, 12, 24, tzinfo=UTC)  # before the first message in these tests


class Clock(datetime):
    """The time in the app. It is 10:00 AM in New York on Saturday, December 26, until a test changes it."""

    at: datetime

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz)


class App:
    def __init__(self, db, sign_in):
        self.db, self.sign_in = db, sign_in

    @staticmethod
    def run(awaitable):
        async def wait():
            return await awaitable

        return asyncio.run(wait())

    def user(self, address: str = ME, **account):
        """A browser of a user who has task finding on, and whose mail was checked 5 minutes ago."""
        browser = self.sign_in(address)
        self.account(address, **{"tasks_on": True, "last_sync_at": Clock.at.timestamp() - 300, **account})
        return browser

    def account(self, address: str = ME, **changes) -> dict:
        if changes:
            self.run(self.db["gmail_accounts"].update_one({"email": address}, {"$set": changes}))
        return self.run(self.db["gmail_accounts"].find_one({"email": address}))

    def email(self, email_id: str, sender: str = DANA, address: str = ME, age_days: float = 1, **fields):
        self.run(self.db["emails"].insert_one({
            "id": email_id, "owner_session": self.account(address)["owner_session"], "accountEmail": address, "sender": sender,
            "subject": f"About {email_id}", "snippet": "Hi Alex", "message_timestamp": Clock.at - timedelta(days=age_days),
            "date": "Fri, 25 Dec 2026 10:00:00 -0500", "isUnread": True, "hasAttachment": False, "isPromo": False, "tasks_checked": True,
            **fields}))

    def task(self, what: str, days: int | None = 0, time: str | None = None, kind: str = "task", email_id: str = "m1",
             address: str = ME, **fields):
        """Something the app has found, due so many days after Saturday."""
        due = (SATURDAY + timedelta(days=days)).isoformat() if days is not None else None
        self.run(self.db["tasks"].insert_one({
            "_id": what, "owner_session": self.account(address)["owner_session"], "thread_id": "t1", "email_id": email_id,
            "sender": DANA, "to": address, "subject": "Hi", "kind": kind, "what": what, "why": None, "quote": f"Quote: {what}",
            "due": due, "time": time, "status": "open", **fields}))


@pytest.fixture
def app(sign_in, monkeypatch):
    db = AsyncMongoMockClient()["test"]
    monkeypatch.setattr(Clock, "at", datetime(2026, 12, 26, 15, 0, tzinfo=UTC), raising=False)
    for module in (main, tasks, email_scope):
        monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(main, "get_db", lambda: db)
    return App(db, sign_in)


def ask(browser, utc_offset: int = NEW_YORK) -> dict:
    response = browser.post("/chat/daily", json={"utc_offset": utc_offset})
    assert response.status_code == 200, response.text
    return response.json()


def said(browser, utc_offset: int = NEW_YORK) -> str:
    """The text of the message without its greeting."""
    return ask(browser, utc_offset)["message"]["content"].partition("\n\n")[2]


def chat(browser) -> list[dict]:
    return browser.get("/chat/history").json()["messages"]


# ── What it says ──────────────────────────────────────────────────────────────


def test_a_normal_day(app):
    browser = app.user()
    app.email("sent", sender=f"Alex Moore <{ME}>")
    app.task("Return the library book", 2)
    app.task("Pay the electric bill", -2)
    app.task("Send Dana the signed lease")
    app.task("Final interview at Acme", time="10:00", kind="appointment")
    answer = ask(browser)
    assert answer["wait"] is False
    assert answer["message"]["content"] == (
        "Good morning, Alex\n\n"
        "Today: **Final interview at Acme** at 10:00 AM. You also have to **send Dana the signed lease**. "
        "Overdue: **pay the electric bill** (Thu, Dec 24). Coming up: **return the library book** by Mon, Dec 28.")
    assert (answer["message"]["role"], answer["message"]["daily"], answer["message"]["at"]) == ("ai", True, "2026-12-26T15:00:00.000+00:00")
    assert chat(browser) == [answer["message"]]


def test_things_are_in_the_order_of_their_day_and_time(app):
    browser = app.user()
    app.task("Call Bob", 0)
    app.task("Dinner at Nopa", 0, "19:30", kind="appointment")
    app.task("Submit the form", 0, "09:00")
    app.task("Eye exam", 0, "12:05", kind="appointment")
    app.task("RSVP to Maya", 0, "17:00")
    assert said(browser) == (
        "Today you have to **submit the form** by 9:00 AM. You also have **Eye exam** at 12:05 PM. "
        "You also have to **RSVP to Maya** by 5:00 PM. You also have **Dinner at Nopa** at 7:30 PM. You also have to **call Bob**.")


def test_several_things_of_one_kind_are_one_sentence(app):
    browser = app.user()
    app.task("Haircut", 0, "00:15", kind="appointment")
    app.task("Moving day", 0, kind="appointment")
    app.task("Pay rent", -3, "08:00")
    app.task("Dentist", 1, "14:00", kind="appointment")
    app.task("Call Jo, Sam, and Lee", 3, "12:00")
    assert said(browser) == (
        "Today: **Haircut** at 12:15 AM and **Moving day**. Overdue: **pay rent** (Wed, Dec 23, 8:00 AM). "
        "Coming up: **Dentist** on Sun, Dec 27 at 2:00 PM and **call Jo, Sam, and Lee** by Tue, Dec 29 at 12:00 PM.")


def test_only_what_is_due_is_in_it(app):
    browser = app.user()
    app.task("Pay rent", 3)
    app.task("Four days ahead", 4)
    app.task("No date", None)
    app.task("Yesterday's appointment", -1, "10:00", kind="appointment")
    app.task("An answer from Dana", 0, kind="waiting")
    app.task("Ticked", 0, status="done")
    app.task("Removed", 0, status="removed")
    app.run(app.db["events"].insert_one({"_id": "e", "owner_session": app.account()["owner_session"], "title": "Typed in", "date": "2026-12-26"}))
    assert said(browser) == "Coming up: **pay rent** by Tue, Dec 29."


def test_nothing_due(app):
    browser = app.user()
    app.task("Four days ahead", 4)
    assert said(browser) == "Nothing is due in the next 3 days."


@pytest.mark.parametrize(("count", "rest"), [(5, ""), (6, " 1 more is in the Today view."), (8, " 3 more are in the Today view.")])
def test_five_things_are_named_and_the_rest_is_counted(app, count, rest):
    browser = app.user()
    for i in range(count):
        app.task(f"Task {i}", 1, f"1{i}:00")
    app.task("Four days ahead", 4)
    text = said(browser)
    assert text.count("**task ") == 5 and "**task 4** by Sun, Dec 27 at 2:00 PM." in text
    assert text.endswith(f"2:00 PM.{rest}")


def test_overdue_tasks_never_push_out_what_is_due_today(app):
    browser = app.user()
    for i in range(6):
        app.task(f"Old {i}", i - 7)
    app.task("Pay rent", 0)
    assert said(browser) == (
        "Today you have to **pay rent**. Overdue: **old 0** (Sat, Dec 19), **old 1** (Sun, Dec 20), **old 2** (Mon, Dec 21), "
        "and **old 3** (Tue, Dec 22). 2 more are in the Today view.")


def test_the_greeting_fits_the_users_clock_and_name(app):
    for i, (utc_offset, greeting) in enumerate({-181: "Good morning", -180: "Good afternoon", 119: "Good afternoon", 120: "Good evening"}.items()):
        address = f"sam{i}.lee@example.com"
        assert ask(app.user(address), utc_offset)["message"]["content"].startswith(f"{greeting}, Sam{i}\n")


def test_marks_and_line_breaks_in_a_task_cannot_change_the_page(app):
    """The words come from an email, and anyone can send one."""
    browser = app.user()
    app.email("sent", sender=f"**Al[^1]ex** <{ME}>")
    app.task("Pay** [^1]now\n\n# Hi\r\u2028*there* [[^1]^2] [3]")
    assert ask(browser)["message"]["content"] == "Good morning, Alex\n\nToday you have to **pay now # Hi there [2] [3]**."


# ── What Sherlock changed since the last one ──────────────────────────────────


def next_day(app, browser) -> None:
    """The user reads today's message, and a day goes by."""
    assert ask(browser)["message"]
    Clock.at += timedelta(days=1)
    app.account(last_sync_at=Clock.at.timestamp())


def by_sherlock(email_id: str = "m2", hours: float = 5) -> dict:
    return {"at": Clock.at - timedelta(hours=hours), "email": {"email_id": email_id, "sender": DANA}}


def moved_by_sherlock() -> dict:
    return {**by_sherlock(), "before": {"due": "2026-12-29", "time": None}}


def test_what_sherlock_closed_or_moved_is_in_the_next_message(app):
    browser = app.user()
    next_day(app, browser)
    old = {"created_at": SEEN}
    app.email("m2")
    app.email("m3")
    app.task("Send the receipt", status="done", closed=by_sherlock(), **old)
    app.task("Return the book", status="done", closed=by_sherlock("m3", 4), **old)
    app.task("Coding test", 8, "20:00", moved=moved_by_sherlock(), created_at=Clock.at, added_at=SEEN)
    message = ask(browser)["message"]
    assert message["content"].partition("\n\n")[2] == (
        "Nothing is due in the next 3 days. I closed **send the receipt** and **return the book** and moved **coding test** to Sun, Jan 3 at 8:00 PM.")
    assert [r["id"] for r in message["results"]] == ["m2", "m3"] == [c["id"] for c in message["citations"]]
    assert message["context"]["result_ids"] == ["m2", "m3", "m2"]  # one for each thing, so "the second one" is right

    Clock.at += timedelta(days=1)
    app.account(last_sync_at=Clock.at.timestamp())
    assert said(browser) == "Nothing is due in the next 3 days."


def test_only_what_the_user_could_have_missed(app):
    browser = app.user()
    app.task("Before the last message", status="done", closed=by_sherlock(), created_at=SEEN)
    next_day(app, browser)
    app.task("Ticked by the user", status="done", closed={**by_sherlock(), "email": None}, created_at=SEEN)
    app.task("Never seen", status="done", closed=by_sherlock(), created_at=Clock.at - timedelta(hours=6))
    app.task("Never seen, moved", 8, moved=moved_by_sherlock(), created_at=Clock.at - timedelta(hours=6))
    app.task("Opened again", 8, undone=["m2"], created_at=SEEN)
    app.task("An answer from Dana", kind="waiting", status="done", closed=by_sherlock(), created_at=SEEN)
    app.task("Closed long ago", status="done", created_at=SEEN)
    assert said(browser) == "Nothing is due in the next 3 days."


def test_the_first_message_says_nothing_about_changes(app):
    browser = app.user()
    app.task("Send the receipt", status="done", closed=by_sherlock(), created_at=SEEN)
    assert said(browser) == "Nothing is due in the next 3 days."


@pytest.mark.parametrize(("due", "closed", "text"), [
    (4, 1, " I closed **closed 0**."), (4, 2, " I closed **closed 0** and changed 1 more."),
    (5, 1, " I closed or moved 1 thing."), (6, 2, " 1 more is in the Today view. I closed or moved 2 things.")])
def test_five_named_things_in_the_whole_message(app, due, closed, text):
    browser = app.user()
    next_day(app, browser)
    for i in range(due):
        app.task(f"Due {i}", 2, created_at=SEEN)
    for i in range(closed):
        app.task(f"Closed {i}", status="done", closed=by_sherlock(hours=5 - i), created_at=SEEN)
    answer = said(browser)
    assert answer.endswith(f"by Mon, Dec 28.{text}") and answer.count("**") <= 10


# ── One a day ─────────────────────────────────────────────────────────────────

NOTHING = {"wait": False, "message": None}


def test_one_message_a_day_on_all_devices(app):
    laptop, phone = app.user(), app.sign_in(ME)
    app.task("Pay rent", 0)
    first = ask(laptop)["message"]
    assert ask(phone) == ask(laptop) == NOTHING
    assert chat(phone) == [first]  # as it was written, also after the task is ticked
    app.run(app.db["tasks"].update_one({}, {"$set": {"status": "done"}}))
    assert chat(phone) == [first]
    laptop.delete("/chat/history")
    assert ask(laptop) == NOTHING and chat(laptop) == []


def test_two_devices_that_ask_at_the_same_moment_get_one_message(app, monkeypatch):
    laptop, phone = app.user(), app.sign_in(ME)
    write, answers = main.write_message, []

    async def ask_on_the_phone_meanwhile(*args):
        monkeypatch.setattr(main, "write_message", write)
        answers.append(await asyncio.to_thread(ask, phone))
        return await write(*args)

    monkeypatch.setattr(main, "write_message", ask_on_the_phone_meanwhile)
    answers.append(ask(laptop))
    assert [bool(a["message"]) for a in answers] == [True, False]
    assert len(chat(laptop)) == 1


def test_a_new_day_starts_at_midnight_on_the_users_clock(app):
    browser = app.user(last_sync_at=datetime(2026, 12, 28, tzinfo=UTC).timestamp())
    app.task("Pay rent", 1)
    assert said(browser) == "Coming up: **pay rent** by Sun, Dec 27."
    Clock.at = datetime(2026, 12, 27, 4, 59, tzinfo=UTC)
    assert ask(browser) == NOTHING
    Clock.at = datetime(2026, 12, 27, 5, 0, tzinfo=UTC)
    assert said(browser) == "Today you have to **pay rent**."
    assert len(chat(browser)) == 2


def test_a_trip_to_another_time_zone_brings_no_second_message(app):
    browser, tokyo = app.user(), 9 * 60
    assert ask(browser, tokyo)["message"]  # it's already Sunday there
    assert ask(browser, NEW_YORK) == NOTHING
    Clock.at += timedelta(hours=14)
    assert ask(browser, NEW_YORK) == NOTHING  # Sunday in New York


def test_none_without_task_finding(app):
    browser = app.user(tasks_on=False, last_sync_at=0)
    app.task("Pay rent", 0)
    assert ask(browser) == NOTHING and chat(browser) == []
    browser.put("/tasks/setting", json={"on": True})
    app.account(last_sync_at=Clock.at.timestamp())
    assert said(browser) == "Today you have to **pay rent**."


def test_the_message_is_only_for_its_user(app):
    alex, bob = app.user(), app.user("bob@example.com")
    app.task("Pay rent", 0)
    app.email("m1")
    assert said(bob) == "Nothing is due in the next 3 days."
    assert chat(alex) == [] and said(alex) == "Today you have to **pay rent**."
    assert "rent" not in str(chat(bob))


# ── Its settings ──────────────────────────────────────────────────────────────


def choose(browser, on: bool = True, days: str = "all"):
    response = browser.put("/chat/daily/setting", json={"on": on, "days": days})
    assert response.status_code == 200, response.text


def setting(browser) -> dict:
    return browser.get("/status").json()["dailyMessage"]


def test_it_is_on_every_day_until_the_user_changes_that(app):
    laptop, phone, bob = app.user(), app.sign_in(ME), app.user("bob@example.com")
    assert setting(laptop) == setting(bob) == {"on": True, "days": "all"}
    choose(laptop, on=False, days="weekdays")
    assert setting(phone) == {"on": False, "days": "weekdays"}
    assert setting(bob) == {"on": True, "days": "all"} and ask(bob)["message"]


def test_none_while_it_is_off(app, monkeypatch):
    browser, started = app.user(last_sync_at=0), []
    monkeypatch.setattr(main, "start_sync", lambda *_: started.append(1))
    choose(browser, on=False)
    assert ask(browser) == NOTHING and chat(browser) == [] and started == []
    app.account(last_sync_at=Clock.at.timestamp())
    choose(browser)
    assert ask(browser)["message"]  # on the same day
    choose(browser, on=False)
    choose(browser)
    assert ask(browser) == NOTHING and len(chat(browser)) == 1


@pytest.mark.parametrize(("utc", "comes"), [
    (datetime(2026, 12, 26, 4, 59, tzinfo=UTC), True),  # Friday, 11:59 PM in New York
    (datetime(2026, 12, 26, 5, 0, tzinfo=UTC), False),
    (datetime(2026, 12, 28, 4, 59, tzinfo=UTC), False),
    (datetime(2026, 12, 28, 5, 0, tzinfo=UTC), True),  # Monday, 12:00 AM
])
def test_monday_to_friday(app, utc, comes):
    Clock.at = utc
    browser = app.user()
    choose(browser, days="weekdays")
    assert bool(ask(browser)["message"]) == comes
    choose(browser, days="all")
    assert bool(ask(browser)["message"]) != comes  # a free Saturday isn't used up


@pytest.mark.parametrize("body", [{"on": True, "days": "sunday"}, {"on": True}, {"days": "all"}])
def test_other_settings_are_refused(app, body):
    browser = app.user()
    assert browser.put("/chat/daily/setting", json=body).status_code == 422
    assert setting(browser) == {"on": True, "days": "all"}


# ── While mail is still being checked ─────────────────────────────────────────

WAIT = {"wait": True, "message": None}
INCOMPLETE = "Some new mail isn't checked yet."
MINUTE = 60


def test_it_waits_until_this_mornings_mail_is_checked(app, monkeypatch):
    """The server was off over night, so what it has is from yesterday."""
    gmail = harness.FakeGmail([])
    text = "Please send me the signed lease today."
    gmail._by_id["m1"] = harness.to_gmail_message(
        {"id": "m1", "thread": "t1", "account": ME, "age_days": 0.1, "from": DANA, "subject": "Lease", "labels": ["INBOX"], "text": text}, Clock.at)
    list_page = gmail.list
    gmail.list = lambda **kwargs: time.sleep(0.1) or list_page(**kwargs)
    monkeypatch.setattr(tasks, "client", claude := Claude({"items": [item(text, due="2026-12-26")]}))
    monkeypatch.setattr(main, "time", SimpleNamespace(time=lambda: Clock.at.timestamp()))

    @contextlib.asynccontextmanager
    async def no_startup(_app):  # its indexes would delete the sign-in, which is old on the real clock
        yield

    monkeypatch.setattr(main.app.router, "lifespan_context", no_startup)
    with TestClient(main.app) as browser:
        app.sign_in(ME, browser)
        app.account(tasks_on=True, last_sync_at=Clock.at.timestamp() - 9 * 60 * MINUTE)
        monkeypatch.setattr(main, "start_sync", START_SYNC)
        with harness.fake_google(main, {ME: gmail}):
            assert ask(browser) == ask(browser) == WAIT  # it starts a sync, and then that is running
            end = time.perf_counter() + 10
            while browser.get("/status").json()["syncing"]:
                assert time.perf_counter() < end
                time.sleep(0.02)
        assert said(browser) == "Today you have to **send Dana the signed lease**."
    assert len(claude.calls) == 1  # for finding the task, and none for the message


@pytest.mark.parametrize(("minutes_ago", "problem", "waits"), [
    (20, None, False),
    (21, None, True),
    (None, None, True),  # the first sync was cut off
    (600, "Google could not be reached.", False),  # another try would only make the user wait again
    (None, "reconnect", False),
])
def test_when_it_waits(app, monkeypatch, minutes_ago, problem, waits):
    synced = Clock.at.timestamp() - minutes_ago * MINUTE if minutes_ago else None
    browser = app.user(last_sync_at=synced, sync_problem=problem)
    started = []
    monkeypatch.setattr(main, "start_sync", lambda db, email, session_id: started.append(email))
    app.task("Pay rent", 0)
    if waits:
        assert ask(browser) == WAIT and started == [ME] and chat(browser) == []
    else:
        assert said(browser) == "Today you have to **pay rent**." + (f" {INCOMPLETE}" if problem else "")
        assert started == []
        Clock.at += timedelta(hours=1)
        assert ask(browser) == NOTHING and started == []  # nothing to wait for anymore


def test_during_a_long_first_sync_it_waits_only_for_the_last_days(app, monkeypatch):
    browser = app.user(last_sync_at=None)
    monkeypatch.setattr(main, "start_sync", lambda *_: None)
    owner = app.account()["owner_session"]
    app.task("Pay rent", 0)
    check = asyncio.Future(loop=asyncio.new_event_loop())
    monkeypatch.setitem(main._syncs, owner, None)
    monkeypatch.setitem(main._arriving, owner, main._Arriving(since=Clock.at - timedelta(days=4), early_check=check))
    assert ask(browser) == WAIT and browser.get("/status").json()["tasksReady"] is False
    check.set_result(None)
    assert browser.get("/status").json()["tasksReady"] is True
    app.email("m9", tasks_checked=False)  # its conversation isn't all there yet
    assert said(browser) == f"Today you have to **pay rent**. {INCOMPLETE}"


def test_it_says_when_new_mail_is_not_checked(app):
    """After the daily limit of task finding, or when Claude or Gmail didn't answer for some emails."""
    alex, bob = app.user(), app.user("bob@example.com", sync_failed=2)
    app.email("m1", tasks_checked=False)
    assert said(alex) == f"Nothing is due in the next 3 days. {INCOMPLETE}"
    assert said(bob) == f"Nothing is due in the next 3 days. {INCOMPLETE}"


# ── The emails behind it ──────────────────────────────────────────────────────


def test_each_email_is_shown_once_and_follow_ups_count_the_things(app):
    browser = app.user()
    app.email("bank", sender="Your Bank <x@fake.example>")
    app.email("dana")
    app.email("unrelated")
    app.task("Call Dana", 0, email_id="dana")
    app.task("Pay rent", 1, email_id="gone")  # its email isn't stored anymore
    app.task("Sign the lease", 2, email_id="dana")
    app.task("Confirm the transfer", 3, email_id="bank")
    message = ask(browser)["message"]
    assert "**pay rent** by Sun, Dec 27" in message["content"]
    assert [r["id"] for r in message["results"]] == ["dana", "bank"]
    assert message["results"][1] == {
        "id": "bank", "from": "Your Bank <x@fake.example>", "subject": "About bank", "snippet": "Hi Alex", "account": ME,
        "date": "Fri, 25 Dec 2026 10:00:00 -0500", "isUnread": True, "hasAttachment": False}
    assert message["citations"] == [{"n": 1, "id": "dana", "quote": "Quote: Call Dana"}, {"n": 2, "id": "bank", "quote": "Quote: Confirm the transfer"}]
    assert message["mode"] == "answer"
    # The second thing is the rent, although the second email is another one.
    assert message["context"]["result_ids"] == ["dana", "gone", "dana", "bank"] and message["context"]["active_email_id"] is None


def test_the_emails_are_those_of_the_things_it_names(app):
    browser = app.user()
    for i in range(6):
        app.email(f"m{i}", age_days=20 if i == 1 else 1)  # the app may not show mail older than 7 days
        app.task(f"Task {i}", 0, f"1{i}:00", email_id=f"m{i}")
    message = ask(browser)["message"]
    assert [r["id"] for r in message["results"]] == ["m0", "m2", "m3", "m4"]
    assert message["context"]["result_ids"] == ["m0", "m1", "m2", "m3", "m4"]


def test_a_message_about_one_email_can_be_continued_from_it(app):
    browser = app.user()
    app.email("dana")
    app.task("Call Dana", 0, email_id="dana")
    app.task("Sign the lease", 1, email_id="dana")
    assert ask(browser)["message"]["context"]["active_email_id"] == "dana"


def test_a_message_that_names_nothing_leaves_the_list_before_it(app):
    """The page takes the newest context, so an empty one would hide the emails the user just asked for."""
    assert ask(app.user())["message"]["context"] is None


def test_the_page_can_send_the_context_straight_back(app, monkeypatch):
    """The chat ignores a context from another kind of request, and then "the second one" would mean nothing."""
    browser = app.user()
    app.email("dana", body="Please sign the lease.")
    app.email("bank", body="Please confirm the transfer.")
    app.task("Sign the lease", 0, email_id="dana")
    app.task("Confirm the transfer", 1, email_id="bank")
    context = ask(browser)["message"]["context"]
    claude = QuickClaude(["Fine [1]."])

    async def understand(question, history=None, today=None, **_):
        return {**agent_search._fallback(question), "mode": "answer", "kind": "shown", "uses_prior_context": True, "context_ref": "second"}

    monkeypatch.setattr("chat.understand_query_async", understand)
    monkeypatch.setattr(agent, "_client", claude)
    reply = browser.post("/chat", json={"messages": [{"role": "user", "content": "Tell me more about the second one"}], "top_k": 5, "context": context})
    assert '"bank"' in reply.text and '"dana"' not in reply.text.split("result_ids")[0]
    assert "confirm the transfer" in claude.calls[0]["messages"][0]["content"]
