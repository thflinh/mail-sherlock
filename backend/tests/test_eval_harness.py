"""The harness runs the real sync and chat code paths without Gmail, Gemini, or Atlas."""

import asyncio
from datetime import UTC, datetime

from evals import harness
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


def test_facts_in_prompt_checks_only_the_text_sent_to_gemini():
    q = {"expect": "found", "expected_facts": ["$145 per term", "Room 12"]}
    assert harness.facts_in_prompt(q, ["Body:\nPottery is  $145 PER\nterm.\n\nQuestion: price?"]) == [True, False]
    assert harness.facts_in_prompt(q, []) == [False, False]  # nothing was sent, so nothing can be answered
    assert harness.facts_in_prompt({"expect": "empty", "expected_facts": ["x"]}, ["x"]) is None
