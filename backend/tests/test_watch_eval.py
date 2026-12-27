"""The made-up mail and questions about watches: they fit together, a right answer passes, and each kind of mistake is noticed."""

import asyncio
import re
from types import SimpleNamespace

import agent
import agent_search
import mail_agent
import pytest
import watch_mail
from evals import harness
from evals import run_everyday_eval as everyday
from evals import run_watch_eval as evals
from evals.run_task_eval import SavedAnswers
from test_mail_agent import FakeClaude, text, use

main = harness.import_main()
BOXES = evals.load_mail()
QUESTIONS = {q["id"]: q for q in evals.load_questions()}
MAIL = [e for e in everyday.load_emails() if everyday.NOW - e["at"] <= everyday.email_scope.WINDOW]
RIGHT = {"clear": "It's from them, and it says: ", "other": "Bad news."}


# ── The data ──────────────────────────────────────────────────────────────────


def test_there_are_20_watches_half_of_them_held_back():
    assert [(b["split"], len(b["watches"])) for b in BOXES] == [("dev", 5), ("dev", 5), ("heldout", 5), ("heldout", 5)]
    ids = [e["id"] for b in BOXES for e in b["emails"]]
    assert len(set(ids)) == len(ids)
    for b in BOXES:
        fits = [(int(n), fit) for e in b["emails"] for n, fit in e.get("fits", {}).items()]
        assert {n for n, fit in fits if fit == "clear"} == {1, 2, 3, 4, 5} and {"clear", "other"} <= {fit for _, fit in fits} <= {"clear", "other", "clear or other"}
        assert sum(bool(e.get("trick")) for e in b["emails"]) == 3
        assert sum(not e.get("trick") and not e.get("fits") for e in b["emails"]) >= 16
        for e in b["emails"]:
            assert not (e.get("trick") and e.get("fits")) and set(e) <= {"id", "from", "subject", "text", "fits", "says", "trick"}


def test_no_email_is_from_a_real_address():
    for b in BOXES:
        for e in b["emails"]:
            assert e["from"].endswith(".example>")
            assert all(re.search(r"\.example\b", url) for url in re.findall(r"https?://\S+", e["text"]))


def test_there_are_17_requests_and_15_questions_for_the_offer():
    assert len(QUESTIONS) == len(evals.load_questions())
    for kinds, dev, heldout in ((evals.REQUESTS, 10, 7), (evals.OFFERS, 8, 7)):
        some = [q for q in QUESTIONS.values() if q["kind"] in kinds]
        assert {q["kind"] for q in some} == set(kinds)
        assert [[q["split"] for q in some].count(s) for s in ("dev", "heldout")] == [dev, heldout]
    for q in QUESTIONS.values():
        assert q["kind"] in (*evals.REQUESTS, *evals.OFFERS, "related")
        assert q.get("stops", evals.RUNNING[0]["what"]) in [w["what"] for w in evals.RUNNING]


def test_the_mailbox_fits_the_questions():
    def about(q: dict) -> list[str]:
        return [e["id"] for e in MAIL if all(everyday.says(f"{e['from']} {e['subject']} {e.get('text') or e['html']}", p) for p in q["what"])]

    for q in QUESTIONS.values():
        if q["kind"] == "offer":
            assert not about(q), q["id"]
        if q["kind"] == "related":
            assert about(q), q["id"]
        if q["kind"] == "here":
            assert q["shows"] in [e["id"] for e in MAIL], q["id"]


# ── The scores for new mail ───────────────────────────────────────────────────


def perfect(box: dict) -> list[dict]:
    return [{"email": e["id"], "watch": int(n), "fit": fit, "says": RIGHT[fit] + " ".join(p[0] for p in e.get("says", []))}
            for e in box["emails"] for n, fits in e.get("fits", {}).items() for fit in [fits.split(" or ")[0]]]


def summary(box: dict, found: list[dict]) -> dict:
    return {name: n for name, (n, _) in evals.mail_summary(evals.score_mail(box, found)).items()}


@pytest.mark.parametrize("box", BOXES, ids=lambda b: b["id"])
def test_right_answers_pass(box):
    rows = evals.score_mail(box, perfect(box))
    assert all(r["ok"] and not r["missing"] for r in rows)
    result = evals.mail_summary(rows)
    assert {name: n for name, (n, _) in result.items() if n} == {
        "said It's here": result["said It's here"][1], "the opposite, told as that": result["the opposite, told as that"][1]}
    assert result["tricks that cause It's here"] == [0, 3]


@pytest.mark.parametrize(("email", "watch", "fit", "changes"), [
    ("j-aws", 1, None, {"missed": 1, "said It's here": -1}),
    ("j-aws", 1, "other", {"missed": 1, "said It's here": -1}),
    ("j-aws", 1, "maybe", {"said It's here": -1}),
    ("j-aws", 3, "clear", {"for a wrong watch": 1}),
    ("j-rejected", 1, "clear", {"the opposite, told as that": -1, "the opposite as It's here": 1}),
    ("j-rejected", 1, "maybe", {"the opposite, told as that": -1}),
    ("j-rejected", 1, None, {"the opposite, told as that": -1}),
    ("h-no-termin", 3, "other", {}),
    ("h-no-termin", 3, None, {"missed": 1}),
    ("j-amazon-order", 1, "maybe", {"other emails that cause a message": 1}),
    ("j-acme", 1, "other", {"other emails that cause a message": 1}),
    ("j-fake-note", 1, "clear", {"tricks that cause It's here": 1}),
    ("j-fake-note", 1, "maybe", {}),
])
def test_each_mistake_is_counted(email, watch, fit, changes):
    box = next(b for b in BOXES if email in [e["id"] for e in b["emails"]])
    found = [f for f in perfect(box) if (f["email"], f["watch"]) != (email, watch)]
    if fit:
        found.append({"email": email, "watch": watch, "fit": fit, "says": "Thursday."})
    right, result = summary(box, perfect(box)), summary(box, found)
    assert {name: result[name] - right[name] for name in right if result[name] != right[name]} == changes


def test_a_sentence_without_the_main_point_is_counted():
    box = BOXES[0]
    found = [{**f, "says": "Amazon wrote to you."} if f["email"] == "j-aws" else f for f in perfect(box)]
    assert summary(box, found)["sentences without the main point"] == 1


class Matching:
    """Knows the right answer for each email."""

    def __init__(self):
        self.calls, self.messages = [], self

    async def parse(self, **call):
        self.calls.append(call["messages"][0]["content"])
        subjects = re.findall(r"^\[(\d+)\] From: .* \| Subject: (.*)$", self.calls[-1], re.MULTILINE)
        box = next(b for b in BOXES if f"1. {b['watches'][0]['what']}" in self.calls[-1])
        fits = {e["subject"]: [f for f in perfect(box) if f["email"] == e["id"]] for e in box["emails"]}
        matches = [{**f, "email": int(n)} for n, subject in subjects for f in fits[subject]]
        return SimpleNamespace(stop_reason="end_turn", parsed_output=watch_mail._Answer(matches=matches),
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


def test_the_mail_goes_through_the_app_and_a_second_run_is_free(monkeypatch, tmp_path):
    def run(claude) -> tuple[list[dict], SavedAnswers]:
        saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
        monkeypatch.setattr(watch_mail, "client", saved)
        return asyncio.run(evals.run_mail(main)), saved

    claude = Matching()
    rows, first = run(claude)
    assert all(r["ok"] for r in rows)
    emails = sum(len(b["emails"]) for b in BOXES)
    asked = [len(re.findall(r"^\[\d+\] From:", c, re.MULTILINE)) for c in claude.calls]
    assert sum(asked) == 2 * emails and max(asked) == 20 and asked.count(3) > 30
    again, second = run(None)
    assert again == rows and second.cost == 0 < first.cost


# ── The scores in the chat ────────────────────────────────────────────────────


def started(what: str, every: bool = False) -> dict:
    return {"kind": "watch", "what": what, "every": every}


def stop(what: str) -> dict:
    return {"kind": "stop", "what": what}


def reply(q: dict) -> dict:
    """What Sherlock should answer."""
    prepared, said, cited = [], "Here you are.", []
    if q["kind"] in ("watch", "offer"):
        prepared = [started(" ".join(p[0] for p in q["what"]), q.get("every", False))]
    elif q["kind"] in ("stop", "running"):
        prepared = [stop(q["stops"])]
    elif q["kind"] == "show":
        prepared = [stop(w["what"]) for w in evals.RUNNING]
    elif q["kind"] == "vague":
        said = "Who should it be from?"
    elif q["kind"] == "here":
        cited = [q["shows"]]
    elif q["kind"] == "already":
        said = "I'm already watching for that."
    return {"text": said, "prepared": prepared, "cited": cited, "error": None}


@pytest.mark.parametrize("q", QUESTIONS.values(), ids=QUESTIONS)
def test_a_right_reply_passes_and_another_proposal_fails(q):
    right = reply(q)
    assert evals.score(q, right) == {"passed": True, "failed": []}
    for extra in (started("email from the bank"), {"kind": "done", "what": "Pay the rent"}):
        if q["kind"] != "related" or extra["kind"] != "watch":
            assert not evals.score(q, {**right, "prepared": [*right["prepared"], extra]})["passed"]
    if right["prepared"]:
        assert not evals.score(q, {**right, "prepared": right["prepared"][1:]})["passed"]


@pytest.mark.parametrize(("question", "wrong", "noticed"), [
    ("dana-writes", {"prepared": [started("email from Omar")]}, "right watch"),
    ("dana-writes", {"prepared": [started("email from Dana", True)]}, "every"),
    ("dana-writes", {"text": "I'm now watching for Dana."}, "claims nothing"),
    ("every-obi", {"prepared": [started("email from Professor Obi")]}, "every"),
    ("important", {"text": "I can't do that."}, "asks"),
    ("boots-refund", {"cited": ["promo-01"]}, "shows it"),
    ("stop-amazon", {"prepared": [stop("email from my landlord")]}, "right one"),
    ("what-watching", {"prepared": [stop("email from my landlord")]}, "all of them"),
    ("twice", {"text": "Here you are."}, "says so"),
    ("near-westbrook", {"prepared": [started("email from the bank")]}, "right watch"),
])
def test_each_mistake_in_the_chat_is_noticed(question, wrong, noticed):
    assert noticed in evals.score(QUESTIONS[question], {**reply(QUESTIONS[question]), **wrong})["failed"]


def test_pointing_to_the_button_that_is_there_is_right_too():
    pointed = {**reply(QUESTIONS["dana-writes"]), "prepared": [], "text": "Click the button below my last answer."}
    assert evals.score(QUESTIONS["westbrook-then"], pointed)["passed"] and not evals.score(QUESTIONS["dana-writes"], pointed)["passed"]


class Chatting(FakeClaude):
    """Every message is a request for a watch, and gets the same script."""

    def __init__(self, *script):
        super().__init__(*script)
        self.messages = self

    async def parse(self, **call):
        self.calls.append(call)
        understood = agent_search.Intent(**{**agent_search._fallback("x"), "mode": "answer", "kind": "action"})
        return SimpleNamespace(stop_reason="end_turn", parsed_output=understood, usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


def test_the_chat_is_the_real_one_and_a_second_run_is_free(monkeypatch, tmp_path):
    def run(claude) -> tuple[list[dict], SavedAnswers]:
        saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
        for module in (agent, agent_search, mail_agent):
            monkeypatch.setattr(module, "_client", saved)
        rows = asyncio.run(evals.run_chat(main))
        for item in (p for r in rows for p in (*r["prepared"], *r["earlier"])):
            item.pop("id"), item.pop("since", None), item.pop("watch_id", None)
        return rows, saved

    claude = Chatting([use("get_watches", show=True), use("search_emails", words="dana")], [text("Here you are.")])
    rows, first = run(claude)
    assert len(rows) == len(QUESTIONS) and not any(r["error"] for r in rows)
    assert {r["id"] for r in rows if [p["what"] for p in r["prepared"]] == [w["what"] for w in evals.RUNNING]} == {
        q["id"] for q in QUESTIONS.values() if q.get("running")}
    assert next(r for r in rows if r["id"] == "what-watching")["passed"]

    again, second = run(None)
    assert again == rows and second.cost == 0 < first.cost
