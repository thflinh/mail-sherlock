"""The harness runs the real sync and chat code paths without Gmail, Claude, or Atlas."""

import asyncio
from datetime import UTC, datetime

from agent import NOT_FOUND
from evals import harness, run_facts_eval
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()


def test_fixtures_ingest_through_the_sync_path():
    emails = harness.load_emails()

    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await harness.ingest(main, db, emails, datetime.now(UTC))
        return [await db[name].find({}).to_list(length=None) for name in ("emails", "email_chunks")]

    stored, chunks = asyncio.run(scenario())
    assert {d["id"] for d in stored} == {c["email_id"] for c in chunks} == {e["id"] for e in emails}
    assert all(len(c["embedding"]) == 384 * 4 for c in chunks)  # float32


def test_every_question_runs_through_the_chat_path():
    rows = asyncio.run(harness.run_all(main, live=False))
    assert len(rows) == len(harness.load_questions())
    assert [r["id"] for r in rows if r.get("error")] == []


def test_rows_carry_ranking_facts_and_latency():
    rows = asyncio.run(harness.run_all(main, live=False))
    for r in rows:
        if r["ranking"] is not None:
            # Searching deeper for metrics must not change what the app returns.
            assert len(r["ranking"]) <= harness.RANK_DEPTH
            if r["mode"] == "find":
                assert r["returned"] == r["ranking"][: len(r["returned"])]
        assert (r["metrics"] is not None) == (r["ranking"] is not None and r["expect"] == "found"), r["id"]
        assert r["latency_ms"]["total"] > 0
    with_facts = [r for r in rows if r["facts_found"] is not None]
    assert with_facts and all(len(r["facts_found"]) for r in with_facts)
    assert all(len(r["facts_in_prompt"]) == len(r["facts_found"]) for r in with_facts)
    assert next(r for r in rows if r["id"] == "q25-followup-open-email")["facts_in_prompt"] == [True]
    # A follow-up answered from the previous results runs no search.
    assert next(r for r in rows if r["id"] == "q25-followup-open-email")["ranking"] is None


def test_the_result_is_the_same_on_another_day(monkeypatch):
    def run() -> list[dict]:
        return [{k: v for k, v in r.items() if k != "latency_ms"} for r in asyncio.run(harness.run_all(main, live=False))]

    today = run()

    class NextMonth(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 30, 12, tzinfo=UTC)

    for name in ("email_scope", "claude", "mail_agent", "evals.harness"):
        monkeypatch.setattr(f"{name}.datetime", NextMonth)
    assert run() == today


def test_facts_in_prompt_checks_only_the_text_sent_to_claude():
    q = {"expect": "found", "expected_facts": ["$145 per term", "Room 12"]}
    assert harness.facts_in_prompt(q, ["Body:\nPottery is  $145 PER\nterm.\n\nQuestion: price?"]) == [True, False]
    assert harness.facts_in_prompt(q, []) == [False, False]  # nothing was sent, so nothing can be answered
    assert harness.facts_in_prompt({"expect": "empty", "expected_facts": ["x"]}, ["x"]) is None


def test_written_replies_are_checked_and_only_the_question_is_paid_for(monkeypatch):
    questions = {q["id"]: q for q in harness.load_questions()}
    followup, unanswerable = questions["q25-followup-open-email"], questions["q150-interviewer-phone"]
    asked = []

    async def write(_system, user, _max_tokens):
        question = user.rpartition(": ")[2]
        asked.append(question)
        if question == unanswerable["question"]:
            yield f"{NOT_FOUND} in your emails."
            return
        yield f"Here it is: {followup['expected_facts'][0]} [1]."

    monkeypatch.setattr("chat.stream_call", write)
    monkeypatch.setattr(harness, "load_questions", lambda: [followup, unanswerable])
    rows = asyncio.run(harness.run_all(main, live=False, replies=True))

    assert asked == [followup["question"], unanswerable["question"]]
    assert rows[0]["reply"]["cited"] == followup["relevant_ids"]
    assert run_facts_eval.reply_checks(rows) == {
        "answered": {"yes": 1, "total": 1},
        "cited_right_email": {"yes": 1, "total": 1},
        "facts_quoted": {"yes": 1, "total": 1},
        "said_not_found": {"yes": 1, "total": 1},
    }


def test_a_wrong_source_or_a_guess_fails_the_reply_checks():
    found = {"expect": "found", "relevant_ids": ["a"], "expected_facts": ["$5"]}
    events = [{"type": "token", "text": "It was $5."}, {"type": "citation", "n": 1, "id": "b", "quote": "It was $6."}]
    reply = harness.score_reply(found, NOT_FOUND, events)
    assert (reply["cited_right_email"], reply["facts_quoted"], reply["said_not_found"]) == (False, [False], False)
    guess = harness.score_reply({"expect": "unanswerable"}, NOT_FOUND, events)
    assert run_facts_eval.reply_checks([{"expect": "unanswerable", "reply": guess}])["said_not_found"] == {"yes": 0, "total": 1}
