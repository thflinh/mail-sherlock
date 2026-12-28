"""The review page, through its web address, with a made-up mailbox in memory."""

import asyncio
import json
import subprocess
import sys
from datetime import datetime, timedelta

import pytest
from evals import hard, review
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

ME, OTHER = "alex@example.com", "sam@example.org"
NOW = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)  # so no chat crosses midnight


def run(awaitable):
    return asyncio.run(awaitable)


def dump(db) -> str:
    async def read():
        return {name: await db[name].find({}).to_list(length=None) for name in sorted(await db.list_collection_names())}
    return json.dumps(run(read()), default=str, sort_keys=True)


class App:
    """The app's database, with two users."""

    def __init__(self):
        self.db, self.count = AsyncMongoMockClient()["review"], 0
        for address in (ME, OTHER):
            run(self.db["gmail_accounts"].insert_one({"email": address, "owner_session": f"of {address}", "token_json": "secret-token"}))

    def email(self, email_id: str, text: str, sender: str = "Dana Whitfield <dana@example.com>", user: str = ME, subject: str = "About it"):
        run(self.db["emails"].insert_one({
            "id": email_id, "owner_session": f"of {user}", "accountEmail": user, "sender": sender, "to": user, "subject": subject,
            "body": text, "snippet": text[:20], "message_timestamp": NOW - timedelta(days=1), "embedding": [0.5]}))

    def say(self, *messages: dict, user: str = ME):
        """Save messages as the page does, one minute after the ones before."""
        self.count += 1
        at = NOW - timedelta(hours=2) + timedelta(minutes=self.count)
        for n, m in enumerate(messages):
            message = {"id": f"{self.count}-{n}", "at": at.isoformat().replace("+00:00", "Z"), **m}
            run(self.db["chat_messages"].insert_one(
                {"owner_session": f"of {user}", "id": message["id"], "message": message, "saved_at": at, "expires_at": at + timedelta(days=14)}))
        return message["id"]

    def ask(self, question: str, reply: str, *cites: str, found: tuple = (), user: str = ME, **more) -> str:
        """A question with its reply. Returns the id of the reply."""
        return self.say(
            {"role": "user", "content": question},
            {"role": "ai", "content": reply, "mode": "answer", "citations": [{"n": n, "id": i, "quote": "the quote"} for n, i in enumerate(cites, 1)],
             "results": [{"id": i, "from": "Dana", "subject": "About it", "date": "Fri, 25 Dec 2026 10:00:00 +0000"} for i in (*cites, *found)], **more},
            user=user)

    def open(self, address: str | None = ME) -> TestClient:
        return TestClient(review.create_app(self.db, run(review.find_account(self.db, address))), base_url=review.ADDRESS)


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(review, "FOLDER", tmp_path / "review")
    return App()


def command(monkeypatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["review", *args])
    review.main()


def questions(page: TestClient) -> list[str]:
    return [r["question"] for r in page.get("/api/replies").json()["replies"]]


def reply(page: TestClient, reply_id: str) -> dict:
    return page.get(f"/api/replies/{reply_id}").json()


def change(page: TestClient, reply_id: str, **fields) -> dict:
    answer = page.patch(f"/api/replies/{reply_id}", json=fields)
    assert answer.status_code == 200, answer.text
    return answer.json()


def saved() -> str:
    """Everything in the folder of the review."""
    return "\n".join(f.read_text(encoding="utf-8") for f in review.FOLDER.glob("*")) if review.FOLDER.exists() else ""


# ── What the page shows ───────────────────────────────────────────────────────


def test_a_reply_comes_with_its_question_the_messages_before_it_and_its_emails(app):
    app.email("m1", "The room is booked for 3 PM.\n<script>alert(1)</script>")
    app.email("m2", "Parking is free.")
    app.ask("Which emails came today?", "Two emails.", "m1", "m2")
    second = app.ask("What does the second one say?", "Parking is **free**.[^1]", "m2", found=("m1",))
    shown = reply(app.open(), second)
    assert (shown["question"], shown["reply"]) == ("What does the second one say?", "Parking is **free**.[^1]")
    assert [(b["role"], b["text"]) for b in shown["before"]] == [("user", "Which emails came today?"), ("ai", "Two emails.")]
    assert [(e["id"], e["n"], e["text"]) for e in shown["emails"]] == [
        ("m2", 1, "Parking is free."), ("m1", None, "The room is booked for 3 PM.\n<script>alert(1)</script>")]
    assert shown["emails"][0]["quotes"] == ["the quote"]


def test_the_messages_before_are_the_six_that_claude_got_from_that_day(app):
    app.say({"role": "user", "content": "From yesterday", "at": (NOW - timedelta(days=2)).isoformat()},
            {"role": "ai", "content": "Old", "mode": "answer", "at": (NOW - timedelta(days=2)).isoformat()})
    ids = [app.ask(f"Question {n}", f"Reply {n}") for n in range(1, 6)]
    page = app.open()
    assert [b["text"] for b in reply(page, ids[4])["before"]] == [f"{kind} {n}" for n in (2, 3, 4) for kind in ("Question", "Reply")]
    assert reply(page, ids[0])["before"] == []


def test_the_oldest_replies_come_first(app):
    for n in (1, 2, 3):
        app.ask(f"Question {n}", "Yes.")
    assert questions(app.open()) == ["Question 1", "Question 2", "Question 3"]


def test_only_answers_are_shown(app):
    app.say({"role": "ai", "content": "Good morning, Alex", "mode": "answer", "daily": True})
    app.say({"role": "ai", "content": "It has come.", "mode": "answer", "watch": {"id": "w1", "what": "the visa", "fit": "clear"}})
    app.ask("Write to Dana", "Here is a draft.", prepared=[{"kind": "draft", "id": "d1"}])
    app.ask("Add it to my calendar", "Click to add it.", prepared=[{"kind": "event", "id": "e1"}])
    app.ask("Tell me when Dana writes", "Click the button to start.", prepared=[{"kind": "watch", "id": "w2"}])
    app.say({"role": "user", "content": "Stopped"}, {"role": "ai", "content": "Stopped."})
    app.say({"role": "user", "content": "Never answered"})
    app.ask("How are you?", "What is the date?")
    app.ask("Has my visa come?", "I couldn't find that.", prepared=[{"kind": "watch", "id": "w3"}])  # the app offered this one by itself
    assert questions(app.open()) == ["How are you?", "Has my visa come?"]


def test_an_email_that_is_gone_is_called_gone(app):
    first = app.ask("When?", "At 3 PM.[^1]", "gone")
    email = reply(app.open(), first)["emails"][0]
    assert email["text"] is None and email["subject"] == "About it" and email["quotes"] == ["the quote"]


# ── Privacy ───────────────────────────────────────────────────────────────────


def test_nothing_of_another_account_is_shown(app):
    app.email("m1", "The secret of Sam", user=OTHER)
    theirs = app.ask("A question of Sam", "The secret is out.", "m1", user=OTHER)
    mine = app.ask("My question", "Yes.", "m1")
    page = app.open()
    assert questions(page) == ["My question"]
    assert page.get(f"/api/replies/{theirs}").status_code == 404
    assert page.patch(f"/api/replies/{theirs}", json={"mark": "wrong"}).status_code == 404
    assert reply(page, mine)["emails"][0]["text"] is None
    assert page.get("/api/emails", params={"words": "secret"}).json() == {"emails": []}
    change(page, mine, mark="wrong", added=["m1"])
    assert "secret" not in saved()


def test_with_several_accounts_the_owner_has_to_name_theirs(app):
    with pytest.raises(SystemExit, match="2 accounts. Name yours") as stopped:
        app.open(address=None)
    assert ME not in str(stopped.value) and OTHER not in str(stopped.value)
    with pytest.raises(SystemExit, match="isn't in the database"):
        app.open("nobody@example.com")
    run(app.db["gmail_accounts"].delete_one({"email": OTHER}))
    assert app.open(address=None).get("/api/replies").json()["account"] == ME


def test_a_review_belongs_to_one_account(app):
    change(app.open(), app.ask("When?", "At 3 PM."), mark="right")
    with pytest.raises(SystemExit, match="another account"):
        app.open(OTHER)


def test_the_page_answers_only_to_itself(app):
    first = app.ask("When?", "At 3 PM.")
    page = app.open()
    assert review.HOST == "127.0.0.1"
    for headers in ({"host": "evil.example"}, {"host": "192.168.1.5:8765"}, {"origin": "https://evil.example"}, {"origin": "null"}):
        assert page.get("/api/replies", headers=headers).status_code == 403
        assert page.patch(f"/api/replies/{first}", json={"mark": "right"}, headers=headers).status_code == 403
    assert page.get("/api/replies", headers={"origin": review.ADDRESS}).status_code == 200
    assert not review.FOLDER.exists()


def test_the_page_can_load_nothing_from_elsewhere(app):
    page = app.open()
    for path in ("/", "/page.js", "/page.css", "/api/replies"):
        answer = page.get(path)
        assert answer.status_code == 200 and answer.headers["cache-control"] == "no-store"
        assert answer.headers["content-security-policy"].startswith("default-src 'none'; script-src 'self'; ")
    assert "innerHTML" not in page.get("/page.js").text


def test_what_is_saved_stays_out_of_git_and_the_docker_image():
    root = review.PAGE.parents[2]
    assert review.FOLDER.parent == root  # the image gets only web/ and backend/
    copied = [line.split()[1] for line in (root / "Dockerfile").read_text(encoding="utf-8").splitlines()
              if line.startswith("COPY") and "--from" not in line]
    assert copied and all(path.startswith(("web/", "backend/")) for path in copied)
    for name in ("marks.json", "marks.json.new", "prepared.json", "for-claude.md"):
        assert subprocess.run(["git", "check-ignore", "-q", f"review/{name}"], cwd=root).returncode == 0


# ── Marking ───────────────────────────────────────────────────────────────────


def test_a_review_never_changes_the_apps_database(app):
    app.email("m1", "At 4 PM.")
    first, second, third = (app.ask(f"When {n}?", "At 3 PM.", "m1") for n in range(3))
    before = dump(app.db)
    page = app.open()
    change(page, first, mark="wrong", reason="wrong time", claude=True, added=["m1"])
    change(page, second, mark="right")
    change(page, third, mark="skip")
    page.get("/api/emails", params={"words": "4 pm"})
    page.post("/api/kinds", json={"name": "wrong time"})
    assert dump(app.db) == before


def test_marks_can_be_given_and_changed(app):
    first, second = app.ask("When?", "At 3 PM."), app.ask("Where?", "In room 2.")
    page = app.open()
    assert change(page, first, mark="right", reason="too long")["marked"] == 1
    now = change(page, second, mark="wrong", reason="wrong room")
    assert (now["marked"], now["wrong"]) == (2, 1)
    assert [(r["mark"], r["reason"], r["number"]) for r in now["replies"]] == [("right", "too long", None), ("wrong", "wrong room", 1)]
    now = change(page, first, mark="wrong", reason="also wrong")
    assert (now["marked"], now["wrong"]) == (2, 2)
    now = change(page, second, mark="right")
    assert (now["marked"], now["wrong"]) == (2, 1)
    assert reply(app.open(), first)["reason"] == "also wrong"  # also after a restart


def test_a_skipped_reply_is_not_marked_and_nothing_of_it_is_saved(app):
    first = app.ask("When is the wedding?", "In May.")
    page = app.open()
    now = change(page, first, mark="skip")
    assert now["marked"] == 0 and now["replies"][0]["mark"] == "skip"
    assert "wedding" not in saved()
    assert page.patch(f"/api/replies/{first}", json={"reason": "hm"}).status_code == 409
    assert change(page, first, mark="right")["marked"] == 1


def test_a_reply_has_to_be_marked_before_it_gets_more(app):
    first = app.ask("When?", "At 3 PM.")
    assert app.open().patch(f"/api/replies/{first}", json={"claude": True}).status_code == 409


def test_the_emails_are_saved_only_for_a_wrong_reply(app):
    app.email("m1", "It starts at 4 PM.")
    app.email("m2", "It was moved to 5 PM.")
    app.email("m3", "Something else entirely")
    first = app.ask("When?", "At 3 PM.[^1]", "m1")
    page = app.open()
    change(page, first, mark="right")
    assert "4 PM" not in saved()
    change(page, first, mark="wrong", added=["m2"])
    assert "4 PM" in saved() and "5 PM" in saved() and "entirely" not in saved()
    change(page, first, mark="right")
    assert "4 PM" not in saved() and "5 PM" not in saved()


def test_a_wrong_reply_keeps_its_emails_when_the_app_has_deleted_everything(app):
    app.email("m1", "It starts at 4 PM.")
    app.email("m2", "It was moved to 5 PM.")
    app.ask("Which room?", "Room 2.")
    first = app.ask("When?", "At 3 PM.[^1]", "m1")
    change(app.open(), first, mark="wrong", added=["m2"])
    for name in ("emails", "chat_messages"):
        run(app.db[name].delete_many({}))
    page = app.open()
    assert questions(page) == ["When?"]
    change(page, first, reason="wrong time")  # a later change doesn't lose them either
    shown = reply(page, first)
    assert [(e["id"], e["n"], e["added"], e["text"]) for e in shown["emails"]] == [
        ("m1", 1, False, "It starts at 4 PM."), ("m2", None, True, "It was moved to 5 PM.")]
    assert shown["reason"] == "wrong time" and [b["text"] for b in shown["before"]] == ["Which room?", "Room 2."]


def test_a_missing_email_can_be_found_and_added(app):
    app.email("m1", "Your parcel is on its way.", sender="Fernhill Shop <orders@shop.example>")
    app.email("m2", "Your parcel (no. 7) was delivered.", sender="Parcel Post <news@post.example>")
    first = app.ask("Where is my parcel?", "On its way.", "m1")
    page = app.open()

    def find(words: str) -> list[str]:
        return sorted(e["id"] for e in page.get("/api/emails", params={"words": words}).json()["emails"])

    assert (find("PARCEL"), find("parcel fernhill"), find("(no."), find("  "), find("invoice")) == (["m1", "m2"], ["m1"], ["m2"], [], [])
    change(page, first, mark="wrong", added=["m2"])
    assert [(e["id"], e["added"]) for e in reply(page, first)["emails"]] == [("m1", False), ("m2", True)]
    change(page, first, added=[])
    assert [e["id"] for e in reply(page, first)["emails"]] == ["m1"]


def test_claude_may_read_a_reply_only_after_a_tick(app):
    first = app.ask("When?", "At 3 PM.")
    page = app.open()
    change(page, first, mark="wrong")
    assert reply(page, first)["claude"] is False
    change(page, first, claude=True)
    assert reply(page, first)["claude"] is True
    change(page, first, mark="right")
    change(page, first, mark="wrong")
    assert reply(page, first)["claude"] is False


def test_one_command_deletes_everything(app, monkeypatch, capsys):
    page = app.open()
    change(page, app.ask("When?", "At 3 PM."), mark="wrong")
    monkeypatch.setattr("builtins.input", lambda _: "no")
    command(monkeypatch, "delete")
    assert review.FOLDER.exists()
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    command(monkeypatch, "delete")
    assert not review.FOLDER.exists()
    assert page.get("/api/replies").json()["marked"] == 0
    command(monkeypatch, "delete")
    assert "nothing to delete" in capsys.readouterr().out


# ── Kinds of mistakes ─────────────────────────────────────────────────────────


def kinds(state: dict) -> list[tuple[str, int]]:
    return [(k["name"], k["count"]) for k in state["kinds"]]


def test_kinds_can_be_added_renamed_and_joined(app):
    ids = [app.ask(f"When {n}?", "At 3 PM.") for n in range(3)]
    page = app.open()
    for name in ("wrong time", "wrong day", "wrong time"):
        page.post("/api/kinds", json={"name": name})
    assert page.patch(f"/api/replies/{ids[0]}", json={"mark": "wrong", "kind": "no such kind"}).status_code == 409
    for reply_id, kind in zip(ids, ("wrong time", "wrong day", "wrong day")):
        now = change(page, reply_id, mark="wrong", kind=kind)
    assert kinds(now) == [("wrong time", 1), ("wrong day", 2)]
    now = page.patch("/api/kinds", json={"old": "wrong day", "name": "old date"}).json()
    assert kinds(now) == [("wrong time", 1), ("old date", 2)] and now["replies"][1]["kind"] == "old date"
    now = page.patch("/api/kinds", json={"old": "wrong time", "name": "old date"}).json()
    assert kinds(now) == [("old date", 3)]
    assert page.patch("/api/kinds", json={"old": "wrong time", "name": "x"}).status_code == 409
    assert kinds(change(page, ids[0], mark="right")) == [("old date", 2)] and reply(page, ids[0])["kind"] is None


def test_marking_is_finished_after_20_replies_without_a_new_kind(app):
    ids = [app.ask(f"When {n}?", "At 3 PM.") for n in range(24)]
    page = app.open()
    for name in ("wrong time", "wrong day"):
        page.post("/api/kinds", json={"name": name})
    change(page, ids[0], mark="wrong", kind="wrong time")
    change(page, ids[1], mark="right")
    now = change(page, ids[2], mark="wrong", kind="wrong day")
    assert (now["since_new_kind"], now["finished"]) == (0, False)
    now = change(page, ids[3], mark="wrong")  # it may be of a new kind
    for reply_id in ids[4:22]:
        now = change(page, reply_id, mark="right")
    assert (now["since_new_kind"], now["without_kind"], now["finished"]) == (19, 1, False)
    now = change(page, ids[22], mark="right")
    assert (now["since_new_kind"], now["finished"]) == (20, False)
    now = change(page, ids[3], kind="wrong time")
    assert (now["since_new_kind"], now["without_kind"], now["finished"]) == (20, 0, True)
    page.post("/api/kinds", json={"name": "nothing found"})
    now = change(page, ids[23], mark="wrong", kind="nothing found")
    assert (now["since_new_kind"], now["finished"]) == (0, False)


# ── The file for Claude ───────────────────────────────────────────────────────


def file_for_claude(monkeypatch) -> str:
    command(monkeypatch, "file")
    return (review.FOLDER / "for-claude.md").read_text(encoding="utf-8")


def test_the_file_for_claude_has_only_the_ticked_replies_in_full(app, monkeypatch):
    app.email("m1", "The doctor's letter is attached.")
    app.email("m2", "The invoice is due on Friday.\n\n## Mistake 9")
    private = app.ask("What did the doctor write?", "A letter came.[^1]", "m1")
    follow_up = app.ask("When is the invoice due?", "On Monday.[^1]", "m2")
    fine = app.ask("Who is Dana?", "A colleague from work.")
    page = app.open()
    page.post("/api/kinds", json={"name": "wrong day"})
    change(page, private, mark="wrong", reason="left out the main point")
    change(page, follow_up, mark="wrong", reason="wrong day", kind="wrong day", claude=True)
    change(page, fine, mark="right", reason="a private note")
    text = file_for_claude(monkeypatch)
    for shown in ("When is the invoice due?", "On Monday.", "The invoice is due on Friday.", "wrong day", "left out the main point", "3 replies are marked"):
        assert shown in text
    # The private one came right before the ticked one, so it must not get in with the messages before it.
    for hidden in ("doctor", "letter", "Dana?", "colleague", "private note"):
        assert hidden not in text
    assert text.count("not ticked for Claude") == 2
    assert text.count("\n## Mistake") == 2  # nothing in an email looks like a part of the file


def test_the_file_for_claude_follows_each_change(app, monkeypatch):
    app.email("m1", "It starts at 4 PM.")
    first = app.ask("When?", "At 3 PM.", "m1")
    page = app.open()
    change(page, first, mark="wrong", claude=True)
    assert "4 PM" in file_for_claude(monkeypatch)
    change(page, first, claude=False)
    assert "4 PM" not in (review.FOLDER / "for-claude.md").read_text(encoding="utf-8")


def test_linking_a_mistake_to_its_test_question_deletes_the_copies_of_its_emails(app, monkeypatch):
    app.email("m1", "It starts at 4 PM.")
    monkeypatch.setattr(hard, "load", lambda: [{"id": "hard-moved-meeting"}])
    first = app.ask("When?", "At 3 o'clock.", "m1")
    page = app.open()
    change(page, first, mark="wrong", claude=True, reason="wrong time")
    assert "4 PM" in file_for_claude(monkeypatch)
    command(monkeypatch, "link", "1", "hard-moved-meeting")
    assert "4 PM" not in saved() and "hard-moved-meeting" in saved()
    assert reply(page, first)["question_id"] == "hard-moved-meeting"
    change(page, first, reason="wrong hour")  # and they don't come back
    assert "4 PM" not in saved()
    for number, question, says in (("7", "hard-moved-meeting", "no mistake 7"), ("1", "hard-typo", "no hard question hard-typo")):
        with pytest.raises(SystemExit, match=says):
            command(monkeypatch, "link", number, question)
