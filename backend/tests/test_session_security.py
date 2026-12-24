"""Strangers can't touch other users' data or spend Gemini quota, and signing out ends the session."""

import asyncio
import json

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
    accounts = [{"email": ALICE, "session_id": "alice", "token_json": "{}"},
                {"email": CAROL, "session_id": "carol", "token_json": "{}"}]
    asyncio.run(db["settings"].insert_one({"_id": main.ACCOUNTS_DOC_ID, "accounts": accounts}))
    monkeypatch.setattr(main, "get_db", lambda: db)
    monkeypatch.setattr(main, "ALLOW_SEED", False)
    return db


@pytest.fixture
def gemini_calls(monkeypatch):
    """Record every question sent to Gemini instead of sending it."""
    calls = []

    async def understand(question, history=None, today=None):
        calls.append(question)
        return agent_search._fallback(question)

    async def generate(system, user, max_tokens):
        calls.append(user)
        yield "Here you go."

    monkeypatch.setattr(main, "understand_query_async", understand)
    monkeypatch.setattr(main, "agent_stream_call", generate)
    return calls


def connected(db) -> list[str]:
    doc = asyncio.run(db["settings"].find_one({"_id": main.ACCOUNTS_DOC_ID})) or {}
    return [a["email"] for a in doc.get("accounts", [])]


def chat(browser, question: str) -> list[dict]:
    response = browser.post("/chat", json={"messages": [{"role": "user", "content": question}]})
    return [json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if line]


def test_logout_without_a_session_changes_nothing(db):
    response = TestClient(main.app).post("/auth/logout")
    assert response.status_code == 200
    assert connected(db) == [ALICE, CAROL]
    # Another site's form can post here, and the browser won't send the cookie with it. Clearing
    # the cookie anyway would let that site sign the user out.
    assert "set-cookie" not in response.headers


def test_logout_disconnects_only_the_caller_and_ends_their_session(db):
    browser = TestClient(main.app)
    private_chat = {"messages": [{"role": "user", "content": "private question"}]}
    browser.post("/events", json={"title": "Doctor visit", "date": "2026-12-24"})
    browser.post("/chat/history", json=private_chat)
    session_id = browser.cookies[main.OWNER_SESSION_COOKIE]
    mine = {"email": "dave@example.com", "session_id": session_id, "token_json": "{}"}
    asyncio.run(db["settings"].update_one({"_id": main.ACCOUNTS_DOC_ID}, {"$push": {"accounts": mine}}))
    assert browser.get("/status").json()["accounts"] == ["dave@example.com"]

    assert browser.post("/auth/logout").status_code == 200
    # The page saves a chat when its reply ends, which can be just after signing out.
    assert browser.post("/chat/history", json=private_chat).status_code == 401

    assert connected(db) == [ALICE, CAROL]
    assert main.OWNER_SESSION_COOKIE not in browser.cookies
    assert browser.get("/events").json()["events"] == []
    assert browser.get("/chat/history").json()["conversations"] == []
    assert browser.cookies[main.OWNER_SESSION_COOKIE] != session_id


def test_seeding_is_refused_unless_allow_seed_is_set(db):
    response = TestClient(main.app).post("/emails/seed")
    assert response.status_code == 403
    assert connected(db) == [ALICE, CAROL]
    assert asyncio.run(db["emails"].count_documents({})) == 0


def test_seeding_leaves_other_users_alone(db, monkeypatch):
    monkeypatch.setattr(main, "ALLOW_SEED", True)
    asyncio.run(db["emails"].insert_one({"id": "carol-1", "owner_session": "carol"}))
    assert TestClient(main.app).post("/emails/seed").json()["inserted"] > 0
    assert connected(db) == [ALICE, CAROL]
    assert asyncio.run(db["emails"].count_documents({"owner_session": "carol"})) == 1


def test_visitor_without_gmail_never_reaches_gemini(db, gemini_calls):
    browser = TestClient(main.app)
    events = chat(browser, "Find the invoice")
    assert "Connect your Gmail" in "".join(e["text"] for e in events if e["type"] == "token")
    assert events[-1]["type"] == "done"
    assert browser.post("/ask", json={"query": "Find the invoice"}).json()["results"] == []
    assert gemini_calls == []


def test_chat_works_on_seeded_mail_without_gmail(db, gemini_calls, monkeypatch):
    monkeypatch.setattr(main, "ALLOW_SEED", True)
    browser = TestClient(main.app)
    browser.post("/emails/seed")
    meta = next(e for e in chat(browser, "Find the lease renewal") if e["type"] == "meta")
    assert meta["results"] and gemini_calls
