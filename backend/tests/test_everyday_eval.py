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
    ("january-deadlines", {"text": f"{perfect(QUESTIONS['january-deadlines'])['text']} Hand it in on Thursday, January 8."},
     '"Thursday, January 8" is a Friday'),
    ("today", {"text": "Here is what you got on Thu Dec 25."}, '"Thu Dec 25" is a Friday'),
    ("ski-weekend", {"text": "Elk Ridge, Friday, January 15 to Sunday, January 17. $480, noon on Friday. The heating will be fixed."}, "wrong day: January 17"),
    ("promised-omar", {"text": "You promised your projector. I found no reply from you to his requests for an HDMI cable or the hike photos."}, "knows what is done"),
    ("marcus", {"text": "Marcus sent you 3 emails. He still wants two things:\n- **$30** for the gym.\n- **The wifi password.** He asked for it on Dec 22. "
                        "I can't see a reply from you to that one."}, "knows what is done"),
    ("from-netflix", {"cards": ["sub-01"]}, "nothing shown"),
    ("from-netflix", {"text": "Here are your emails from Netflix."}, "says so"),
])
def test_each_mistake_is_noticed(question, mistake, noticed):
    q = QUESTIONS[question]
    result = everyday.score(q, {**perfect(q), **mistake}, EMAILS)
    assert not result["passed"] and result["failed"] == [noticed]


@pytest.mark.parametrize(("question", "text"), [
    ("ski-weekend", "From Saturday, January 16 to 18, near Elk Ridge. $480 in total. You pick them up at noon on Friday, January 15. The heating is broken."),
    ("promised-omar", "Your projector, and the hike photos by Tuesday. He also wants an HDMI cable. There's no reply from you to that request yet."),
    ("marcus", "He sent you 3 emails. He still wants $30. The emails don't show a reply from you to that request. "
               "He asked for the wifi password, which you answered on Dec 22."),
])
def test_a_right_reply_with_nearly_the_same_words_passes(question, text):
    q = QUESTIONS[question]
    assert everyday.score(q, {**perfect(q), "text": text}, EMAILS)["failed"] == []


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


# ── Other topics first ────────────────────────────────────────────────────────


def test_the_questions_before_are_about_other_topics():
    saved = everyday.saved_turns(EMAILS)
    assert len(saved) == 50  # not the two follow-ups: alone they make no sense
    for turn in everyday.load_turns(EMAILS):
        before = everyday.other_topics(turn, saved, 5)
        assert len({t["id"] for t in before}) == 5 and turn["id"] not in {t["id"] for t in before}
        assert not any(turn["about"] & t["about"] for t in before), turn["id"]
        assert before == everyday.other_topics(turn, saved, 5)  # the same ones in the next run


def test_the_page_sends_the_earlier_messages_and_the_last_list():
    def turn(name, shown, quick):
        return {"question": f"{name}?", "text": f"**{name}**\n- one", "mode": "answer" if quick else "find", "shown": shown, "quick": quick}

    messages, context = everyday.as_chat([turn("A", ["a1", "a2"], False), turn("B", ["b1", "b2"], True)])
    assert messages == [{"role": "user", "content": "A?"}, {"role": "assistant", "content": "A\n- one"},
                        {"role": "user", "content": "B?"}, {"role": "assistant", "content": "B\n- one"}]
    # A quick answer shows no list, so "the second one" still means a2, and "it" means b1.
    assert (context["result_ids"], context["active_email_id"]) == (["a1", "a2"], "b1")
    assert everyday.as_chat([turn("B", ["b1"], True), turn("A", ["a1", "a2"], False)])[1]["result_ids"] == ["a1", "a2"]
    assert everyday.as_chat([]) == ([], None)


def test_30_old_questions_were_right_and_have_other_topics_too():
    chosen, saved = everyday.old_turns()
    assert len(chosen) == len({t["id"] for t in chosen}) == 30
    questions = {q["id"]: q for q in harness.load_questions()}
    assert sum("history" in questions[t["id"]] for t in chosen) == 12  # every follow-up that was right
    for turn in chosen:
        before = everyday.other_topics(turn, saved, 5)
        assert not any(turn["about"] & t["about"] or "history" in questions[t["id"]] for t in before), turn["id"]


def test_every_question_can_come_after_five_others(monkeypatch, tmp_path):
    claude = FakeClaude()
    saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
    monkeypatch.setattr(agent, "_client", saved)
    monkeypatch.setattr(agent_search, "_client", saved)
    rows = asyncio.run(everyday.run_all(main, earlier=5))
    asked = {c["messages"][-1]["content"]: c for c in claude.calls if c.get("output_format") is agent_search.Intent}
    for r in rows:
        messages = asked[r["question"]]["messages"]
        assert len(r["earlier"]) == 5 and len(messages) == 11 + 2 * ("before" in QUESTIONS[r["id"]]), r["id"]
    claude.calls.clear()
    rows = asyncio.run(everyday.run_old(main, earlier=5))
    assert len(rows) == 30 and not any(r["error"] for r in rows)
    assert not any(r["passed"] and not r["text"] for r in rows)  # a list isn't an answer
    # The question, after the 10 messages and its own earlier turns.
    lengths = {len(c["messages"]) for c in claude.calls if c.get("output_format") is agent_search.Intent}
    assert {1, 11, 13} <= lengths  # 1: a follow-up's first question runs alone, to get its list
    assert all("Saturday, December 26, 2026" in c["system"] for c in claude.calls if c.get("output_format") is agent_search.Intent)
