"""Syncing makes the stored mail match the last 7 days of Gmail, whatever goes wrong on the way."""

import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import FakeProfile
from evals import harness
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
from httplib2 import Response
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import DuplicateKeyError, PyMongoError

main = harness.import_main()
ALICE, BOB = "alice@example.com", "bob@example.com"
START_SYNC = main.start_sync  # the sign_in fixture replaces it
DOWNLOADS_PER_MINUTE = main.SYNC_BATCH * 60 / main.BATCH_SECONDS  # the db fixture removes the pause


class Mailbox(harness.FakeGmail):
    """A mailbox that tests can change, and that remembers what was downloaded."""

    def __init__(self, count: int, address: str = ALICE):
        super().__init__([])
        self.address, self.downloads, self.errors = address, [], {}
        for i in range(count):
            self.receive(f"m{i:03}", age_days=i % 7)

    def receive(self, email_id: str, age_days: float = 0, labels: tuple = ("INBOX",)):
        fixture = {"id": email_id, "thread": email_id, "account": self.address, "age_days": age_days,
                   "from": "Sam <sam@example.com>", "subject": f"Subject {email_id}", "labels": list(labels),
                   "text": f"The invoice number is {email_id}."}
        self._by_id[email_id] = harness.to_gmail_message(fixture, datetime.now(UTC))

    def label(self, email_id: str, *labels: str):
        self._by_id[email_id]["labelIds"] = list(labels)

    def get(self, id, **kwargs):
        self.downloads.append(id)
        if id in self.errors:
            return harness._Call(error=self.errors[id])
        return super().get(id=id, **kwargs)

    def getProfile(self, userId):
        return FakeProfile(self.address)


def gmail_error(status: int) -> HttpError:
    return HttpError(Response({"status": status}), b'{"error": {"message": "Backend Error"}}')


@pytest.fixture
def db(monkeypatch):
    db = AsyncMongoMockClient()["test"]
    asyncio.run(main._ensure_email_index(db))
    for owner, address in (("alice", ALICE), ("bob", BOB)):
        connect(db, address, owner)
    monkeypatch.setattr(main, "get_db", lambda: db)
    monkeypatch.setattr(main, "BATCH_SECONDS", 0)
    return db


def connect(db, address: str, owner: str):
    asyncio.run(db["gmail_accounts"].insert_one({"email": address, "owner_session": owner, "token_json": "{}"}))


def sync(db, gmail: Mailbox) -> dict:
    """Sync the mailbox's owner once. Returns their account, which says how it went."""

    async def run():
        with harness.fake_google(main, {gmail.address: gmail}):
            await main.sync_account(db, gmail.address, gmail.address.split("@")[0])
        return await db["gmail_accounts"].find_one({"email": gmail.address})

    gmail.downloads.clear()
    return asyncio.run(run())


def emails(db, owner: str = "alice") -> dict[str, dict]:
    docs = asyncio.run(db["emails"].find({"owner_session": owner}).to_list(length=None))
    assert len(docs) == len({d["id"] for d in docs})
    return {d["id"]: d for d in docs}


def chunk_ids(db, owner: str = "alice") -> list[str]:
    """The email ID of every chunk. Each test email makes exactly one."""
    return sorted(c["email_id"] for c in asyncio.run(
        db["email_chunks"].find({"ingest_key": owner}).to_list(length=None)))


# ── What a sync stores ────────────────────────────────────────────────────────


def test_the_whole_window_is_stored_and_a_second_sync_does_no_work(db, monkeypatch):
    gmail = Mailbox(300)
    gmail.receive("old", age_days=40)
    gmail.page_size = 100
    account = sync(db, gmail)
    assert emails(db).keys() == gmail._by_id.keys() - {"old"} and len(emails(db)) == 300
    assert chunk_ids(db) == sorted(emails(db))
    assert account["sync_failed"] == 0 and account["sync_problem"] is None

    def no_work(*_):
        raise AssertionError("nothing changed")

    for name in ("rebuild_chunks_for_emails", "_store_emails"):
        monkeypatch.setattr(main, name, no_work)
    assert sync(db, gmail)["sync_problem"] is None
    assert gmail.downloads == []


def test_stored_mail_follows_gmail(db):
    """Read, trashed, deleted, and spam. Another user's copy of the same IDs doesn't change."""
    gmail, bobs = Mailbox(6), Mailbox(6, BOB)
    gmail.label("m000", "INBOX", "UNREAD")
    sync(db, bobs)
    sync(db, gmail)
    assert [i for i, d in emails(db).items() if d["isUnread"]] == ["m000"]

    gmail.label("m000", "INBOX")
    gmail.label("m001", "INBOX", "UNREAD")
    gmail.label("m002", "TRASH")
    gmail.label("m003", "SPAM")
    del gmail._by_id["m004"]
    gmail.receive("new")
    sync(db, gmail)
    assert sorted(emails(db)) == chunk_ids(db) == ["m000", "m001", "m005", "new"]
    assert [i for i, d in emails(db).items() if d["isUnread"]] == ["m001"]
    assert gmail.downloads == ["new"]
    assert len(emails(db, "bob")) == len(chunk_ids(db, "bob")) == 6
    assert not any(d["isUnread"] for d in emails(db, "bob").values())


def test_header_names_in_any_case_are_read(db):
    gmail = Mailbox(1)
    for header, name in zip(gmail._by_id["m000"]["payload"]["headers"], ("FROM", "to", "SUBJECT", "date")):
        header["name"] = name
    sync(db, gmail)
    doc = emails(db)["m000"]
    assert (doc["sender"], doc["subject"]) == ("Sam <sam@example.com>", "Subject m000") and doc["date"]


# ── When something goes wrong ─────────────────────────────────────────────────


def test_one_bad_message_does_not_stop_the_others(db):
    gmail = Mailbox(5)
    gmail.errors = {"m001": gmail_error(500), "m003": harness._not_found()}
    good_payload = gmail._by_id["m002"]["payload"]
    gmail._by_id["m002"]["payload"] = {"headers": [{}]}  # can't be parsed
    account = sync(db, gmail)
    assert sorted(emails(db)) == ["m000", "m004"]
    assert account["sync_failed"] == 2 and account["sync_problem"] is None  # m003 no longer exists

    gmail.errors, gmail._by_id["m002"]["payload"] = {}, good_payload
    assert sync(db, gmail)["sync_failed"] == 0
    assert sorted(gmail.downloads) == ["m001", "m002", "m003"] and len(emails(db)) == 5


def test_nothing_is_deleted_when_the_listing_fails_halfway(db):
    gmail = Mailbox(6)
    sync(db, gmail)
    gmail.page_size, list_page = 2, gmail.list

    def broken(pageToken=None, **kwargs):
        return harness._Call(error=gmail_error(503)) if pageToken == "4" else list_page(pageToken=pageToken, **kwargs)

    gmail.list = broken
    assert sync(db, gmail)["sync_problem"] == "Gmail API error: Backend Error"
    assert len(emails(db)) == len(chunk_ids(db)) == 6


def test_a_sync_that_stops_halfway_keeps_what_it_has(db, monkeypatch):
    monkeypatch.setattr(main, "SYNC_BATCH", 2)
    gmail = Mailbox(6)
    gmail.errors = {"m003": RefreshError("invalid_grant")}
    assert sync(db, gmail)["sync_problem"] == "reconnect"
    assert sorted(emails(db)) == chunk_ids(db) == ["m000", "m001"]
    gmail.errors = {}
    assert sync(db, gmail)["sync_problem"] is None
    assert len(emails(db)) == 6 and "m000" not in gmail.downloads


def test_a_sync_gives_up_when_gmail_stops_answering(db, monkeypatch):
    monkeypatch.setattr(main, "SYNC_BATCH", 2)
    gmail = Mailbox(6)
    gmail.errors = {i: gmail_error(500) for i in gmail._by_id}
    assert sync(db, gmail)["sync_problem"] == "Gmail API error: Backend Error"
    assert len(gmail.downloads) == 2


def test_gmail_calls_are_retried(db, monkeypatch):
    retries = []
    monkeypatch.setattr(harness._Call, "execute", lambda self, num_retries=0: retries.append(num_retries) or self._value)
    sync(db, Mailbox(1))
    assert len(retries) == 3 and min(retries) >= 3  # two lists and a download


def test_downloads_stay_below_gmails_limit(db, monkeypatch):
    assert DOWNLOADS_PER_MINUTE * 60 < 6000  # quota units
    monkeypatch.setattr(main, "SYNC_BATCH", 2)
    monkeypatch.setattr(main, "BATCH_SECONDS", 0.2)
    start = time.perf_counter()
    sync(db, Mailbox(6))
    assert 0.4 <= time.perf_counter() - start  # it waits between batches, not after the last one


def test_the_status_says_how_far_back_mail_is_there(db, sign_in, monkeypatch):
    monkeypatch.setattr(main, "SYNC_BATCH", 2)
    gmail, browser, seen = Mailbox(5), sign_in(ALICE), []
    store = main._store_emails

    async def look_and_store(db, *args):
        seen.append((await asyncio.to_thread(browser.get, "/status")).json())
        await store(db, *args)

    monkeypatch.setattr(main, "_store_emails", look_and_store)
    assert sync(db, gmail)["sync_problem"] is None
    days = [round((datetime.now(UTC) - datetime.fromisoformat(s["mailSince"])) / timedelta(days=1), 3) for s in seen]
    assert days == [0, 1, 3] and [s["emailCount"] for s in seen] == [0, 2, 4]  # m000 is from today, m001 from yesterday
    after = browser.get("/status").json()
    assert (after["mailSince"], after["tasksReady"], after["emailCount"]) == (None, False, 5)

    gmail.receive("new")
    sync(db, gmail)
    assert seen[-1]["mailSince"] is None  # one batch: nothing to wait for


def test_a_sync_that_fails_is_not_still_getting_mail(db, monkeypatch):
    monkeypatch.setattr(main, "SYNC_BATCH", 2)
    gmail = Mailbox(6)
    gmail.errors = {"m003": RefreshError("invalid_grant")}
    assert sync(db, gmail)["sync_problem"] == "reconnect" and main._arriving == {}


def test_a_deleted_account_stops_the_sync(db, monkeypatch):
    monkeypatch.setattr(main, "SYNC_BATCH", 2)
    store = main._store_emails

    async def store_then_delete(db, session_id, batch):
        await db["gmail_accounts"].delete_one({"email": ALICE})
        await store(db, session_id, batch)

    monkeypatch.setattr(main, "_store_emails", store_then_delete)
    gmail = Mailbox(6)
    assert sync(db, gmail) is None
    assert len(gmail.downloads) == 2 and not emails(db) and not chunk_ids(db)


# ── Indexing ──────────────────────────────────────────────────────────────────


def test_an_email_whose_chunks_were_not_saved_gets_them_next_time(db, monkeypatch):
    async def fail(*_):
        raise PyMongoError("connection lost")

    gmail = Mailbox(3)
    with monkeypatch.context() as patch:
        patch.setattr(main, "rebuild_chunks_for_emails", fail)
        assert sync(db, gmail)["sync_problem"] == "Something went wrong."
    assert len(emails(db)) == 3 and chunk_ids(db) == []
    sync(db, gmail)
    assert chunk_ids(db) == sorted(emails(db)) and gmail.downloads == []


def test_a_new_index_version_indexes_stored_mail_again(db, monkeypatch):
    gmail = Mailbox(3)
    sync(db, gmail)
    asyncio.run(db["email_chunks"].update_many({}, {"$set": {"text": "from the old chunker"}}))
    monkeypatch.setattr(main, "INDEX_VERSION", "new-model/new-chunker")
    sync(db, gmail)
    assert gmail.downloads == [] and chunk_ids(db) == sorted(emails(db))
    assert not asyncio.run(db["email_chunks"].count_documents({"text": "from the old chunker"}))
    assert {d["index_version"] for d in emails(db).values()} == {"new-model/new-chunker"}


def test_mail_stored_without_a_body_is_downloaded_again(db):
    gmail = Mailbox(2)
    sync(db, gmail)
    asyncio.run(db["emails"].update_one({"id": "m001"}, {"$unset": {"body": "", "content_hash": ""}}))
    sync(db, gmail)
    assert gmail.downloads == ["m001"] and emails(db)["m001"]["body"] == "The invoice number is m001."


# ── No duplicates ─────────────────────────────────────────────────────────────


def test_two_syncs_at_once_are_one_sync(db):
    gmail = Mailbox(4)

    async def scenario():
        with harness.fake_google(main, {ALICE: gmail}):
            first, second = main.start_sync(db, ALICE, "alice"), main.start_sync(db, ALICE, "alice")
            assert first is second
            await first
            assert main._syncs == {}
            await main.start_sync(db, ALICE, "alice")

    asyncio.run(scenario())
    assert sorted(gmail.downloads) == sorted(emails(db)) == chunk_ids(db)


def test_copies_from_overlapping_syncs_are_removed_at_startup():
    async def scenario():
        db = AsyncMongoMockClient()["test"]
        rows = [("alice", "1"), ("alice", "1"), ("alice", "1"), ("alice", "2"), ("bob", "1")]
        await db["emails"].insert_many([{"owner_session": o, "id": i} for o, i in rows])
        await main._ensure_email_index(db)
        left = await db["emails"].find({}).to_list(length=None)
        with pytest.raises(DuplicateKeyError):
            await db["emails"].insert_one({"owner_session": "bob", "id": "1"})
        return sorted((d["owner_session"], d["id"]) for d in left)

    assert asyncio.run(scenario()) == [("alice", "1"), ("alice", "2"), ("bob", "1")]


# ── When syncs run ────────────────────────────────────────────────────────────


def test_the_background_sync_covers_every_signed_in_user(db):
    """One user's expired access doesn't stop the next one's sync."""
    connect(db, "carol@example.com", "carol")
    boxes = {ALICE: Mailbox(2), BOB: Mailbox(3, BOB), "carol@example.com": Mailbox(1, "carol@example.com")}
    boxes[ALICE].list = lambda **_: harness._Call(error=RefreshError("invalid_grant"))
    asyncio.run(db["sessions"].insert_many([
        {"_id": token, "owner_session": owner, "expires_at": datetime.now(UTC) + timedelta(days=1)}
        for token, owner in (("t1", "alice"), ("t2", "bob"), ("t3", "bob"))
    ]))

    async def scenario():
        with harness.fake_google(main, boxes):
            await main._sync_signed_in_users(db)

    asyncio.run(scenario())
    assert (len(emails(db)), len(emails(db, "bob")), len(emails(db, "carol"))) == (0, 3, 0)  # Carol is signed out


def test_the_app_answers_while_gmail_is_slow(db):
    gmail = Mailbox(3)
    download, list_page = gmail.get, gmail.list
    gmail.get = lambda **kwargs: time.sleep(0.2) or download(**kwargs)
    gmail.list = lambda **kwargs: time.sleep(0.2) or list_page(**kwargs)

    async def scenario():
        longest, last = 0.0, time.perf_counter()
        with harness.fake_google(main, {ALICE: gmail}):
            task = main.start_sync(db, ALICE, "alice")
            while not task.done():
                await asyncio.sleep(0.005)
                longest, last = max(longest, time.perf_counter() - last), time.perf_counter()
        return longest

    assert asyncio.run(scenario()) < 0.15
    assert len(emails(db)) == 3


def test_signing_in_and_the_sync_button_start_a_sync(sign_in, monkeypatch):
    db, gmail = AsyncMongoMockClient()["test"], Mailbox(3)
    list_page = gmail.list
    gmail.list = lambda **kwargs: time.sleep(0.1) or list_page(**kwargs)

    async def nothing():
        pass

    def finished(browser) -> dict:
        end = time.perf_counter() + 10
        assert browser.get("/status").json()["syncing"]
        while (status := browser.get("/status").json())["syncing"]:
            assert status["syncProblem"] is None and time.perf_counter() < end
            time.sleep(0.02)
        return status

    async def credentials_from_row(row):
        return harness.FakeCredentials(row["email"])

    for name, value in {"connect_db": nothing, "close_db": nothing, "get_db": lambda: db, "warmup": lambda: None,
                        "start_sync": START_SYNC, "build": lambda *_, **__: gmail}.items():
        monkeypatch.setattr(main, name, value)
    monkeypatch.setattr("gmail.build", lambda *_, **__: gmail)
    monkeypatch.setattr("gmail.credentials_from_row", credentials_from_row)
    with TestClient(main.app) as browser:
        sign_in(ALICE, browser)
        status = finished(browser)
        assert status["emailCount"] == 3 and status["lastSyncedAt"] <= time.time() and status["syncFailed"] == 0
        gmail.receive("new")
        gmail.receive("broken")
        gmail.errors = {"broken": gmail_error(500)}
        asyncio.run(db["gmail_accounts"].update_one({}, {"$set": {"sync_problem": "left by the last sync"}}))
        assert browser.post("/emails/sync").json() == {"ok": True}
        status = finished(browser)
        assert status["emailCount"] == 4 and status["syncFailed"] == 1 and status["syncProblem"] is None
        browser.cookies.clear()
        assert browser.post("/emails/sync").status_code == 401
