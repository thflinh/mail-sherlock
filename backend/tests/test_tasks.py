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
    """Plays one answer per call: fields of the answer, or an exception. With none left, it finds nothing."""

    def __init__(self, *answers):
        self.answers, self.calls, self.messages = list(answers), [], self

    async def parse(self, **call):
        self.calls.append(call)
        answer = self.answers.pop(0) if self.answers else {}
        if isinstance(answer, Exception):
            raise answer
        stopped = answer.pop("stop_reason", "end_turn")
        return SimpleNamespace(stop_reason=stopped, parsed_output=tasks._Answer(**{"finished": [], "items": [], **answer}))

    @property
    def prompts(self) -> list[str]:
        return [c["messages"][0]["content"] for c in self.calls]


def item(quote: str, what: str = "Send Dana the signed lease", email: int = 1, **fields) -> dict:
    return {"kind": "task", "email": email, "quote": quote, "what": what, "why": None, "date_words": None,
            "due": None, "time": None, "replaces": None, **fields}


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
    app.receive("before", "Can we meet on Monday?", thread="t2", age_days=10)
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
    assert abs(expiry[2] - (NOW + timedelta(days=13))) < timedelta(seconds=2)  # with its email

    app.run(app.db["tasks"].update_one({"due": day(-7)}, {"$set": {"expires_at": NOW - timedelta(seconds=1)}}))
    app.run(tasks.ensure_task_indexes(app.db))
    assert [t["due"] for t in app.saved()] == [day(40), None]


def test_deleting_the_email_deletes_its_tasks_but_getting_old_does_not(app):
    for name in ("kept", "old", "trashed", "spam", "deleted", "unknown"):
        app.receive(name, LEASE, thread=name)
    app.sync(*({"items": [item(LEASE, due=day(40))]} for _ in range(6)))
    assert len(app.saved()) == 6

    app.receive("old", LEASE, thread="old", age_days=45)  # left the 14 days the app lists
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
    assert browser.get("/tasks").json() == {"on": True, "unchecked": 0, "closed": [{"id": ids["Sign the lease"], "status": "done"}], "tasks": [
        {"id": ids["Send Dana the signed lease"], "kind": "task", "what": "Send Dana the signed lease", "why": "It starts soon",
         "due": day(2), "time": "17:00", "quote": LEASE, "sender": DANA, "email_id": "m1"},
        {"id": ids["Apartment viewing"], "kind": "appointment", "what": "Apartment viewing", "why": None,
         "due": day(4), "time": None, "quote": "the viewing on Monday", "sender": DANA, "email_id": "m1"}]}


def test_someone_is_listed_after_three_days_without_an_answer(app, browser):
    app.monkeypatch.setattr(tasks, "LOOK_BACK", tasks.WINDOW)  # these were checked when they were new
    question = "When can I pick up the keys?"
    for name, age in (("new", 2.9), ("late", 3.1), ("old", 12), ("ancient", 13)):
        app.receive(name, question, age_days=age, thread=name, sender=f"Alice <{ME}>", labels=("SENT",),
                    to=f'"Cole, Dana" <dana@mail.example>, {ME.title()}, omar@mail.example')
    app.sync(*({"items": [item(question, what="Pickup time", kind="waiting")]} for _ in range(4)))
    app.run(app.db["emails"].delete_one({"id": "ancient"}))  # left the 14 days that are stored

    listed = {t.pop("email_id"): t for t in browser.get("/tasks").json()["tasks"]}
    assert {i: t["days"] for i, t in listed.items()} == {"late": 3, "old": 12, "ancient": 14}
    listed["old"].pop("id")
    assert listed["old"] == {"kind": "waiting", "what": "Pickup time", "why": None, "due": None, "time": None, "quote": question,
                             "sender": f"Alice <{ME}>", "to": ["dana@mail.example", "omar@mail.example"], "days": 12}

    app.receive("answer", "Any time on Monday.", age_days=0.1, thread="old")
    app.sync({"finished": [1]})
    assert {t["email_id"] for t in browser.get("/tasks").json()["tasks"]} == {"late", "ancient"}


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
    assert browser.get("/tasks").json() == {"on": False, "unchecked": 2, "tasks": [], "closed": []}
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
    monkeypatch.setattr(tasks, "CALLS_AT_ONCE", 1)
    for i in range(3):
        app.receive(f"m{i}", LEASE, thread=f"t{i}")
    parse = Claude.parse

    async def answer_and_turn_off(self, **call):
        await app.db["gmail_accounts"].update_one({}, {"$set": {"tasks_on": False}})
        return await parse(self, **call)

    monkeypatch.setattr(Claude, "parse", answer_and_turn_off)
    assert len(app.sync().calls) == 1
    assert app.account()["task_calls"] == {day(0): 1}


def test_a_user_cannot_see_or_change_another_users_tasks(app, browser, sign_in):
    app.receive("m1", LEASE)
    app.sync({"items": [item(LEASE)]})
    [task] = app.saved()
    bob = sign_in("bob@example.com")
    assert bob.get("/tasks").json() == {"on": False, "unchecked": 0, "tasks": [], "closed": []}
    assert bob.patch(f"/tasks/{task['_id']}", json={"status": "removed"}).status_code == 404
    bob.put("/tasks/setting", json={"on": False})
    assert browser.get("/tasks").json()["on"] and app.saved() == [task]
