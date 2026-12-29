"""Drafts and proposals through the app: asking changes nothing, the click does, and the chat keeps what was prepared."""

import asyncio
import json
from datetime import UTC, datetime

import action_tools
import agent
import agent_search
import chat
import email_scope
import httpx2
import mail_agent
import mail_tools
import pytest
import tasks
from evals import harness
from evals.run_task_eval import SavedAnswers
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import DuplicateKeyError
from test_chat_replies import FakeClaude as QuickClaude
from test_daily import DANA, ME, NEW_YORK, App, Clock
from test_mail_agent import FakeClaude, text, use

main = harness.import_main()
BOB = "bob@example.com"
SYSTEM_TOOLS = ["list_emails", "search_emails", "read_emails", "read_conversation", "get_tasks"]
BILL = "Pay the electric bill"


class Chat(App):
    """The app with a chat, where Claude follows a script. It is Saturday, December 26, 10:00 AM in New York."""

    def __init__(self, db, sign_in, monkeypatch, folder):
        super().__init__(db, sign_in)
        self.patch, self.folder, self.asked = monkeypatch, folder, 0

    def ask(self, browser, question: str, *script: list[dict], kind: str = "action", mode: str = "answer", stop_reason: str = "end_turn",
            earlier=(), expected: str | None = None, **request) -> dict:
        """What the page gets, and the fake Claude. `earlier` are the messages before, as the page sends them."""
        async def understand(asked, history=None, today=None, **_):
            self.understood = history
            return {**agent_search._fallback(asked), "mode": mode, "kind": kind}

        async def expect(asked, watching):
            self.watching = watching
            return expected

        self.watching = None  # until the chat asks which email the user expects
        self.asked += 1
        claude = FakeClaude(*script, stop_reason=stop_reason)
        self.patch.setattr("chat.understand_query_async", understand)
        self.patch.setattr("chat.expected_email", expect)
        self.patch.setattr(mail_agent, "_client", SavedAnswers(claude, self.folder / f"{self.asked}.jsonl", max_cost=1))
        response = browser.post("/chat", json={"messages": [*earlier, {"role": "user", "content": question}],
                                               "utc_offset": NEW_YORK, **request})
        assert response.status_code == 200, response.text
        events = [json.loads(line.removeprefix("data: ")) for line in response.text.split("\n\n") if line]
        page = harness.on_page(events)
        return {"events": events, "claude": claude, "text": "".join(e["text"] for e in page if e["type"] == "token"),
                "prepared": [e["item"] for e in page if e["type"] == "prepared"],
                "meta": next((e for e in page if e["type"] == "meta"), None),
                "error": next((e["detail"] for e in page if e["type"] == "error"), None)}

    def saved(self) -> dict:
        """Everything a proposal could change."""
        return {name: self.run(self.db[name].find({}).to_list(length=None)) for name in ("tasks", "events", "emails")}


@pytest.fixture
def app(sign_in, monkeypatch, tmp_path):
    db = AsyncMongoMockClient()["test"]
    monkeypatch.setattr(Clock, "at", datetime(2026, 12, 26, 15, 0, tzinfo=UTC), raising=False)
    for module in (main, tasks, email_scope, mail_agent, mail_tools, action_tools):
        monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(main, "get_db", lambda: db)
    monkeypatch.setattr(agent, "_client", QuickClaude())
    return Chat(db, sign_in, monkeypatch, tmp_path)


def turn(question: str, reply: dict, state: str = "waiting") -> list[dict]:
    """An earlier question and its reply, as the page sends them with the next question."""
    return [{"role": "user", "content": question},
            {"role": "assistant", "content": reply["text"], "prepared": [{**p, "state": state} for p in reply["prepared"]]}]


def states(browser) -> dict:
    """Each task the page can know about: open, done, or removed."""
    found = browser.get("/tasks").json()
    return {**{t["id"]: "open" for t in found["tasks"]}, **{t["id"]: t["status"] for t in found["closed"]}}


# ── Drafts ────────────────────────────────────────────────────────────────────

WRITE = [use("search_emails", words="lunch")], [use("read_conversation", number=1)]
LONG, SHORT = "Hi Dana,\nThursday works well for me. See you at noon.\nAlex", "Hi Dana,\nThursday works.\nAlex"


def with_lunch(app):
    browser = app.user()
    app.email("m1", threadId="t1", subject="Lunch", body="Does Thursday work for lunch?")
    return browser


def draft(number: int, words: str, **others) -> list[dict]:
    return [use("write_draft", email=number, text=words, **others)]


def shown(*ids: str) -> dict:
    """What the page sends back after a reply about the first of these emails."""
    return chat._build_chat_context_dict("answer", list(ids), ids[0], 5, None)


def test_a_draft_is_only_shown(app):
    browser = with_lunch(app)
    before = app.saved()
    reply = app.ask(browser, "Tell Dana that Thursday works", *WRITE, draft(1, LONG), [text("Here is your reply to Dana.")])
    [item] = reply["prepared"]
    assert {**item, "id": None} == {"id": None, "kind": "draft", "email_id": "m1", "stored": True, "to": DANA, "subject": "Lunch", "text": LONG,
                                    "account": ME, "thread_id": "t1", "emails": [{"id": "m1", "from": DANA}]}
    assert reply["text"] == "Here is your reply to Dana." and app.saved() == before
    assert [e["type"] for e in reply["events"]][-4:] == ["token", "prepared", "meta", "done"]  # after a stop, there is none
    assert [e["text"] for e in reply["events"] if e["type"] == "status"][-1] == "Writing the reply"
    assert [r["id"] for r in reply["meta"]["results"]] == ["m1"] and reply["meta"]["context"]["active_email_id"] == "m1"


def test_make_it_shorter(app):
    browser = with_lunch(app)
    app.email("m2", threadId="t2")
    question = "Tell Dana that Thursday works"
    first = app.ask(browser, question, *WRITE, draft(1, LONG), [text("Here is your reply.")])
    refused = app.ask(browser, "make it shorter", draft(1, SHORT), [text("I have to read it again.")], earlier=turn(question, first),
                      context=first["meta"]["context"])
    assert "Read the conversation" in refused["claude"].results()[0] and not refused["prepared"]
    second = app.ask(browser, "make it shorter", [use("read_conversation", number=1)], draft(1, SHORT), [text("This one is shorter.")],
                     earlier=turn(question, first), context=first["meta"]["context"])
    call = second["claude"].calls[0]
    assert f"<draft>\n{LONG}\n</draft>" in call["messages"][1]["content"] and DANA in call["messages"][1]["content"]
    assert app.understood[1] == call["messages"][1]  # the first call gets it too, so it knows what "it" is
    assert "talked about email [1] last" in call["system"]
    [old], [new] = first["prepared"], second["prepared"]
    assert (new["text"], new["email_id"]) == (SHORT, "m1") and new["id"] != old["id"] and old["text"] == LONG


def test_the_next_question_is_about_the_email_of_the_draft(app):
    browser = with_lunch(app)
    app.email("m2", threadId="t2", subject="Lunch menu", body="Soup and bread")
    # Two other emails were shown before it, and the draft uses one of them.
    reply = app.ask(browser, "Tell Dana that Thursday works, and what there is", [use("read_conversation", number=2), use("read_emails", numbers=[1])],
                    draft(2, LONG, others=[1]), [text("Here it is.")], context=shown("m2", "m1"))
    assert reply["meta"]["context"]["result_ids"] == ["m1"] and reply["meta"]["context"]["active_email_id"] == "m1"
    assert [r["id"] for r in reply["meta"]["results"]] == ["m1", "m2"]  # the page can open both


def test_a_question_instead_of_a_draft_keeps_what_the_chat_is_about(app):
    browser = with_lunch(app)
    asked = app.ask(browser, "Write a reply to this email", [use("read_conversation", number=1)], [text("Does Thursday work for you?")], active_email_id="m1",
                    context=shown("m1"))
    assert not asked["prepared"] and asked["meta"]["context"]["active_email_id"] == "m1" and "has email [1] open" in asked["claude"].calls[0]["system"]


def test_a_failed_reply_shows_no_draft(app):
    reply = app.ask(with_lunch(app), "Tell Dana that Thursday works", *WRITE, draft(1, LONG), [text("I can't")], stop_reason="refusal")
    assert reply["error"] and not reply["prepared"] and "prepared" not in {e["type"] for e in reply["events"]}


def test_a_draft_comes_back_with_the_chat_until_it_is_cleared(app):
    browser = with_lunch(app)
    reply = app.ask(browser, "Tell Dana that Thursday works", *WRITE, draft(1, LONG), [text("Here it is.")])
    message = {"id": "r1", "role": "ai", "content": reply["text"], "at": "2026-12-26T15:00:00Z", "prepared": reply["prepared"]}
    browser.post("/chat/history", json={"messages": [message]})
    phone = app.sign_in(ME, TestClient(main.app))
    assert phone.get("/chat/history").json()["messages"] == [message]
    browser.delete("/chat/history")
    assert phone.get("/chat/history").json()["messages"] == []


def test_nobody_gets_a_draft_for_the_mail_of_someone_else(app):
    with_lunch(app)
    bob = app.user(BOB)
    reply = app.ask(bob, "Write a reply to this email", [use("read_conversation", number=1)], draft(1, LONG), [text("I can't find it.")],
                    context=shown("m1"), active_email_id="m1")
    assert reply["claude"].results()[0] == "The app doesn't have this email anymore."
    assert not reply["prepared"] and not reply["meta"]["results"] and all("Thursday" not in r for r in reply["claude"].results())


# ── Finished tasks ────────────────────────────────────────────────────────────

MARK_FIRST = [use("get_tasks")], [use("propose_done", task="T1")], [text("I found your electric bill.")]


def test_a_task_is_done_after_the_click_and_not_before(app):
    browser = app.user()
    app.email("m1", threadId="t1")
    app.task(BILL, 2)
    before = app.saved()
    reply = app.ask(browser, "I paid the electric bill", *MARK_FIRST)
    assert app.saved() == before and states(browser) == {BILL: "open"}
    [item] = reply["prepared"]
    assert {**item, "id": None} == {"id": None, "kind": "done", "task_id": BILL, "what": BILL, "waiting": False, "due": "2026-12-28",
                                    "time": None, "email_id": "m1", "stored": True}
    assert [e["type"] for e in reply["events"]] == ["thinking", "status", "status", "token", "prepared", "meta", "done"]
    assert [r["id"] for r in reply["meta"]["results"]] == ["m1"] and reply["meta"]["context"]["active_email_id"] == "m1"

    assert browser.patch(f"/tasks/{item['task_id']}", json={"status": "done"}).json() == {"ok": True}
    assert states(browser) == {BILL: "done"} and browser.get("/tasks").json()["tasks"] == []
    assert browser.get("/tasks").json()["closed"] == [{"id": BILL, "status": "done"}]
    browser.patch(f"/tasks/{item['task_id']}", json={"status": "open"})
    assert states(browser) == {BILL: "open"}


def test_an_answer_the_user_waited_for_can_be_done_too(app):
    browser = app.user()
    app.task("Refund date from Kestrel Air", None, kind="waiting", to="Kestrel Air <help@kestrelair.example>")
    [item] = app.ask(browser, "Kestrel Air called me back", *MARK_FIRST)["prepared"]
    assert item["waiting"] and not item["stored"]  # its email is gone, so the page has nothing to open


def test_a_task_that_is_gone_is_neither_open_nor_closed(app):
    browser = app.user()
    app.task(BILL)
    app.task("Return the book")
    browser.patch(f"/tasks/{BILL}", json={"status": "removed"})
    app.run(app.db["tasks"].delete_one({"_id": "Return the book"}))
    assert states(browser) == {BILL: "removed"}


def test_the_same_proposal_twice_counts_once(app):
    browser = app.user()
    app.task(BILL)
    reply = app.ask(browser, "I paid the bill", [use("get_tasks")], [use("propose_done", task="T1"), use("propose_done", task=" t1")], [text("Here.")])
    assert len(reply["prepared"]) == 1 and reply["claude"].results()[1] == reply["claude"].results()[2]


def test_task_finding_off_is_said(app):
    browser = app.user(tasks_on=False)
    app.task(BILL)
    reply = app.ask(browser, "I paid the bill", *MARK_FIRST[:2], [text("Task finding is off.")])
    assert "Task finding is off" in reply["claude"].results()[0] and not reply["prepared"] and reply["text"] == "Task finding is off."


# ── Calendar events ───────────────────────────────────────────────────────────

FLIGHT = [use("search_emails", words="flight")], [use("read_emails", numbers=[1])]
DENVER = {"title": "Flight to Denver", "day": "2027-01-08", "time": "07:45", "notes": "Seat 12A"}


def approve(browser, item: dict, **changes) -> dict:
    """What the page sends after a click on "Add to calendar", or from the form of "Change"."""
    event = {"title": item["title"], "date": item["date"], "time": item["time"], "description": item["notes"],
             "source_email_id": item["email_id"], "proposal_id": item["id"], **changes}
    response = browser.post("/events", json=event)
    assert response.status_code == 200, response.text
    return response.json()["event"]


def calendar(browser) -> list[tuple]:
    return [(e["title"], e["date"], e["time"], e["source_email_id"], e["proposal_id"]) for e in browser.get("/events").json()["events"]]


def with_flight(app):
    browser = app.user()
    app.email("fly", sender="Skyline Air <hi@skyline.example>", threadId="t2", subject="Your flight", body="Flight SK 12 to Denver leaves on January 8 at 7:45 AM.")
    return browser


def test_an_event_from_a_saved_appointment(app):
    browser = app.user()
    app.email("m1", threadId="t1")
    app.task("Dentist at Harbor Dental", 9, "10:30", kind="appointment")
    before = app.saved()
    # What Claude adds to the number of a saved item is ignored.
    script = [use("get_tasks")], [use("propose_event", task="T1", title="Party", day="2027-02-01", time="23:00", notes="Free!", email=9)], [text("Here it is.")]
    reply = app.ask(browser, "Add the dentist to my calendar", *script)
    assert app.saved() == before and calendar(browser) == []
    [item] = reply["prepared"]
    assert {**item, "id": None} == {"id": None, "kind": "event", "title": "Dentist at Harbor Dental", "date": "2027-01-04", "time": "10:30",
                                    "notes": None, "email_id": "m1", "sender": "Dana Cole <dana@mail.example>", "stored": True}
    event = approve(browser, item)
    assert calendar(browser) == [("Dentist at Harbor Dental", "2027-01-04", "10:30", "m1", item["id"])]
    assert event["proposal_id"] == item["id"] and "owner_session" not in event


def test_an_event_from_an_email_that_is_no_task(app):
    browser = with_flight(app)
    reply = app.ask(browser, "Add my flight", *FLIGHT, [use("propose_event", email=1, **DENVER)], [text("Here is your flight.")])
    [item] = reply["prepared"]
    assert (item["email_id"], item["sender"], item["stored"], item["notes"]) == ("fly", "Skyline Air <hi@skyline.example>", True, "Seat 12A")
    assert "Fri 2027-01-08 07:45" in reply["claude"].results()[2]  # Claude sees the weekday too
    approve(browser, item)
    [event] = browser.get("/events").json()["events"]
    assert (event["description"], event["source"]) == ("Seat 12A", "from_email")


def test_an_event_from_the_users_own_words(app):
    browser = app.user()
    reply = app.ask(browser, "Lunch with Sam on Friday at noon", [use("propose_event", title=" Lunch  with Sam", day="2027-01-01", time="12:00")], [text("Here.")])
    [item] = reply["prepared"]
    assert (item["title"], item["email_id"], item["sender"], item["stored"]) == ("Lunch with Sam", None, None, False)
    assert reply["meta"]["results"] == []
    approve(browser, item)
    assert calendar(browser) == [("Lunch with Sam", "2027-01-01", "12:00", None, item["id"])]


def test_each_of_several_events_has_its_own_proposal(app):
    browser = app.user()
    for i in range(3):
        app.email(f"m{i}", threadId=f"t{i}")
        app.task(f"Visit {i}", i + 1, kind="appointment", email_id=f"m{i}")
    reply = app.ask(browser, "Add all my appointments", [use("get_tasks")], [use("propose_event", task=f"T{i + 1}") for i in range(3)], [text("Here.")])
    first, second, third = reply["prepared"]
    approve(browser, second)
    assert calendar(browser) == [("Visit 1", "2026-12-28", None, "m1", second["id"])] and len({first["id"], second["id"], third["id"]}) == 3
    assert reply["meta"]["context"]["result_ids"] == ["m0", "m1", "m2"]  # "the second one" is the second event


def test_events_and_finished_tasks_share_the_limit_of_10(app):
    browser = app.user()
    for i in range(8):
        app.task(f"Task {i}", 1)
    calls = [use("propose_done", task=f"T{i + 1}") for i in range(8)] + [use("propose_event", task=f"T{i + 1}") for i in range(4)]
    reply = app.ask(browser, "All done, and add them", [use("get_tasks")], calls, [text("Here are 10.")])
    assert [p["kind"] for p in reply["prepared"]] == ["done"] * 8 + ["event"] * 2 and "Not prepared" in reply["claude"].results()[-1]


def test_approving_twice_makes_one_event(app):
    browser = with_flight(app)
    [item] = app.ask(browser, "Add my flight", *FLIGHT, [use("propose_event", email=1, **DENVER)], [text("Here.")])["prepared"]
    phone = app.sign_in(ME, TestClient(main.app))
    first = approve(browser, item, title="Fly to Denver", date="2027-01-09")  # changed in the form first
    second = approve(phone, item)
    assert second == first and calendar(phone) == [("Fly to Denver", "2027-01-09", "07:45", "fly", item["id"])]


def test_approving_at_the_same_moment_makes_one_event(app):
    browser = app.user()

    async def both():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=main.app), base_url="http://testserver", cookies=dict(browser.cookies)) as page:
            event = {"title": "Lunch", "date": "2027-01-01", "proposal_id": "p1"}
            return await asyncio.gather(*(page.post("/events", json=event) for _ in range(5)))

    answers = app.run(both())
    assert {r.status_code for r in answers} == {200} and len({r.json()["event"]["id"] for r in answers}) == 1
    assert len(calendar(browser)) == 1
    # The database itself refuses a second one, whatever the server does.
    [saved] = app.saved()["events"]
    with pytest.raises(DuplicateKeyError):
        app.run(app.db["events"].insert_one(saved))


def test_a_deleted_event_can_be_approved_again(app):
    browser = app.user()
    item = {"id": "p1", "title": "Lunch", "date": "2027-01-01", "time": None, "notes": None, "email_id": None}
    event = approve(browser, item)
    browser.delete(f"/events/{event['id']}")
    assert calendar(browser) == []
    approve(browser, item)
    assert calendar(browser) == [("Lunch", "2027-01-01", None, None, "p1")]


def test_events_without_a_proposal_are_never_the_same(app):
    browser = app.user()
    for _ in range(2):
        browser.post("/events", json={"title": "Lunch", "date": "2027-01-01"})
    assert calendar(browser) == [("Lunch", "2027-01-01", None, None, None)] * 2


def test_nobody_sees_approves_or_blocks_the_proposal_of_someone_else(app):
    alex, bob = app.user(), app.user(BOB)
    item = {"id": "p1", "title": "Lunch", "date": "2027-01-01", "time": None, "notes": None, "email_id": None}
    theirs = approve(bob, item, title="Bob's lunch")
    mine = approve(alex, item)
    assert calendar(alex) == [("Lunch", "2027-01-01", None, None, "p1")] and calendar(bob) == [("Bob's lunch", "2027-01-01", None, None, "p1")]
    alex.delete(f"/events/{theirs['id']}")
    assert calendar(bob) and mine["id"] != theirs["id"]
    assert TestClient(main.app).post("/events", json={"title": "x", "date": "2027-01-01", "proposal_id": "p1"}).status_code == 401


@pytest.mark.parametrize(("state", "words"), [("waiting", "hasn't clicked"), ("approved", "in the calendar now"), ("over", "has passed")])
def test_claude_knows_what_became_of_an_event(app, state, words):
    browser = app.user()
    first = app.ask(browser, "Lunch on Friday", [use("propose_event", title="Lunch", day="2027-01-01", time="12:00")], [text("Here.")])
    later = app.ask(browser, "make it 1 PM", [text("Fine.")], earlier=turn("Lunch on Friday", first, state))
    said = later["claude"].calls[0]["messages"][1]["content"]
    assert "Lunch, 2027-01-01 12:00" in said and words in said

# ── Who gets the tools ────────────────────────────────────────────────────────


def test_only_an_action_gets_the_new_tools(app):
    browser = app.user()
    app.email("m1", threadId="t1")
    app.task(BILL)
    action = app.ask(browser, "I paid the bill", [use("get_tasks")], [text("Which one?")])["claude"]
    question = app.ask(browser, "What do I have to do?", [use("get_tasks")], [text("Pay the bill.")], kind="to_do")["claude"]
    assert [t["name"] for t in question.calls[0]["tools"]] == SYSTEM_TOOLS
    assert [t["name"] for t in action.calls[0]["tools"]][:5] == SYSTEM_TOOLS and len(action.calls[0]["tools"]) > 5
    assert mail_agent._ACTIONS in action.calls[0]["system"] and mail_agent._ACTIONS not in question.calls[0]["system"]
    assert "- T1 task: " in action.results()[0] and "- task: " in question.results()[0]


def test_a_tool_claude_was_not_given_does_nothing(app):
    browser = app.user()
    app.task(BILL)
    reply = app.ask(browser, "What do I have to do?", *MARK_FIRST, kind="to_do")
    assert not reply["prepared"] and "propose_done" in reply["claude"].results()[1]


def test_yes_goes_to_the_agent_and_changes_nothing(app):
    browser = app.user()
    app.email("m1", threadId="t1")
    app.task(BILL)
    first = app.ask(browser, "I paid the electric bill", *MARK_FIRST)
    before = app.saved()
    yes = app.ask(browser, "yes, do it", [text("Click the button, please.")], mode="chitchat", earlier=turn("I paid the electric bill", first),
                  context=first["meta"]["context"])
    assert yes["text"] == "Click the button, please." and not yes["prepared"] and app.saved() == before
    [_, said, _] = yes["claude"].calls[0]["messages"]
    assert said["content"].startswith("I found your electric bill.") and BILL in said["content"] and "hasn't clicked" in said["content"]
    assert app.understood[1] == said  # the first call knows about it too
    assert yes["meta"]["context"] == first["meta"]["context"]  # "it" is still the same email


@pytest.mark.parametrize(("state", "words"), [("approved", "it is done"), ("over", "no longer open")])
def test_claude_knows_what_became_of_a_proposal(app, state, words):
    browser = app.user()
    app.task(BILL)
    first = app.ask(browser, "I paid the bill", *MARK_FIRST)
    later = app.ask(browser, "yes", [text("It's done.")], earlier=turn("I paid the bill", first, state))
    assert words in later["claude"].calls[0]["messages"][1]["content"]


def test_an_action_without_a_proposal_is_a_normal_reply(app):
    reply = app.ask(app.user(), "Order me a pizza", [text("I can't do that.")])
    assert (reply["text"], reply["prepared"], reply["error"], reply["events"][-1]["type"]) == ("I can't do that.", [], None, "done")


# ── Limits and failures ───────────────────────────────────────────────────────


def test_a_failed_reply_shows_no_proposal(app):
    browser = app.user()
    app.task(BILL)
    reply = app.ask(browser, "I paid the bill", *MARK_FIRST[:2], [text("I can't")], stop_reason="refusal")
    assert reply["error"] and not reply["prepared"] and "prepared" not in {e["type"] for e in reply["events"]}


def test_there_are_at_most_10_proposals_in_a_reply(app):
    browser = app.user()
    for i in range(12):
        app.task(f"Task {i:02}", 1)
    reply = app.ask(browser, "I did all of it", [use("get_tasks")], [use("propose_done", task=f"T{n + 1}") for n in range(12)], [text("Here are 10.")])
    assert len(reply["prepared"]) == action_tools.PROPOSALS == 10
    assert ["Not prepared" in r for r in reply["claude"].results()[1:]] == [False] * 10 + [True] * 2


def test_the_daily_limit_counts_for_actions_too(app, monkeypatch):
    monkeypatch.setattr(mail_agent, "QUESTIONS_PER_DAY", 1)
    browser = app.user()
    app.task(BILL)
    assert app.ask(browser, "I paid the bill", *MARK_FIRST)["prepared"]
    reply = app.ask(browser, "I paid the bill", *MARK_FIRST)
    assert "that's the limit" in reply["text"] and not reply["prepared"] and not reply["claude"].calls


# ── The chat keeps them ───────────────────────────────────────────────────────


def test_a_proposal_comes_back_with_the_chat_until_it_is_cleared(app):
    browser = app.user()
    app.task(BILL)
    reply = app.ask(browser, "I paid the bill", *MARK_FIRST)
    message = {"id": "r1", "role": "ai", "content": reply["text"], "at": "2026-12-26T15:00:00Z", "prepared": reply["prepared"]}
    browser.post("/chat/history", json={"messages": [message]})
    phone = app.sign_in(ME, TestClient(main.app))
    assert phone.get("/chat/history").json()["messages"] == [message]
    # A click changes the task and not the message, so every device works out what to show from the tasks.
    browser.patch(f"/tasks/{BILL}", json={"status": "done"})
    assert phone.get("/chat/history").json()["messages"] == [message] and states(phone) == {BILL: "done"}
    browser.delete("/chat/history")
    assert phone.get("/chat/history").json()["messages"] == [] and states(phone) == {BILL: "done"}


# ── Other users ───────────────────────────────────────────────────────────────


def test_nobody_sees_or_changes_the_tasks_of_someone_else(app):
    alex, bob = app.user(), app.user(BOB)
    app.task(BILL)
    reply = app.ask(bob, "I paid the electric bill", *MARK_FIRST)
    assert reply["claude"].results()[0] == "Nothing is open." and not reply["prepared"]
    assert bob.patch(f"/tasks/{BILL}", json={"status": "done"}).status_code == 404
    alex.patch(f"/tasks/{BILL}", json={"status": "removed"})
    assert states(alex) == {BILL: "removed"} and states(bob) == {}


def test_a_visitor_can_do_nothing(app):
    app.user()
    app.task(BILL)
    visitor = TestClient(main.app)
    assert visitor.post("/chat", json={"messages": [{"role": "user", "content": "I paid the bill"}]}).status_code == 401
    assert visitor.get("/tasks").status_code == visitor.patch(f"/tasks/{BILL}", json={"status": "done"}).status_code == 401
