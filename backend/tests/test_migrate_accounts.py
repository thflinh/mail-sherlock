"""The one-time migration gives stored data to the right Google account, and never to someone else."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from evals import harness
from mongomock_motor import AsyncMongoMockClient
from scripts import migrate_accounts as migration

main = harness.import_main()
ALICE, BOB, CAROL, DAN, ERIN = (f"{name}@example.com" for name in ("alice", "bob", "carol", "dan", "erin"))


def mail(browser, address, *ids):
    return [{"id": i, "owner_session": browser, "accountEmail": address, "subject": f"{address} {i}",
             "message_timestamp": datetime.now(UTC) - timedelta(days=1)} for i in ids]


def chats(browser, *conversations):
    """Conversations are (id, day) pairs."""
    return {"_id": browser, "active_conv_id": conversations[-1][0], "conversations": [
        {"id": i, "title": i, "messages": [{"role": "user", "content": i}], "updated_at": f"2026-12-{day:02d}"}
        for i, day in conversations]}


async def old_database():
    db = AsyncMongoMockClient()["test"]
    await db["settings"].insert_many([
        {"_id": "gmail_accounts", "accounts": [
            {"email": ALICE, "session_id": "alice-laptop", "token_json": '{"token": "old"}', "last_sync_at": 1},
            {"email": ALICE, "session_id": "alice-phone", "token_json": '{"token": "new"}', "last_sync_at": 2},
            {"email": BOB, "session_id": "shared", "token_json": '{"token": "bob"}', "last_sync_at": 3},
            {"email": "single-user-era@example.com", "token_json": '{"token": "x"}'},
        ]},
        {"_id": "oauth", "gmail_address": ALICE},
        {"_id": "oauth_token", "token_json": "{}"},
        {"_id": "oauth_token:alice-laptop", "token_json": "{}"},
        {"_id": "active_account:alice-laptop", "active": ALICE},
    ])
    # Carol signed out, and her mail is long gone. Carol also used Bob's browser before sign-out ended sessions.
    await db["session_accounts"].insert_many([{"_id": "carol-gone", "emails": [CAROL]},
                                              {"_id": "shared", "emails": [CAROL]}])
    await db["emails"].insert_many([
        *mail("alice-laptop", ALICE, "a1", "a2"), *mail("alice-phone", ALICE, "a2", "a3"),
        *mail("shared", CAROL, "c1"), *mail("shared", BOB, "b1"),
        *mail("erin-gone", ERIN, "e1"),  # signed out after the last app start, so only this mail names them
        *mail(None, ALICE, "unowned"), {"id": "mock", "owner_session": "seeded"},
    ])
    await db["email_chunks"].insert_many([
        {"ingest_key": browser, "email_id": i, "text": i} for browser, i in
        [("alice-laptop", "a1"), ("alice-laptop", "a2"), ("alice-phone", "a2"), ("alice-phone", "a3"),
         ("shared", "c1"), ("shared", "b1"), ("seeded", "mock")]])
    await db["events"].insert_many([
        {"_id": e, "owner_session": browser, "title": e, "date": "2026-12-24"} for e, browser in
        [("alice-event", "alice-phone"), ("carol-event", "carol-gone"), ("shared-event", "shared"), ("lost", "nobody")]])
    await db["events"].insert_one({"_id": "ancient", "title": "from before records had owners"})
    await db["chat_history"].insert_many([
        chats("alice-laptop", ("alice-1", 1), ("alice-3", 3)), chats("alice-phone", ("alice-2", 2)),
        chats("carol-gone", ("carol-1", 1)), chats("erin-gone", ("erin-1", 1)),
        chats("shared", ("whose", 1)), chats("nobody", ("lost", 1))])
    await db["users_auth"].insert_one({"_id": "u1", "email": DAN, "password_hash": "x"})
    await db["auth_sessions"].insert_one({"_id": "t1", "user_id": "u1"})
    return db


async def dump(db) -> dict:
    return {name: await db[name].find({}).sort("_id", 1).to_list(length=None)
            for name in sorted(await db.list_collection_names())}


@pytest.fixture
def db(monkeypatch):
    db = asyncio.run(old_database())
    monkeypatch.setattr(main, "get_db", lambda: db)
    return db


def migrate(db, dry_run=False) -> dict:
    return asyncio.run(migration.migrate(db, dry_run=dry_run))


def sees(db, browser, address) -> dict:
    """What a signed-in browser gets, with the mail behind it."""
    owner = asyncio.run(db["gmail_accounts"].find_one({"email": address}))["owner_session"]
    history = asyncio.run(db["chat_history"].find_one({"_id": owner})) or {"conversations": []}
    return {
        "events": [e["title"] for e in browser.get("/events").json()["events"]],
        "chats": [c["id"] for c in reversed(history["conversations"])],  # the app shows only the new chat
        "mail": sorted(asyncio.run(db["emails"].distinct("id", {"owner_session": owner}))),
        "chunks": sorted(c["email_id"] for c in asyncio.run(
            db["email_chunks"].find({"ingest_key": owner}).to_list(length=None))),
    }


def test_each_user_finds_their_own_data_after_signing_in(db, sign_in):
    migrate(db)
    assert sees(db, sign_in(ALICE), ALICE) == {
        "events": ["alice-event"], "chats": ["alice-3", "alice-2", "alice-1"],
        "mail": ["a1", "a2", "a3"], "chunks": ["a1", "a2", "a3"]}
    # Carol had signed out before the migration.
    assert sees(db, sign_in(CAROL), CAROL) == {
        "events": ["carol-event"], "chats": ["carol-1"], "mail": ["c1"], "chunks": ["c1"]}
    assert sees(db, sign_in(ERIN), ERIN) == {"events": [], "chats": ["erin-1"], "mail": ["e1"], "chunks": []}
    # Chats and events from the shared browser could be Carol's, so Bob gets only his mail.
    assert sees(db, sign_in(BOB), BOB) == {"events": [], "chats": [], "mail": ["b1"], "chunks": ["b1"]}


def test_people_who_signed_in_before_the_migration_keep_both(db, sign_in):
    browser = sign_in(ALICE)
    browser.post("/events", json={"title": "new-event", "date": "2026-12-25"})
    browser.post("/chat/history", json={"messages": [{"id": "m1", "role": "user", "content": "new"}]})
    owner = asyncio.run(db["gmail_accounts"].find_one({"email": ALICE}))["owner_session"]
    asyncio.run(db["emails"].insert_many(mail(owner, ALICE, "a3", "a4")))
    migrate(db)
    seen = sees(db, browser, ALICE)
    assert seen["events"] == ["alice-event", "new-event"]
    assert set(seen["chats"]) == {"alice-1", "alice-2", "alice-3"}
    assert [m["content"] for m in browser.get("/chat/history").json()["messages"]] == ["new"]
    assert seen["mail"] == ["a1", "a2", "a3", "a4"]
    assert asyncio.run(db["emails"].count_documents({"owner_session": owner})) == 4
    # The connection from signing in is newer than the one in the old document.
    account = asyncio.run(db["gmail_accounts"].find_one({"email": ALICE}))
    assert json.loads(account["token_json"])["refresh_token"] == "alice@example.com-token"


def test_connections_carry_over_without_signing_in(db):
    migrate(db)
    accounts = {a["email"]: a for a in asyncio.run(db["gmail_accounts"].find({}).to_list(length=None))}
    assert {e: a.get("token_json") for e, a in accounts.items()} == {
        ALICE: '{"token": "new"}', BOB: '{"token": "bob"}', CAROL: None, ERIN: None}
    assert accounts[ALICE]["last_sync_at"] == 2


def test_nothing_is_left_without_an_owner(db):
    migrate(db)
    left = asyncio.run(dump(db))
    owners = {a["owner_session"] for a in left["gmail_accounts"]}
    assert owners.isdisjoint({"alice-laptop", "alice-phone", "shared", "carol-gone", "nobody", "seeded"})
    for name, field in migration.OWNER_FIELDS.items():
        assert {d.get(field) for d in left[name]} <= owners
    assert "whose" not in str(left) and "single-user-era" not in str(left)
    assert not any(left.get(name) for name in ("settings", "users_auth", "auth_sessions", "session_accounts"))


def test_dry_run_changes_nothing_and_predicts_the_real_run(db):
    before = asyncio.run(dump(db))
    predicted = migrate(db, dry_run=True)
    assert asyncio.run(dump(db)) == before
    assert migrate(db) == predicted == {
        "moved": {"connections": 2, "emails": 6, "email_chunks": 5, "events": 2, "chat_history": 4},
        "deleted": {"emails": 3, "email_chunks": 2, "events": 3, "chat_history": 2, "users_auth": 1}}


def test_running_it_again_changes_nothing(db):
    migrate(db)
    asyncio.run(main._start_mail_retention(db))  # an app start in between saves the links again
    before = asyncio.run(dump(db))
    before.pop("session_accounts")
    assert migrate(db) == {"moved": {}, "deleted": {}}
    after = asyncio.run(dump(db))
    after.pop("session_accounts", None)
    assert after == before


def test_only_the_20_newest_chats_are_kept(db, sign_in):
    many = [(f"old-{day}", day) for day in range(4, 24)]
    asyncio.run(db["chat_history"].insert_one(chats("alice-tablet", *many)))
    asyncio.run(db["session_accounts"].insert_one({"_id": "alice-tablet", "emails": [ALICE]}))
    migrate(db)
    assert sees(db, sign_in(ALICE), ALICE)["chats"] == [i for i, _ in reversed(many)]
