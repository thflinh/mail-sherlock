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
        return await db["emails"].find({"owner_session": harness.SESSION_ID}).to_list(length=None)

    stored = asyncio.run(scenario())
    assert {d["id"] for d in stored} == {e["id"] for e in emails}
    assert all(len(d["emb_subject"]) == 384 for d in stored)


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
    # A follow-up answered from the previous results runs no search.
    assert next(r for r in rows if r["id"] == "q25-followup-open-email")["ranking"] is None
