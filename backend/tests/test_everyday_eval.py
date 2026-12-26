"""The everyday questions: they fit the mailbox, a right reply passes, and each kind of mistake is noticed."""

import asyncio
import contextlib
from types import SimpleNamespace

import agent
import agent_search
import pytest
import tasks
from evals import harness
from evals import run_everyday_eval as everyday
from evals.run_task_eval import SavedAnswers
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
EMAILS = everyday.load_emails()
BY_ID = {e["id"]: e for e in EMAILS}
QUESTIONS = {q["id"]: q for q in everyday.load_questions()}


def expected(q: dict) -> list[str]:
    return everyday.matching(q["match"], EMAILS) if "match" in q else []


def perfect(q: dict) -> dict:
    """A reply with everything the question asks for."""
    ids = expected(q)
    said = {"count": f"You have {len(ids)} emails.", "nothing": "I found no such emails."}.get(q["kind"], "")
    text = " ".join([said, *(p[0] for p in q.get("points", []))])
    cards, cited = (ids, []) if q["kind"] == "list" else ([], [] if q["kind"] == "nothing" else ids or ["shf-01"])
    return {"text": text, "cards": cards, "cited": cited, "error": None}


def test_the_questions_fit_the_mailbox():
    assert len(BY_ID) == len(EMAILS) and len(QUESTIONS) == len(everyday.load_questions()) == 52
    for split in ("dev", "heldout"):
        assert {q["kind"] for q in QUESTIONS.values() if q["split"] == split} == set(everyday.KINDS)
    for q in QUESTIONS.values():
        rules = [q[k] for k in ("match", "may") if k in q]
        assert all(set(r) <= {"days", "unread", "attachment", "from", "account", "sent", "ids"} for r in rules), q["id"]
        assert all(set(r.get("ids", [])) <= set(everyday.matching(r, EMAILS)) for r in rules), q["id"]
        if q["kind"] != "to do":
            assert bool(expected(q)) == (q["kind"] != "nothing"), q["id"]
        if q["kind"] == "count":
            assert len(expected(q)) != harness.TOP_K, "the app shows this many whatever the question is"


def test_the_emails_can_answer_every_point():
    for q in QUESTIONS.values():
        about = expected(q) or [e["id"] for e in EMAILS]
        text = f"{len(about)} emails " + " ".join(f"{e['subject']} {e.get('text') or e['html']} {e['at']:%A %B %d}" for e in map(BY_ID.get, about))
        for wordings in q.get("points", []):
            assert everyday.says(text, wordings), (q["id"], wordings)


def test_the_today_tab_can_answer_the_to_do_questions(monkeypatch):
    async def today_tab() -> list[dict]:
        db = AsyncMongoMockClient()["today_tab"]
        await db["tasks"].insert_many(everyday.saved_tasks(EMAILS))
        return await tasks.list_open(db, {"owner_session": harness.SESSION_ID, "email": "alex.rivera@example.com"})

    monkeypatch.setattr(tasks, "datetime", everyday._Clock)
    items = asyncio.run(today_tab())
    assert {i["kind"] for i in items} == {"task", "appointment", "waiting"}
    text = " ".join(f"{i['what']} {i['quote']}" for i in items)
    for q in QUESTIONS.values():
        if q["kind"] == "to do":
            assert all(everyday.says(text, wordings) for wordings in q["points"]), q["id"]
    # Finished, over for more than a week, and never saved: the ad asks for it.
    assert not everyday.says(text, ["technical interview", "water shutoff", "gift card"])


def test_a_day_is_the_users_day():
    late = {"eve-01", "eve-02"}  # Thursday evening in New York, Friday in UTC
    assert {BY_ID[i]["at"].day for i in late} == {25}
    assert late <= set(expected(QUESTIONS["yesterday"])) and not late & set(expected(QUESTIONS["today"]))


@pytest.mark.parametrize("q", QUESTIONS.values(), ids=QUESTIONS)
def test_a_right_reply_passes(q):
    assert everyday.score(q, perfect(q), EMAILS)["passed"]


@pytest.mark.parametrize(("question", "mistake", "noticed"), [
    ("today", {"cards": ["xmas-07", "xmas-06"]}, "complete"),
    ("from-priya", {"cards": [*expected(QUESTIONS["from-priya"]), "maya-01"]}, "nothing wrong shown"),
    ("today", {"cards": expected(QUESTIONS["today"])[::-1]}, "newest first"),
    ("count-today", {"text": "On December 6 at 6 PM, you had 5 emails."}, "right number"),
    ("latest-maya", {"cited": ["min-01", "xmas-07"]}, "newest email"),
    ("latest-maya", {"text": "It's about the club meeting."}, "says it"),
    ("overview-today", {"cited": []}, "has sources"),
    ("overview-today", {"cited": ["xmas-07", "eve-01"]}, "right sources"),
    ("do-today", {"text": "Nothing."}, "says it"),
    ("january-deadlines", {"text": "Please register."}, "says it"),
    ("on-saturday", {"text": "You meet Priya at 2 PM."}, "says it"),
    ("unanswered", {"cited": ["mov-01", "wif-01"]}, "right sources"),
    ("ads-this-week", {"text": "30% off boots, headphones, and a keyboard. You also have to pay $200."}, "nothing wrong said"),
    ("applications", {"text": "Final round at Acme. Bluefin wants an answer by December 26. Northwind said no."}, "nothing wrong said"),
    ("from-netflix", {"cards": ["sub-01"]}, "nothing shown"),
    ("from-netflix", {"text": "Here are your emails from Netflix."}, "says so"),
])
def test_each_mistake_is_noticed(question, mistake, noticed):
    q = QUESTIONS[question]
    result = everyday.score(q, {**perfect(q), **mistake}, EMAILS)
    assert not result["passed"] and result["failed"] == [noticed]


def test_emails_from_the_same_minute_can_be_in_either_order():
    q = QUESTIONS["monday"]
    ids = expected(q)
    i = ids.index("pos-01")
    assert BY_ID["pos-01"]["at"] == BY_ID["pha-01"]["at"] and ids[i + 1] == "pha-01"
    swapped = [*ids[:i], "pha-01", "pos-01", *ids[i + 2:]]
    assert everyday.score(q, {**perfect(q), "cards": swapped}, EMAILS)["passed"]


def test_a_broken_reply_never_passes():
    q = QUESTIONS["from-netflix"]
    assert not everyday.score(q, {**perfect(q), "error": "Something went wrong"}, EMAILS)["passed"]


class FakeClaude:
    """Takes every question as a search, keeps the search order, and writes the same reply."""

    def __init__(self):
        self.calls, self.messages = [], self

    async def parse(self, **call):
        self.calls.append(call)
        wanted = call["output_format"]
        answer = wanted(ids=[]) if wanted is agent_search._Ranking else wanted(**agent_search._fallback(call["messages"][-1]["content"]))
        return SimpleNamespace(stop_reason="end_turn", parsed_output=answer, usage=self.usage)

    @contextlib.asynccontextmanager
    async def stream(self, **call):
        self.calls.append(call)

        async def pieces():
            for piece in ("I found ", "6 emails."):
                yield piece

        async def final():
            return SimpleNamespace(stop_reason="end_turn", usage=self.usage)

        yield SimpleNamespace(text_stream=pieces(), get_final_message=final)

    usage = SimpleNamespace(input_tokens=1000, output_tokens=100)


def test_every_question_runs_and_a_second_run_is_free(monkeypatch, tmp_path):
    def run(claude) -> tuple[list[dict], SavedAnswers]:
        saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
        monkeypatch.setattr(agent, "_client", saved)
        monkeypatch.setattr(agent_search, "_client", saved)
        return asyncio.run(everyday.run_all(main)), saved

    claude = FakeClaude()
    rows, first = run(claude)
    assert [r["id"] for r in rows] == list(QUESTIONS) and not any(r["error"] for r in rows)
    assert all(r["text"] == "I found 6 emails." and len(r["cards"]) == harness.TOP_K for r in rows)
    assert {r["id"] for r in rows if r["passed"]} == {"count-today", "count-yesterday"}
    # The page sends its date, and a follow-up comes with the reply before it.
    assert any("Friday, December 25, 2026" in c["system"] for c in claude.calls)
    follow_up = next(c for c in claude.calls if c["messages"][-1]["content"] == "and on Wednesday?")
    assert [m["role"] for m in follow_up["messages"]] == ["user", "assistant", "user"]

    again, second = run(None)
    assert again == rows and second.cost == 0 < first.cost and len(second.used) == len(first.used)
