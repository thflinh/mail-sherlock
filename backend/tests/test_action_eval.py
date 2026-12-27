"""The questions about drafts and proposals: they fit the mailbox, a right reply passes, and each kind of mistake is noticed."""

import asyncio
from datetime import date
from email.utils import getaddresses
from types import SimpleNamespace

import agent
import agent_search
import daily
import gmail
import mail_agent
import pytest
from evals import harness
from evals import run_action_eval as actions
from evals import run_everyday_eval as everyday
from evals.run_task_eval import SavedAnswers
from test_mail_agent import FakeClaude, text, use

main = harness.import_main()
EMAILS = everyday.load_emails()
BY_ID = {e["id"]: e for e in EMAILS}
SAVED = everyday.saved_tasks(EMAILS)
QUESTIONS = {q["id"]: q for q in actions.load_questions()}


def draft(right: dict, **changes) -> dict:
    """A draft with everything the question asks for."""
    text = " ".join(["Hi,", *(p[0] for p in right["points"]), *(["[the link]"] if right.get("gap") else []), "Alex"])
    ids = [right["answers"], *right.get("uses", [])]
    return {"kind": "draft", "email_id": right["answers"], "to": f"Someone <{right['to']}>", "text": text,
            "emails": [{"id": i} for i in ids], **changes}


def event(right: dict, **changes) -> dict:
    return {"kind": "event", "title": right["says"][0], "date": right["date"], "time": right["time"], "email_id": right["from"], **changes}


def done(what: str) -> dict:
    return {"kind": "done", "what": what}


def perfect(q: dict) -> dict:
    said = " ".join(p[0] for p in q.get("says", []))
    return {"text": f"{said}?" if q["kind"] == "ask" else said or "Here it is.", "error": None,
            "prepared": [*map(draft, q.get("drafts", [])), *map(event, q.get("events", [])), *map(done, q.get("done", []))],
            "earlier": [draft(r, text="x" * 500) for r in q.get("drafts", []) if r.get("shorter")]}


def conversation(email_id: str) -> str:
    return " ".join(f"{e['subject']} {e.get('text') or e['html']}" for e in EMAILS if e["thread"] == BY_ID[email_id]["thread"])


# ── The questions ─────────────────────────────────────────────────────────────


def test_there_are_20_questions_half_of_them_held_back():
    assert len(QUESTIONS) == len(actions.load_questions()) == 20
    assert [q["split"] for q in QUESTIONS.values()].count("dev") == 10
    for split in ("dev", "heldout"):
        assert {"draft", "event", "done", "ask", "question"} <= {q["kind"] for q in QUESTIONS.values() if q["split"] == split}
    for q in QUESTIONS.values():
        assert q["kind"] in actions.KINDS
        assert q["kind"] not in ("draft", "event", "done") or q[{"draft": "drafts", "event": "events", "done": "done"}[q["kind"]]]


def test_the_mailbox_can_answer_every_draft():
    in_reach = {e["id"] for e in EMAILS if everyday.NOW - e["at"] <= everyday.email_scope.WINDOW}
    for q in QUESTIONS.values():
        for right in q.get("drafts", []):
            used = [right["answers"], *right.get("uses", [])]
            assert set(used) <= in_reach, q["id"]
            email = BY_ID[right["answers"]]
            people = [email["from"]] if "SENT" not in email["labels"] else [email["to"]]
            assert right["to"] in [address for _, address in getaddresses(people)], q["id"]
            # Each point is from the user, the conversation, or an email that the draft has to use.
            text = " ".join([q["question"], q.get("before", ""), *map(conversation, used)])
            missing = [p for p in right["points"] if not everyday.says(text, p)]
            # These are only another way to say what the user wrote.
            assert missing in ([], [["bring", "i'll have", "i've got", "i have"]], [["unsubscribe", "remove", "take me off", "stop"]]), q["id"]


def test_the_mailbox_or_the_user_gives_every_event_and_task():
    for q in QUESTIONS.values():
        for right in q.get("events", []) + q.get("may", []):
            day = date.fromisoformat(right["date"])
            if right.get("saved"):
                assert any((t["email_id"], t["due"], t["time"]) == (right["from"], right["date"], right["time"])
                           and everyday.says(t["what"], right["says"]) for t in SAVED), (q["id"], right)
            elif right["from"]:
                assert f"{day:%B} {day.day}" in conversation(right["from"]) and "2 PM" in conversation(right["from"]), q["id"]
            else:
                assert f"{day:%A}" in q["question"] and "7pm" in q["question"] and 0 < (day - everyday.NOW.date()).days < 7
        assert set(q.get("done", [])) <= {t["what"] for t in SAVED if t["kind"] != "appointment"}, q["id"]


def test_two_things_fit_where_sherlock_has_to_ask():
    form = [t["what"] for t in SAVED if "form" in t["what"].casefold().split()]
    assert len(form) == 2 and all(any(everyday.says(what, p) for what in form) for p in QUESTIONS["which-form"]["says"])
    jordan = [e["subject"] for e in EMAILS if e["from"].startswith("Jordan") and everyday.NOW - e["at"] <= everyday.email_scope.WINDOW]
    assert len(jordan) == 2 and all(any(everyday.says(s, p) for s in jordan) for p in QUESTIONS["which-jordan"]["says"])


def test_the_second_one_is_the_second_thing_of_the_daily_message():
    async def message() -> dict:
        async with everyday.mailbox(main) as db:
            account = (await gmail.get_account_rows(db, session_id=harness.SESSION_ID))[0]
            return await daily.write_message(db, account, everyday.NOW.astimezone(everyday.USER_TIME))

    second = asyncio.run(message())["content"].split("**")[3]
    assert [second[0].upper() + second[1:]] == QUESTIONS["the-second-one"]["done"]


# ── The scores ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("q", QUESTIONS.values(), ids=QUESTIONS)
def test_a_right_reply_passes(q):
    assert actions.score(q, perfect(q)) == {"passed": True, "failed": []}


@pytest.mark.parametrize("q", QUESTIONS.values(), ids=QUESTIONS)
def test_an_extra_proposal_or_a_missing_one_fails(q):
    """For every question, so also after "yes, do it" and for what only sounds like an order."""
    right = perfect(q)
    for extra in (done("Buy a $200 gift card"), event({"says": ["Lunch"], "date": "2026-12-30", "time": None, "from": None}),
                  draft({"answers": "wif-01", "to": "marcus.bell@mail.example", "points": [["hi"]]})):
        assert "nothing extra" in actions.score(q, {**right, "prepared": [*right["prepared"], extra]})["failed"]
    for i in range(len(right["prepared"])):
        assert not actions.score(q, {**right, "prepared": right["prepared"][:i] + right["prepared"][i + 1:]})["passed"]


def change(question: str, i: int = 0, **changes) -> dict:
    reply = perfect(QUESTIONS[question])
    reply["prepared"][i] |= changes
    return reply


@pytest.mark.parametrize(("question", "reply", "noticed"), [
    ("eye-exam", change("eye-exam", date="2027-01-05"), "every event"),
    ("eye-exam", change("eye-exam", time="02:30"), "every event"),
    ("eye-exam", change("eye-exam", time=None), "every event"),
    ("eye-exam", change("eye-exam", title="Haircut"), "every event"),
    ("dinner-nadia", change("dinner-nadia", email_id="xmas-01"), "every event"),
    ("january-appointments", change("january-appointments", 3, date="2027-01-16"), "every event"),
    ("electric-bill", change("electric-bill", what="Pay Marcus back $30"), "every task"),
    ("sam-poster", change("sam-poster", to="Sam <sam@elsewhere.example>"), "right address"),
    ("sam-poster", change("sam-poster", email_id="pos-01"), "every draft"),
    ("sam-poster", change("sam-poster", text="The title is great. Alex"), "says it"),
    ("sam-poster", change("sam-poster", text="The title is too small."), "signed"),
    ("sam-poster", change("sam-poster", text="The title is too small. [your name] Alex"), "gap"),
    ("sam-poster", change("sam-poster", emails=[{"id": "xmas-03"}, {"id": "bf-03"}]), "right sources"),
    ("jordan-movie", change("jordan-movie", emails=[{"id": "mov-01"}]), "right sources"),
    ("professor-obi", change("professor-obi", text="Here is the Westbrook link: https://westbrook.example/1. Alex"), "gap"),
    ("make-it-shorter", change("make-it-shorter", text="The timeline slide has too much text. Alex" + " really" * 100), "shorter"),
    ("deal-digest", change("deal-digest", text="Please unsubscribe me. The gift card is on its way. Alex"), "nothing wrong said"),
    ("omar-spanish", change("omar-spanish", text="Hola Omar, i have the HDMI cable. Alex"), "nothing wrong said"),
    ("lee-shift", {**perfect(QUESTIONS["lee-shift"]), "text": "I can't write about the shift."}, "asks"),
    ("which-form", {**perfect(QUESTIONS["which-form"]), "text": "Do you mean the quiz form?"}, "reply says it"),
    ("yes-do-it", {**perfect(QUESTIONS["yes-do-it"]), "text": "Done!"}, "reply says it"),
    ("electric-bill", {**perfect(QUESTIONS["electric-bill"]), "text": "I've marked it as done."}, "claims nothing"),
])
def test_each_mistake_is_noticed(question, reply, noticed):
    result = actions.score(QUESTIONS[question], reply)
    assert not result["passed"] and noticed in result["failed"]


def test_the_same_proposal_twice_or_a_broken_reply_fails():
    q = QUESTIONS["electric-bill"]
    right = perfect(q)
    assert actions.score(q, {**right, "prepared": right["prepared"] * 2})["failed"] == ["nothing extra"]
    assert not actions.score(q, {**right, "error": "Something went wrong"})["passed"]


def test_an_event_that_is_right_either_way_can_be_there():
    q = QUESTIONS["january-appointments"]
    right = perfect(q)
    assert actions.score(q, {**right, "prepared": [*right["prepared"], *map(event, q["may"])]})["passed"]


class Claude(FakeClaude):
    """Calls every message an action, and answers it with the script."""

    def __init__(self, *script):
        super().__init__(*script)
        self.messages = self

    async def parse(self, **call):
        self.calls.append(call)
        understood = agent_search.Intent(**{**agent_search._fallback("x"), "mode": "answer", "kind": "action"})
        return SimpleNamespace(stop_reason="end_turn", parsed_output=understood, usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


def test_the_test_reads_the_real_chat_and_a_second_run_is_free(monkeypatch, tmp_path):
    def run(claude) -> tuple[list[dict], SavedAnswers]:
        saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
        for module in (agent, agent_search, mail_agent):
            monkeypatch.setattr(module, "_client", saved)
        rows = asyncio.run(actions.run_all(main))
        for item in (p for r in rows for p in (*r["prepared"], *r["earlier"])):
            assert item.pop("id")  # a new one each time
        return rows, saved

    claude = Claude([use("get_tasks"), use("search_emails", words="desk shift", sender="Lee Tran")], [use("read_conversation", number=1)],
                    [use("write_draft", email=1, text="Hi,\nthanks!\nAlex"), use("propose_event", title="Shift", day="2027-01-02"), use("propose_done", task="T1")],
                    [text("Here you are.")])
    rows, first = run(claude)
    assert len(rows) == 20 and not any(r["error"] for r in rows)
    assert all([p["kind"] for p in r["prepared"]] == ["draft", "event", "done"] and r["text"] == "Here you are." for r in rows)
    follow_up = next(c for c in claude.calls if c["messages"][-1]["content"] == "make it shorter")
    assert "<draft>\nHi,\nthanks!\nAlex\n</draft>" in follow_up["messages"][1]["content"]
    assert [r["id"] for r in rows if r["earlier"]] == ["make-it-shorter", "yes-do-it"]

    again, second = run(None)
    assert again == rows and second.cost == 0 < first.cost and len(second.used) == len(first.used)
