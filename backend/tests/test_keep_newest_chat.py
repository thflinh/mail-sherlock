"""The one-time move makes each user's newest chat their one chat, and deletes the others."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from evals import harness
from mongomock_motor import AsyncMongoMockClient
from scripts import keep_newest_chat as script

main = harness.import_main()
ALICE, BOB = "alice@example.com", "bob@example.com"
NOW = datetime.now(UTC)


def ago(**time) -> str:
    """As the page writes it: in UTC, with a Z."""
    return (NOW - timedelta(**time)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def pair(name, at=None, **reply) -> list[dict]:
    when = {"at": at} if at else {"time": "9:41 AM"}  # what chats had before December 26, 2026
    return [{"role": "user", "content": f"Q {name}", **when}, {"role": "ai", "content": f"A {name}", **when, **reply}]


def chat(name, messages, **saved) -> dict:
    """The server saved the time in UTC without saying so."""
    updated_at = (NOW - timedelta(**saved)).replace(tzinfo=None).isoformat()
    return {"id": name, "title": name, "messages": messages, "updated_at": updated_at}


@pytest.fixture
def db(monkeypatch):
    db = AsyncMongoMockClient()["test"]
    monkeypatch.setattr(main, "get_db", lambda: db)
    return db


def owner_of(db, address) -> str:
    return asyncio.run(db["gmail_accounts"].find_one({"email": address}))["owner_session"]


def save_chats(db, address, *chats) -> None:
    asyncio.run(db["chat_history"].insert_one(
        {"_id": owner_of(db, address), "active_conv_id": chats[0]["id"], "conversations": list(chats)}))


def keep(db, dry_run=False) -> dict:
    return asyncio.run(script.keep_newest(db, dry_run=dry_run))


def dump(db) -> dict:
    return {name: asyncio.run(db[name].find({}).sort("_id", 1).to_list(length=None))
            for name in sorted(asyncio.run(db.list_collection_names()))}


def shown(browser) -> list[dict]:
    return browser.get("/chat/history").json()["messages"]


def said(browser) -> list[str]:
    return [m["content"] for m in shown(browser)]


def test_the_newest_chat_becomes_the_one_chat(db, sign_in):
    browser = sign_in(ALICE)
    results = [{"id": "e1", "subject": "Lease"}]
    # The newest is the one that was saved last, not the last in the list or the open one.
    save_chats(db, ALICE,
               chat("old", pair("old", ago(days=3)), days=3),
               chat("newest", pair("1", ago(hours=2), results=results) + pair("2", ago(hours=1)), hours=1),
               chat("yesterday", pair("yesterday", ago(days=1)), days=1))
    assert keep(db) == {"moved": {"chats": 1, "messages": 4}, "deleted": {"chats": 2, "messages": 4}}
    messages = shown(browser)
    assert [m["content"] for m in messages] == ["Q 1", "A 1", "Q 2", "A 2"]
    assert messages[1]["results"] == results
    assert messages[1]["at"] == ago(hours=2)
    assert len({m["id"] for m in messages}) == 4
    assert not dump(db).get("chat_history")


def test_a_chat_without_a_question_is_not_the_newest(db, sign_in):
    browser = sign_in(ALICE)
    greeting = {"role": "ai", "content": "Hi alice!", "time": "9:40 AM"}
    save_chats(db, ALICE, chat("real", pair("real", ago(days=1)), days=1),
               chat("only a greeting", [greeting], hours=2), chat("empty", [], hours=1))
    keep(db)
    assert said(browser) == ["Q real", "A real"]


def test_messages_from_older_versions_of_the_page(db, sign_in):
    """They have no ID and no day, the first one is a greeting, and Claude's role had another name."""
    browser = sign_in(ALICE)
    messages = [{"role": "ai", "content": "Hi alice!", "time": "9:40 AM"}, *pair("1"), *pair("2")]
    messages[2]["role"] = "assistant"
    saved = chat("old", messages, days=2)
    save_chats(db, ALICE, saved)
    keep(db)
    assert [(m["role"], m["content"]) for m in shown(browser)] == [
        ("user", "Q 1"), ("ai", "A 1"), ("user", "Q 2"), ("ai", "A 2")]
    assert {m["at"] for m in shown(browser)} == {saved["updated_at"] + "+00:00"}
    assert not any("time" in m for m in shown(browser))


def test_messages_without_a_day_stay_before_the_later_ones(db, sign_in):
    browser = sign_in(ALICE)
    save_chats(db, ALICE, chat("mixed", pair("1") + pair("2", ago(hours=5)) + pair("3", ago(hours=4)), hours=4))
    keep(db)
    assert said(browser) == ["Q 1", "A 1", "Q 2", "A 2", "Q 3", "A 3"]
    assert shown(browser)[0]["at"][:19] == ago(hours=5)[:19]


def test_messages_older_than_14_days_are_deleted(db, sign_in):
    browser = sign_in(ALICE)
    save_chats(db, ALICE, chat("long", pair("old", ago(days=15)) + pair("new", ago(days=13)), days=13))
    assert keep(db) == {"moved": {"chats": 1, "messages": 2}, "deleted": {"messages": 2}}
    assert said(browser) == ["Q new", "A new"]
    # MongoDB deletes them 14 days after they were written, not 14 days after the move.
    (expires_at,) = {m["expires_at"].replace(tzinfo=UTC) for m in dump(db)["chat_messages"]}
    assert abs(expires_at - (NOW + timedelta(days=1))) < timedelta(seconds=1)


def test_a_chat_that_is_too_old_is_deleted(db, sign_in):
    browser = sign_in(ALICE)
    save_chats(db, ALICE, chat("old", pair("old", ago(days=20)), days=20))
    assert keep(db) == {"moved": {}, "deleted": {"chats": 1, "messages": 2}}
    assert said(browser) == []


def test_what_was_written_in_the_new_chat_stays_and_comes_last(db, sign_in):
    browser = sign_in(ALICE)
    browser.post("/chat/history", json={"messages": [{"id": "m1", "role": "user", "content": "new"}]})
    save_chats(db, ALICE, chat("old", pair("old", ago(hours=1)), hours=1))
    keep(db)
    assert said(browser) == ["Q old", "A old", "new"]


def test_everyone_gets_their_own_chat(db, sign_in):
    alice, bob = sign_in(ALICE), sign_in(BOB)
    save_chats(db, ALICE, chat("same-id", pair("alice", ago(hours=1)), hours=1))
    save_chats(db, BOB, chat("same-id", pair("bob", ago(hours=2)), hours=2))
    assert keep(db)["moved"] == {"chats": 2, "messages": 4}
    assert said(alice) == ["Q alice", "A alice"]
    assert said(bob) == ["Q bob", "A bob"]


def test_dry_run_changes_nothing_and_predicts_the_real_run(db, sign_in):
    sign_in(ALICE)
    sign_in(BOB)
    save_chats(db, ALICE, chat("a", pair("a", ago(days=16)) + pair("b", ago(days=1)), days=1), chat("c", pair("c"), days=2))
    save_chats(db, BOB, chat("d", pair("d"), days=30))
    before = dump(db)
    predicted = keep(db, dry_run=True)
    assert dump(db) == before
    assert keep(db) == predicted == {"moved": {"chats": 1, "messages": 2}, "deleted": {"chats": 2, "messages": 6}}


def test_running_it_again_changes_nothing(db, sign_in):
    browser = sign_in(ALICE)
    save_chats(db, ALICE, chat("a", pair("a", ago(hours=1)), hours=1))
    history = dump(db)["chat_history"]
    keep(db)
    before = dump(db)
    assert keep(db) == {"moved": {}, "deleted": {}}
    assert dump(db) == before
    # It stopped after the messages were moved and before the old chats were deleted.
    asyncio.run(db["chat_history"].insert_many(history))
    keep(db)
    assert said(browser) == ["Q a", "A a"]


@pytest.mark.parametrize("dry_run", [True, False])
def test_it_waits_for_the_move_to_google_accounts(db, dry_run):
    """That script finds the owners of old chats, so without it they would be moved to nobody."""
    asyncio.run(db["settings"].insert_one({"_id": "gmail_accounts", "accounts": []}))
    asyncio.run(db["chat_history"].insert_one({"_id": "laptop", "conversations": [chat("a", pair("a"), hours=1)]}))
    before = dump(db)
    with pytest.raises(SystemExit, match="migrate_accounts"):
        keep(db, dry_run=dry_run)
    assert dump(db) == before
