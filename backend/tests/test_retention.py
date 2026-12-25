"""Stored mail is deleted 15 days after it arrived, and syncing doesn't bring it back."""

import asyncio
from datetime import UTC, datetime, timedelta

from evals import harness
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import PyMongoError

main = harness.import_main()
EMAILS = harness.load_emails()
PRIMARY = "alex.rivera@example.com"
KEPT = {e["id"] for e in EMAILS if e["age_days"] < 15}


async def _mailbox():
    """Every fixture stored with its chunks, including mail older than 15 days."""
    db = AsyncMongoMockClient()["test"]
    await harness.ingest(main, db, EMAILS, datetime.now(UTC))
    return db


async def _stored_ids(db) -> tuple[set[str], set[str]]:
    return set(await db["emails"].distinct("id")), set(await db["email_chunks"].distinct("email_id"))


def test_mail_and_its_chunks_are_deleted_after_15_days():
    async def scenario():
        db = await _mailbox()
        before = await _stored_ids(db)
        await main._start_mail_retention(db)
        return before, await _stored_ids(db)

    (emails_before, chunks_before), (emails_after, chunks_after) = asyncio.run(scenario())
    assert emails_before == {e["id"] for e in EMAILS} and len(KEPT) < len(EMAILS)
    assert emails_after == KEPT
    assert chunks_after == chunks_before & KEPT and chunks_after < chunks_before


def test_a_database_from_when_mail_was_kept_longer_gets_the_new_limit():
    async def scenario():
        db = AsyncMongoMockClient()["test"]
        for name in ("emails", "email_chunks"):
            await db[name].create_index("message_timestamp", expireAfterSeconds=31 * 86400)
            await db[name].insert_one({"message_timestamp": datetime.now(UTC) - timedelta(days=20)})
        await main._start_mail_retention(db)
        await main._start_mail_retention(db)  # every start
        return [((await db[name].index_information())["message_timestamp_1"]["expireAfterSeconds"],
                 await db[name].count_documents({})) for name in ("emails", "email_chunks")]

    assert asyncio.run(scenario()) == [(15 * 86400, 0)] * 2


def test_records_without_a_timestamp_are_deleted():
    """The expiry index skips them, so they would stay forever."""

    async def scenario():
        db = await _mailbox()
        await db["emails"].update_one({"id": "acme-04"}, {"$unset": {"message_timestamp": ""}})
        await db["email_chunks"].update_many({"email_id": "acme-04"}, {"$set": {"message_timestamp": None}})
        await main._start_mail_retention(db)
        return await _stored_ids(db)

    emails, chunks = asyncio.run(scenario())
    assert emails == KEPT - {"acme-04"}
    assert "acme-04" not in chunks


async def _old_mail_of_two_users():
    db = AsyncMongoMockClient()["test"]
    await db["emails"].insert_many([
        {"id": "1", "owner_session": "alice", "accountEmail": "alice@example.com",
         "message_timestamp": datetime.now(UTC) - timedelta(days=90)},
        {"id": "2", "owner_session": "alice", "accountEmail": "alice.work@example.com"},
        {"id": "3", "owner_session": "bob", "accountEmail": "bob@example.com"},
        {"id": "4"},  # stored before mail had owners
    ])
    return db


def test_links_between_sessions_and_addresses_outlive_the_mail():
    async def scenario():
        db = await _old_mail_of_two_users()
        await main._start_mail_retention(db)
        remaining = await db["emails"].count_documents({})
        # By the next start only one of Alice's two addresses has mail. Both must stay linked.
        await db["emails"].insert_one({"id": "5", "owner_session": "alice", "accountEmail": "alice@example.com",
                                       "message_timestamp": datetime.now(UTC)})
        await main._start_mail_retention(db)
        links = await db["session_accounts"].find({}).to_list(length=None)
        return remaining, {link["_id"]: sorted(link["emails"]) for link in links}

    remaining, links = asyncio.run(scenario())
    assert remaining == 0
    assert links == {"alice": ["alice.work@example.com", "alice@example.com"], "bob": ["bob@example.com"]}


def test_nothing_is_deleted_if_the_links_cannot_be_saved():
    class LinksUnavailable:
        def __init__(self, db):
            self._db = db

        def __getitem__(self, name):
            if name == "session_accounts":
                raise PyMongoError("unavailable")
            return self._db[name]

    async def scenario():
        db = await _old_mail_of_two_users()
        await main._start_mail_retention(LinksUnavailable(db))
        return await db["emails"].count_documents({})

    assert asyncio.run(scenario()) == 4


def test_starting_the_app_turns_retention_on(monkeypatch):
    db = asyncio.run(_old_mail_of_two_users())
    asyncio.run(db["tasks"].insert_one({"expires_at": datetime.now(UTC) - timedelta(days=1)}))

    async def nothing():
        pass

    monkeypatch.setattr(main, "connect_db", nothing)
    monkeypatch.setattr(main, "close_db", nothing)
    monkeypatch.setattr(main, "get_db", lambda: db)
    monkeypatch.setattr(main, "warmup", lambda: None)
    with TestClient(main.app):
        assert asyncio.run(db["emails"].count_documents({})) == asyncio.run(db["tasks"].count_documents({})) == 0


def test_sync_stores_the_window_and_never_downloads_deleted_mail_again(monkeypatch):
    """Listing older mail would download, embed, and label it again on every sync."""
    monkeypatch.setattr(main, "BATCH_SECONDS", 0)
    now = datetime.now(UTC)
    gmail = harness.FakeGmail([harness.to_gmail_message(e, now) for e in EMAILS if e["account"] == PRIMARY])

    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await main._start_mail_retention(db)
        await db["gmail_accounts"].insert_one({"email": PRIMARY, "owner_session": "alice", "token_json": "{}"})
        with harness.fake_google(main, {PRIMARY: gmail}):
            await main.sync_account(db, PRIMARY, "alice")
            stored = await db["emails"].distinct("id")
            gmail.get = None  # downloading anything now fails the sync
            await main.sync_account(db, PRIMARY, "alice")
        return stored, await db["gmail_accounts"].find_one({})

    stored, account = asyncio.run(scenario())
    assert set(stored) == {e["id"] for e in EMAILS if e["account"] == PRIMARY and e["age_days"] < 14}
    assert account["sync_failed"] == 0 and account["sync_problem"] is None
