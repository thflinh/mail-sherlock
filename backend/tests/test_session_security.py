"""Strangers can't touch other users' data or spend Claude quota."""

import asyncio
import json
from datetime import UTC, datetime
from unittest import mock

import agent_search
import pytest
from evals import harness
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
ALICE, CAROL = "alice@example.com", "carol@example.com"


@pytest.fixture
def db(monkeypatch):
    """Two connected users, with seeding off as it is in production."""
    db = AsyncMongoMockClient()["test"]
    accounts = [{"email": ALICE, "owner_session": "alice", "token_json": "{}"},
                {"email": CAROL, "owner_session": "carol", "token_json": "{}"}]
    asyncio.run(db["gmail_accounts"].insert_many(accounts))
    monkeypatch.setattr(main, "get_db", lambda: db)
    monkeypatch.setattr("search.ALLOW_SEED", False)
    return db


@pytest.fixture
def claude_calls(monkeypatch):
    """Record every question sent to Claude instead of sending it."""
    calls = []

    async def understand(question, history=None, today=None, **_):
        calls.append(question)
        return agent_search._fallback(question)

    async def generate(system, user, max_tokens):
        calls.append(user)
        yield "Here you go."

    monkeypatch.setattr("chat.understand_query_async", understand)
    monkeypatch.setattr("search.understand_query_async", understand)
    monkeypatch.setattr("chat.stream_call", generate)
    return calls


def connected(db) -> list[str]:
    return sorted(asyncio.run(db["gmail_accounts"].distinct("email")))


def chat(browser, question: str) -> list[dict]:
    response = browser.post("/chat", json={"messages": [{"role": "user", "content": question}]})
    return [json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if line]


def test_the_chat_knows_that_older_mail_is_still_coming(db, claude_calls, sign_in, monkeypatch):
    browser = sign_in(ALICE)
    owner = asyncio.run(db["gmail_accounts"].find_one({"email": ALICE}))["owner_session"]
    monkeypatch.setitem(main._arriving, "someone-else", main._Arriving(since=datetime.now(UTC)))
    assert "still getting" not in str(chat(browser, "Find the invoice"))
    monkeypatch.setitem(main._arriving, owner, main._Arriving(since=datetime.now(UTC)))
    assert "still getting your older mail" in str(chat(browser, "Find the invoice"))


def test_logout_without_a_session_changes_nothing(db):
    response = TestClient(main.app).post("/auth/logout")
    assert response.status_code == 200
    assert connected(db) == [ALICE, CAROL]
    # Another site's form can post here, and the browser won't send the cookie with it. Clearing
    # the cookie anyway would let that site sign the user out.
    assert "set-cookie" not in response.headers


def test_seeding_is_refused_unless_allow_seed_is_set(db):
    response = TestClient(main.app).post("/emails/seed")
    assert response.status_code == 403
    assert connected(db) == [ALICE, CAROL]
    assert asyncio.run(db["emails"].count_documents({})) == 0


def test_seeding_leaves_other_users_alone(db, monkeypatch):
    monkeypatch.setattr("search.ALLOW_SEED", True)
    asyncio.run(db["emails"].insert_one({"id": "carol-1", "owner_session": "carol"}))
    assert TestClient(main.app).post("/emails/seed").json()["inserted"] > 0
    assert connected(db) == [ALICE, CAROL]
    assert asyncio.run(db["emails"].count_documents({"owner_session": "carol"})) == 1


def test_visitor_without_gmail_never_reaches_claude(db, claude_calls):
    signed_out = TestClient(main.app)
    assert signed_out.post("/chat", json={"messages": [{"role": "user", "content": "Find it"}]}).status_code == 401
    assert signed_out.post("/ask", json={"query": "Find it"}).status_code == 401

    browser = TestClient(main.app)
    with mock.patch("search.ALLOW_SEED", True):
        browser.post("/emails/seed")  # a session without a Google account
    events = chat(browser, "Find the invoice")
    assert "Connect your Gmail" in "".join(e["text"] for e in events if e["type"] == "token")
    assert events[-1]["type"] == "done"
    assert browser.post("/ask", json={"query": "Find the invoice"}).json()["results"] == []
    assert claude_calls == []


def test_chat_works_on_seeded_mail_without_gmail(db, claude_calls, monkeypatch):
    monkeypatch.setattr("search.ALLOW_SEED", True)
    browser = TestClient(main.app)
    browser.post("/emails/seed")
    meta = next(e for e in chat(browser, "Find the lease renewal") if e["type"] == "meta")
    assert meta["results"] and claude_calls
