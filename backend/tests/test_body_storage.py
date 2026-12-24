"""Sync stores the full parsed body, clients never receive it, and the backfill fills older records."""

import asyncio
from datetime import UTC, datetime
from unittest import mock

import agent_search
from email_parser import parse_message
from evals import harness
from mongomock_motor import AsyncMongoMockClient
from scripts import backfill_bodies as backfill

main = harness.import_main()
EMAILS = harness.load_emails()
EMAILS_BY_ID = {e["id"]: e for e in EMAILS}
IN_WINDOW = {e["id"] for e in EMAILS if e["age_days"] <= harness.WINDOW_DAYS}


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
        assert {k: doc[k] for k in backfill.BODY_FIELDS} == {k: expected[k] for k in backfill.BODY_FIELDS}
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
        for field in (*backfill.BODY_FIELDS, "index_version"):
            assert f'"{field}"' not in meta


async def _legacy_mailbox(monkeypatch):
    """The fixtures as syncs before this change left them: no stored body."""
    db = AsyncMongoMockClient()["test"]
    fakes = await harness.ingest(main, db, EMAILS, datetime.now(UTC))
    await db["emails"].update_many({}, {"$unset": {k: "" for k in backfill.BODY_FIELDS}})

    async def fake_credentials(row):
        return harness.FakeCredentials(row["email"])

    monkeypatch.setattr(main, "_credentials_from_row", fake_credentials)
    monkeypatch.setattr(main, "build", lambda *_args, credentials, **_kwargs: fakes[credentials.account])
    return db


def _total(result: dict, key: str) -> int:
    return sum(r[key] for r in result["accounts"])


def test_dry_run_counts_window_mail_and_writes_nothing(monkeypatch):
    async def scenario():
        db = await _legacy_mailbox(monkeypatch)
        result = await backfill.backfill(db, dry_run=True)
        return result, await db["emails"].count_documents({"content_hash": {"$ne": None}})

    result, stored = asyncio.run(scenario())
    assert _total(result, "to_fetch") == len(IN_WINDOW)
    assert stored == 0


def test_backfill_rebuilds_missing_chunks_without_gmail(monkeypatch):
    """Chunks saved without a timestamp are deleted at startup, and nothing else rebuilds them."""

    def no_gmail(*_args, **_kwargs):
        raise AssertionError("the body is already stored")

    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await harness.ingest(main, db, EMAILS, datetime.now(UTC))
        expected = set(await db["email_chunks"].distinct("email_id")) & IN_WINDOW
        await db["email_chunks"].delete_many({"email_id": "acme-04"})
        await db["email_chunks"].update_many({"email_id": "acme-01"}, {"$unset": {"message_timestamp": ""}})
        monkeypatch.setattr(main, "build", no_gmail)
        dry, real, again = [await backfill.backfill(db, dry_run=dry) for dry in (True, False, False)]
        stamped = set(await db["email_chunks"].distinct("email_id", {"message_timestamp": {"$ne": None}}))
        return expected, dry, real, again, stamped & IN_WINDOW

    expected, dry, real, again, stamped = asyncio.run(scenario())
    assert [_total(r, "to_chunk") for r in (dry, real, again)] == [2, 2, 0]
    assert stamped == expected and {"acme-01", "acme-04"} <= stamped


def test_backfill_stores_bodies_for_window_mail_only(monkeypatch):
    now = datetime.now(UTC)

    async def scenario():
        db = await _legacy_mailbox(monkeypatch)
        result = await backfill.backfill(db, dry_run=False)
        again = await backfill.backfill(db, dry_run=False)
        return result, again, await db["emails"].find({}).to_list(length=None)

    result, again, docs = asyncio.run(scenario())
    assert _total(result, "backfilled") == len(IN_WINDOW)
    assert _total(again, "to_fetch") == 0
    for d in docs:
        if d["id"] in IN_WINDOW:
            assert d["body"] == _expected(d["id"], now)["body"]
            assert d["emb_body"] == main.encode([d["body"][:1000]])[0].tolist()
        else:
            assert "body" not in d
