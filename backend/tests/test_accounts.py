"""A user is a Google account: any browser that signs in with it sees its data, and only its data."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import gmail
import pytest
from evals import harness
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError, TransportError
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import DuplicateKeyError

main = harness.import_main()
ALICE, BOB = "alice@example.com", "bob@example.com"
COOKIE = main.OWNER_SESSION_COOKIE
CHAT = {"messages": [{"id": "m1", "role": "user", "content": "private question"}]}


@pytest.fixture
def db(monkeypatch):
    db = AsyncMongoMockClient()["test"]
    asyncio.run(main._ensure_sign_in_indexes(db))
    asyncio.run(main._ensure_chat_indexes(db))
    monkeypatch.setattr(main, "get_db", lambda: db)
    monkeypatch.setattr("search.ALLOW_SEED", False)
    return db


def add_data(browser):
    browser.post("/events", json={"title": "Doctor visit", "date": "2026-12-24"})
    browser.post("/chat/history", json=CHAT)
    assert browser.post("/watches", json={"proposal_id": "1", "what": "x", "since": "2026-12-24T10:00:00Z"}).status_code == 200


def visible(browser) -> tuple[list, list, list]:
    return (
        browser.get("/status").json()["accounts"],
        [e["title"] for e in browser.get("/events").json().get("events", [])],
        chat(browser),
    )


def chat(browser) -> list[str]:
    return [m["content"] for m in browser.get("/chat/history").json().get("messages", [])]


def say(browser, *texts: str):
    """Save a question and its reply, as the page does when a reply ends."""
    messages = [{"id": f"id of {text}", "role": role, "content": text} for role, text in zip(("user", "ai"), texts)]
    assert browser.post("/chat/history", json={"messages": messages}).status_code == 200


def owner_of(db, address: str) -> str:
    return asyncio.run(db["gmail_accounts"].find_one({"email": address}))["owner_session"]


def gmail_with(address: str, **changes) -> harness.FakeGmail:
    """A mailbox with three recent emails."""
    now = datetime.now(UTC)
    emails = [e for e in harness.load_emails() if e["age_days"] <= 7][:3]
    gmail = harness.FakeGmail([harness.to_gmail_message({**e, "account": address}, now) for e in emails])
    for name, method in changes.items():
        setattr(gmail, name, method)
    return gmail


# ── Signing in and out ────────────────────────────────────────────────────────


def test_one_google_account_sees_the_same_data_in_two_browsers(db, sign_in):
    laptop, phone = sign_in(ALICE), sign_in(ALICE)
    add_data(laptop)
    assert visible(phone) == visible(laptop) == ([ALICE], ["Doctor visit"], ["private question"])
    assert laptop.cookies[COOKIE] != phone.cookies[COOKIE]


def test_the_next_person_on_a_browser_sees_only_their_own_data(db, sign_in):
    """Even if the last one never signed out."""
    browser = sign_in(ALICE)
    add_data(browser)
    alices_cookie = browser.cookies[COOKIE]
    sign_in(BOB, browser)
    assert visible(browser) == ([BOB], [], [])
    assert TestClient(main.app, cookies={COOKIE: alices_cookie}).get("/events").status_code == 401


def test_signing_out_ends_this_session_only_and_keeps_the_data(db, sign_in):
    laptop, phone = sign_in(ALICE), sign_in(ALICE)
    add_data(laptop)
    copied_cookie = laptop.cookies[COOKIE]
    assert laptop.post("/auth/logout").status_code == 200

    assert COOKIE not in laptop.cookies
    assert visible(laptop) == ([], [], [])
    # The page saves a chat when its reply ends, which can be just after signing out.
    assert laptop.post("/chat/history", json=CHAT).status_code == 401
    assert TestClient(main.app, cookies={COOKIE: copied_cookie}).get("/events").status_code == 401
    assert visible(phone) == ([ALICE], ["Doctor visit"], ["private question"])
    assert visible(sign_in(ALICE, laptop)) == visible(phone)


def test_an_event_from_an_email_can_only_be_deleted_by_its_owner(db, sign_in):
    alice, bob = sign_in(ALICE), sign_in(BOB)
    task = {"title": "Send the receipt", "date": "2026-12-27", "source_email_id": "m1"}
    event = alice.post("/events", json=task).json()["event"]
    assert event["source"] == "from_email"
    bob.delete(f"/events/{event['id']}")
    [saved] = alice.get("/events").json()["events"]
    assert {key: saved[key] for key in task} == task
    alice.delete(f"/events/{event['id']}")
    assert alice.get("/events").json()["events"] == []


def test_an_event_can_be_ticked_and_unticked_by_its_owner(db, sign_in):
    alice, bob = sign_in(ALICE), sign_in(BOB)
    event = alice.post("/events", json={"title": "Doctor visit", "date": "2026-12-24"}).json()["event"]
    for done in (True, False):
        assert alice.put(f"/events/{event['id']}/done", json={"done": done}).json() == {"ok": True}
        assert bob.put(f"/events/{event['id']}/done", json={"done": not done}).status_code == 404
        [saved] = alice.get("/events").json()["events"]
        assert saved == {**event, "done": done}


def test_sessions_expire(sign_in, monkeypatch):
    # No indexes here, because MongoDB can take a minute to delete an expired session.
    db = AsyncMongoMockClient()["test"]
    monkeypatch.setattr(main, "get_db", lambda: db)
    browser = sign_in(ALICE)
    session = asyncio.run(db["sessions"].find_one({}))
    lasts = session["expires_at"].replace(tzinfo=UTC) - datetime.now(UTC)
    assert timedelta(days=29) < lasts <= timedelta(days=30)
    past = {"$set": {"expires_at": datetime.now(UTC) - timedelta(seconds=1)}}
    asyncio.run(db["sessions"].update_one({}, past))
    assert browser.get("/events").status_code == 401
    assert browser.get("/status").json()["accounts"] == []


def test_an_owner_id_is_not_a_way_in(db, sign_in):
    """It used to be: before Phase 4 the cookie was the owner ID itself."""
    sign_in(ALICE)
    old_browser = TestClient(main.app, cookies={COOKIE: owner_of(db, ALICE)})
    assert old_browser.get("/events").status_code == 401


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", "/events", None),
    ("POST", "/events", {"title": "x", "date": "2026-12-24"}),
    ("PUT", "/events/1/done", {"done": True}),
    ("DELETE", "/events/1", None),
    ("GET", "/tasks", None),
    ("PUT", "/tasks/setting", {"on": True}),
    ("PATCH", "/tasks/1", {"status": "done"}),
    ("POST", "/ask", {"query": "x"}),
    ("POST", "/chat", {"messages": [{"role": "user", "content": "x"}]}),
    ("GET", "/email/1", None),
    ("GET", "/chat/history", None),
    ("POST", "/chat/history", CHAT),
    ("DELETE", "/chat/history", None),
    ("POST", "/chat/daily", {"utc_offset": 0}),
    ("PUT", "/chat/daily/setting", {"on": False, "days": "all"}),
    ("POST", "/emails/sync", None),
    ("DELETE", "/auth/account", None),
    ("PUT", "/style", {"note": "Short."}),
    ("POST", "/style/learn", None),
    ("POST", "/drafts", {"id": "1", "account": ALICE, "email_id": "1", "text": "x"}),
    ("GET", "/watches", None),
    ("POST", "/watches", {"proposal_id": "1", "what": "x", "since": "2026-12-24T10:00:00Z"}),
    ("PATCH", "/watches/1", {"running": False}),
])
def test_signed_out_browsers_get_401_and_no_session(db, method, path, body):
    response = TestClient(main.app).request(method, path, json=body)
    assert response.status_code == 401
    assert "set-cookie" not in response.headers


def test_a_login_only_works_in_the_browser_that_started_it(db, sign_in):
    """Otherwise a link could sign a victim in to the attacker's account."""
    attacker, victim = TestClient(main.app), TestClient(main.app)
    google = attacker.get("/auth/login", follow_redirects=False).headers["location"]
    response = victim.get("/auth/callback", params={"code": BOB, "state": google.split("state=")[1]})
    assert response.status_code == 401 and COOKIE not in victim.cookies
    assert asyncio.run(db["gmail_accounts"].count_documents({})) == 0


@pytest.mark.parametrize(("address", "secure"), [("https://mail.example.com", True), ("http://localhost:8000", False)])
def test_cookies_are_secure_when_the_public_address_is_https(db, sign_in, monkeypatch, address, secure):
    """Behind nginx the app itself is always called over plain http, as it is here."""
    monkeypatch.setattr(main, "BACKEND_URL", address)
    login = TestClient(main.app).get("/auth/login", follow_redirects=False)
    state = login.headers["location"].split("state=")[1]
    callback = TestClient(main.app, cookies={main.LOGIN_STATE_COOKIE: state}).get(
        "/auth/callback", params={"code": ALICE, "state": state})
    for response in (login, callback):
        assert ("Secure" in response.headers["set-cookie"]) == secure
        assert "HttpOnly" in response.headers["set-cookie"]


@pytest.mark.parametrize("path", ["/auth/signup", "/auth/login/email", "/auth/session/logout"])
def test_password_login_is_gone(db, path):
    body = {"name": "x", "email": ALICE, "password": "12345678", "token": "x"}
    assert TestClient(main.app).post(path, json=body).status_code in (404, 405)


# ── The chat ──────────────────────────────────────────────────────────────────


def test_messages_from_two_browsers_are_both_kept(db, sign_in):
    """Each browser used to save its own copy of the whole chat, so one could erase what the other had added."""
    laptop, phone = sign_in(ALICE), sign_in(ALICE)
    say(laptop, "laptop 1", "reply 1")
    say(phone, "phone 1", "reply 2")  # it was opened before the laptop's question, and doesn't know it
    say(laptop, "laptop 2", "reply 3")
    assert chat(laptop) == chat(phone) == ["laptop 1", "reply 1", "phone 1", "reply 2", "laptop 2", "reply 3"]


def test_a_message_comes_back_as_it_was_and_is_saved_once(db, sign_in):
    browser = sign_in(ALICE)
    reply = {"id": "r", "role": "ai", "content": "It is [^1]", "at": "2026-12-26T16:50:00.123Z", "total": 60, "mode": "find",
             "results": [{"id": "e1", "subject": "Hi"}], "context": {"result_ids": ["e1"]}, "steps": [{"text": "a", "done": "b"}]}
    # The page sends a message again if it got no answer the first time.
    for messages in ([reply], [reply, {"id": "q", "role": "user", "content": "next"}]):
        assert browser.post("/chat/history", json={"messages": messages}).status_code == 200
    saved = browser.get("/chat/history").json()["messages"]
    assert saved == [reply, {"id": "q", "role": "user", "content": "next"}]


def test_nobody_can_read_change_or_clear_the_chat_of_someone_else(db, sign_in):
    alice, bob = sign_in(ALICE), sign_in(BOB)
    say(alice, "alice's question")
    assert chat(bob) == []
    message = {"id": "id of alice's question", "role": "user", "content": "bob's text", "owner_session": owner_of(db, ALICE)}
    assert bob.post("/chat/history", json={"messages": [message]}).status_code == 200
    assert (chat(alice), chat(bob)) == (["alice's question"], ["bob's text"])
    assert bob.delete("/chat/history").status_code == 200
    assert (chat(alice), chat(bob)) == (["alice's question"], [])


def test_clearing_the_chat_clears_it_in_every_browser(db, sign_in):
    laptop, phone = sign_in(ALICE), sign_in(ALICE)
    say(laptop, "question", "reply")
    phone.delete("/chat/history")
    assert chat(laptop) == [] and asyncio.run(db["chat_messages"].count_documents({})) == 0


def test_messages_are_gone_after_14_days(db, sign_in):
    browser = sign_in(ALICE)
    say(browser, "old")
    say(browser, "new")
    messages, now = db["chat_messages"], datetime.now(UTC)
    saved = asyncio.run(messages.find_one({"id": "id of new"}))
    assert abs(saved["expires_at"].replace(tzinfo=UTC) - now - timedelta(days=14)) < timedelta(minutes=1)
    # MongoDB deletes them by itself, but that can take a minute, so reading skips them too.
    assert asyncio.run(messages.index_information())["expires_at_1"]["expireAfterSeconds"] == 0
    asyncio.run(messages.insert_one({**{k: v for k, v in saved.items() if k != "_id"}, "id": "x", "message": {"content": "expired"},
                                     "expires_at": now - timedelta(seconds=1)}))
    assert chat(browser) == ["old", "new"]


def test_only_the_newest_messages_are_shown(db, sign_in, monkeypatch):
    monkeypatch.setattr(main, "CHAT_SHOWN", 3)
    browser = sign_in(ALICE)
    say(browser, "q1", "r1")
    say(browser, "q2", "r2")
    assert chat(browser) == ["r1", "q2", "r2"]


# ── Many users at once ────────────────────────────────────────────────────────


class SlowDB:
    """Lets other tasks run between any two database calls, as a remote database does."""

    def __init__(self, target):
        self._target = target

    def __getitem__(self, name):
        return SlowDB(self._target[name])

    def __getattr__(self, name):
        method = getattr(self._target, name)

        async def slow(*args, **kwargs):
            await asyncio.sleep(0.001)
            result = await method(*args, **kwargs)
            await asyncio.sleep(0.001)
            return result

        return slow


def test_connections_made_at_the_same_time_all_survive(db, monkeypatch):
    """They used to share one document that every sign-in and sync rewrote in full."""
    creds = main.Credentials(token="new")
    users = [f"user{i}@example.com" for i in range(5)]

    async def nothing_new(*_):
        return 0

    monkeypatch.setattr(main, "_sync_window", nothing_new)

    async def scenario():
        slow = SlowDB(db)
        owner = await main._connect_gmail_account(slow, ALICE, creds)
        await asyncio.gather(
            *(main._connect_gmail_account(slow, u, creds) for u in users),
            main.sync_account(slow, ALICE, owner),
            gmail.persist_refreshed_credentials(slow, ALICE, main.Credentials(token="refreshed")),
        )
        return await db["gmail_accounts"].find({}).to_list(length=None)

    accounts = {a["email"]: a for a in asyncio.run(scenario())}
    assert accounts.keys() == {ALICE, *users}
    assert len({a["owner_session"] for a in accounts.values()}) == 6
    assert accounts[ALICE]["last_sync_at"] > 0
    assert json.loads(accounts[ALICE]["token_json"])["token"] == "refreshed"


def test_two_first_sign_ins_at_the_same_moment_share_one_owner(db):
    """MongoDB can report a duplicate to the slower one instead of updating the new account."""
    accounts, owners = db["gmail_accounts"], []

    class Losing:
        async def find_one_and_update(self, *args, **kwargs):
            if not owners:
                owners.append((await accounts.find_one_and_update(*args, **kwargs))["owner_session"])
                raise DuplicateKeyError("duplicate email")
            return await accounts.find_one_and_update(*args, **kwargs)

    owner = asyncio.run(main._connect_gmail_account({"gmail_accounts": Losing()}, ALICE, main.Credentials(token="x")))
    assert [owner] == owners


def test_an_address_cannot_get_two_owners(db):
    async def insert_twice():
        for owner in ("a", "b"):
            await db["gmail_accounts"].insert_one({"email": ALICE, "owner_session": owner})

    with pytest.raises(DuplicateKeyError):
        asyncio.run(insert_twice())


# ── Expired Google access ─────────────────────────────────────────────────────


def sync(browser, address, gmail, *, refresh_error=None) -> dict:
    """Run a sync, and return what the page then sees."""
    db = main.get_db()

    class Expired(harness.FakeCredentials):
        valid, expired = False, True

        def refresh(self, _request):
            raise refresh_error

    credentials = Expired if refresh_error else harness.FakeCredentials
    with harness.fake_google(main, {address: gmail}), mock.patch.object(harness, "FakeCredentials", credentials):
        asyncio.run(main.sync_account(db, address, owner_of(db, address)))
    return browser.get("/status").json()


def test_expired_access_asks_the_user_to_reconnect(db, sign_in):
    browser = sign_in(ALICE)
    expired = RefreshError("invalid_grant: Token has been expired or revoked.")
    status = sync(browser, ALICE, gmail_with(ALICE), refresh_error=expired)
    assert status["syncProblem"] == "reconnect" and status["lastSyncedAt"] is None and status["emailCount"] == 0

    sign_in(ALICE, browser)
    status = sync(browser, ALICE, gmail_with(ALICE))
    assert status["syncProblem"] is None and status["lastSyncedAt"] and status["emailCount"] == 3


def test_the_page_gets_the_name_on_the_mail_the_user_sent(db, sign_in):
    browser = sign_in(ALICE)
    assert sync(browser, ALICE, gmail_with(ALICE))["name"] == ""  # nothing sent yet, so the page uses the address
    sent = {"_id": "sent-1", "owner_session": owner_of(db, ALICE), "sender": f"Alice Moreau <{ALICE}>"}
    asyncio.run(db["emails"].insert_one(sent))
    assert browser.get("/status").json()["name"] == "Alice Moreau"
    assert sign_in(BOB).get("/status").json()["name"] == ""


@pytest.mark.parametrize("call", ["list", "get"])
def test_access_revoked_before_the_token_expired_also_asks(db, sign_in, call):
    """Google's client then refreshes in the middle of a Gmail call, and that fails."""

    def revoked(**_):
        raise RefreshError("invalid_grant")

    assert sync(sign_in(ALICE), ALICE, gmail_with(ALICE, **{call: revoked}))["syncProblem"] == "reconnect"


def test_an_account_without_saved_access_asks_too(db, sign_in):
    browser = sign_in(ALICE)
    asyncio.run(db["gmail_accounts"].update_one({"email": ALICE}, {"$unset": {"token_json": ""}}))
    asyncio.run(main.sync_account(db, ALICE, owner_of(db, ALICE)))
    assert browser.get("/status").json()["syncProblem"] == "reconnect"


@pytest.mark.parametrize("error", [TransportError("no network"), RefreshError("try later", retryable=True)])
def test_a_temporary_google_problem_does_not(db, sign_in, error):
    status = sync(sign_in(ALICE), ALICE, gmail_with(ALICE), refresh_error=error)
    assert status["syncProblem"] == "Google could not be reached."


# ── Deleting everything ───────────────────────────────────────────────────────


@pytest.fixture
def revoked(monkeypatch):
    """Google's revoke endpoint. Collects what is sent to it."""
    calls = []

    class Google:
        def __call__(self, url, method, headers, body, timeout):
            calls.append((method, url, body))
            if "bob" in body:
                raise TransportError("no network")
            return SimpleNamespace(status=200)

    monkeypatch.setattr(main, "GoogleRequest", Google)
    return calls


def everything(db) -> str:
    async def dump():
        return {n: await db[n].find({}).to_list(length=None) for n in await db.list_collection_names()}

    return str(asyncio.run(dump()))


def test_delete_my_data_removes_every_trace_of_one_user(db, sign_in, revoked):
    laptop, phone, bob = sign_in(ALICE), sign_in(ALICE), sign_in(BOB)
    for browser, address in ((laptop, ALICE), (bob, BOB)):
        add_data(browser)
        assert sync(browser, address, gmail_with(address))["emailCount"] == 3
    laptop.post("/accounts/switch", json={"email": ALICE})
    laptop.put("/chat/daily/setting", json={"on": False, "days": "weekdays"})
    asyncio.run(db["chat_history"].insert_one({"_id": owner_of(db, ALICE), "conversations": []}))  # from before there was one chat
    asyncio.run(main._start_mail_retention(db))  # stores the link between owner and address
    alice_id, bobs = owner_of(db, ALICE), visible(bob)
    assert everything(db).count(alice_id) > 10

    assert laptop.delete("/auth/account").json() == {"ok": True}

    left = everything(db)
    assert alice_id not in left and ALICE not in left
    assert COOKIE not in laptop.cookies
    assert phone.get("/events").status_code == 401
    assert revoked == [("POST", "https://oauth2.googleapis.com/revoke", "token=alice%40example.com-token")]
    assert visible(bob) == bobs and bob.get("/status").json()["emailCount"] == 3
    assert asyncio.run(db["email_chunks"].count_documents({"ingest_key": owner_of(db, BOB)})) > 0
    # Signing in again starts from nothing.
    assert visible(sign_in(ALICE, laptop)) == ([ALICE], [], [])
    assert laptop.get("/status").json()["dailyMessage"] == {"on": True, "days": "all"}


def test_delete_my_data_works_when_google_is_unreachable(db, sign_in, revoked):
    browser = sign_in(BOB)
    add_data(browser)
    assert browser.delete("/auth/account").status_code == 200
    assert len(revoked) == 1
    assert BOB not in everything(db)


def test_a_sync_that_is_still_running_leaves_nothing_behind(db, sign_in, revoked, monkeypatch):
    browser, other_tab = sign_in(ALICE), sign_in(ALICE)
    owner, rebuild = owner_of(db, ALICE), main.rebuild_chunks_for_emails

    async def delete_during_the_sync(db_, emails):
        await asyncio.to_thread(other_tab.delete, "/auth/account")
        await main._connect_gmail_account(db_, ALICE, main.Credentials(token="x"))  # and they signed in again
        await rebuild(db_, emails)

    monkeypatch.setattr(main, "rebuild_chunks_for_emails", delete_during_the_sync)
    sync(browser, ALICE, gmail_with(ALICE))
    assert owner not in everything(db)
