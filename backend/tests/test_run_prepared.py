"""The prepared questions, with a stand-in for Claude and a made-up mailbox."""

import asyncio
import json
import re
import sys
from datetime import UTC, datetime

import agent
import agent_search
import mail_agent
import pytest
from evals import harness, review, run_prepared
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient
from test_review import change, dump
from test_saved_answers import Claude

main = harness.import_main()
ME = "alex.rivera@example.com"
QUESTIONS = [q for c in run_prepared.load_questions() for q in c["questions"]]


class Owner:
    """Runs the command as the owner does, who says `answer` when it asks."""

    def __init__(self, monkeypatch, db):
        self.monkeypatch, self.db, self.claude, self.asked = monkeypatch, db, Claude(), []

    def run(self, answer: str = "yes", *options: str) -> None:
        self.monkeypatch.setattr("builtins.input", lambda question: self.asked.append(question) or answer)
        for part in (agent, agent_search, mail_agent):
            self.monkeypatch.setattr(part, "_client", self.claude)
        self.monkeypatch.setattr(sys, "argv", ["run_prepared", "--account", ME, *options])
        run_prepared.main()

    def page(self) -> TestClient:
        return TestClient(review.create_app(self.db, asyncio.run(review.find_account(self.db, ME))), base_url=review.ADDRESS)

    def replies(self) -> list[dict]:
        return self.page().get("/api/replies").json()["replies"]


def marked(own: int, prepared: int = 0) -> None:
    review.save({"account": ME, "kinds": [], "last_number": 0, "marks": {
        f"old-{n}": {"mark": "right", "marked_at": f"2026-12-01T10:00:{n:02}+00:00", "at": "2026-12-01T10:00:00+00:00", "question": f"Old {n}",
                     "reply": "Yes.", "reason": "", "kind": None, "claude": False, "question_id": None, "number": None, "prepared": n >= own}
        for n in range(own + prepared)}})


@pytest.fixture
def owner(monkeypatch, tmp_path):
    monkeypatch.setattr(review, "FOLDER", tmp_path / "review")
    db = AsyncMongoMockClient()["app"]
    monkeypatch.setattr(review, "local_database", lambda: db)
    asyncio.run(harness.ingest(main, db, harness.load_emails(), datetime.now(UTC)))
    return Owner(monkeypatch, db)


def test_the_questions_fit_any_mailbox():
    chats = run_prepared.load_questions()
    assert 35 <= len(QUESTIONS) <= 45 and len({c["id"] for c in chats}) == len(chats) and len(set(QUESTIONS)) == len(QUESTIONS)
    assert {c["kind"] for c in chats} == {"list", "count", "overview", "fact"} and any(len(c["questions"]) > 1 for c in chats)
    for q in QUESTIONS:  # a name would start with a capital letter
        assert not re.search(r"@|(?<=\S )(?!I\b)[A-Z]", q), q


def test_it_waits_for_30_marks_of_own_questions(owner):
    marked(own=29, prepared=5)
    with pytest.raises(SystemExit, match="29 replies to your own questions are marked. The prepared questions need 30"):
        owner.run()
    assert not owner.asked and not owner.claude.calls


def test_it_says_the_price_and_asks_nothing_without_a_yes(owner):
    marked(own=30)
    for answer in ("no", "", "y"):
        owner.run(answer)
    assert f"Ask {len(QUESTIONS)} questions" in owner.asked[0] and "about $0.10, and stops at $0.15" in owner.asked[0]
    assert not owner.claude.calls and len(owner.replies()) == 30


def test_the_replies_are_only_in_the_review(owner):
    marked(own=30)
    before = dump(owner.db)
    owner.run()
    assert dump(owner.db) == before
    page, new = owner.page(), [r for r in owner.replies() if r["prepared"]]
    assert [r["question"] for r in new] == QUESTIONS
    first, follow_up = (page.get(f"/api/replies/{r['id']}").json() for r in new[:2])
    assert first["reply"] and not first["before"]
    assert [b["text"] for b in follow_up["before"]] == [first["question"], first["reply"]]
    assert change(page, follow_up["id"], mark="wrong", reason="wrong email")["marked"] == 31
    with_emails = [e for r in new for e in page.get(f"/api/replies/{r['id']}").json()["emails"]]
    assert with_emails and all(e["text"] for e in with_emails)

    asked = len(owner.claude.calls)
    owner.run()  # a second time there is nothing left to ask, or to pay
    assert len(owner.asked) == 1 and len(owner.claude.calls) == asked


def test_claude_gets_only_the_mail_of_the_owners_account(owner):
    marked(own=30)
    other = next(e for e in harness.load_emails() if e["account"] != ME)
    copy = asyncio.run(run_prepared.copy_mailbox(owner.db, asyncio.run(review.find_account(owner.db, ME))))
    stored = dump(copy)
    assert "token_json" in dump(owner.db) and "token_json" not in stored
    assert f'"accountEmail": "{ME}"' in stored and f'"accountEmail": "{other["account"]}"' not in stored


def test_a_stopped_run_goes_on_where_it_was(owner):
    marked(own=30)
    with pytest.raises(SystemExit, match="Run it again to go on"):
        owner.run("yes", "--max-cost", "0.0012")
    first = json.loads((review.FOLDER / "prepared.json").read_text(encoding="utf-8"))
    done = sum(len(messages) // 2 for messages in first.values())
    assert 0 < done < len(QUESTIONS)
    owner.run()
    assert f"Ask {len(QUESTIONS) - done} questions" in owner.asked[1]
    assert [r["question"] for r in owner.replies() if r["prepared"]] == QUESTIONS  # each of them once
    both = json.loads((review.FOLDER / "prepared.json").read_text(encoding="utf-8"))
    assert all(both[chat][: len(messages)] == messages for chat, messages in first.items())


def test_a_failed_reply_is_not_saved(owner, monkeypatch):
    marked(own=30)

    async def broken(*_, **__):
        yield 'data: {"type": "error", "detail": "Sorry, something went wrong."}\n\n'

    monkeypatch.setattr("chat.chat_stream", broken)
    with pytest.raises(SystemExit, match="Sorry, something went wrong"):
        owner.run()
    assert not (review.FOLDER / "prepared.json").exists()
