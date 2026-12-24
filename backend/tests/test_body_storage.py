"""Sync stores the full parsed body, and clients never receive it."""

import asyncio
from datetime import UTC, datetime
from unittest import mock

import agent_search
from email_parser import parse_message
from evals import harness
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
EMAILS = harness.load_emails()
EMAILS_BY_ID = {e["id"]: e for e in EMAILS}
BODY_FIELDS = ("body", "body_sections", "content_hash", "attachment_names")


def _expected(email_id: str, now: datetime) -> dict:
    return parse_message(harness.to_gmail_message(EMAILS_BY_ID[email_id], now)["payload"])


def test_sync_stores_the_full_parsed_body():
    now = datetime.now(UTC)

    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await harness.ingest(main, db, EMAILS, now)
        return await db["emails"].find({}).to_list(length=None)

    docs = {d["id"]: d for d in asyncio.run(scenario())}
    for email_id, doc in docs.items():
        expected = _expected(email_id, now)
        assert {k: doc[k] for k in BODY_FIELDS} == {k: expected[k] for k in BODY_FIELDS}
    assert len(docs["digest-01"]["body"]) > 20000  # no 2,000-character cut
    assert "$145" in docs["rec-01"]["body"] and "<style" not in docs["rec-01"]["body"]


def test_chat_results_never_carry_bodies():
    """The meta event the browser receives lists results without their bodies."""

    async def meta_events():
        db = AsyncMongoMockClient()["test"]
        await harness.ingest(main, db, EMAILS, datetime.now(UTC))
        out = []
        for mode in ("find", "summarize"):  # summarize loads bodies for its prompt
            async def understand(query_text, history=None, today=None, mode=mode):
                return {**agent_search._fallback(query_text), "mode": mode}

            req = main.ChatRequest(messages=[{"role": "user", "content": "my Acme Robotics emails"}], top_k=5)
            with mock.patch.object(main, "get_db", lambda: db),                     mock.patch.object(main, "understand_query_async", understand),                     mock.patch.object(main, "agent_stream_call", harness._skip_generation):
                out += [c async for c in main._chat_stream(req, harness.SESSION_ID) if '"type": "meta"' in c]
        return out

    metas = asyncio.run(meta_events())
    assert len(metas) == 2 and all('"results": [{' in m for m in metas)
    for meta in metas:
        for field in (*BODY_FIELDS, "index_version", "passage"):
            assert f'"{field}"' not in meta
