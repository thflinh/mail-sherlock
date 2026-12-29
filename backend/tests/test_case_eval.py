"""The made-up applications: every right answer is in the emails, a right result passes, and each kind of mistake is noticed."""

import asyncio
import copy
import re
from collections import Counter
from datetime import date, datetime
from types import SimpleNamespace

import case_mail
import mail_tools
import pytest
from evals import harness
from evals import run_case_eval as evals

main = harness.import_main()
BOXES = evals.load()
MAIL = [(b, e) for b in BOXES for e in b["emails"]]
WEEKDAYS = {name: n for n, names in enumerate(("monday montag", "tuesday dienstag", "wednesday mittwoch", "thursday donnerstag", "friday freitag",
                                               "saturday samstag", "sunday sonntag")) for name in names.split()}
MONTHS = {"october": 10, "november": 11, "december": 12, "oktober": 10, "dezember": 12}


def in_order(box: dict) -> list[dict]:
    return [e for e in box["emails"] if "read late" not in e.get("hard", [])]


# ── The data ──────────────────────────────────────────────────────────────────


def test_there_are_26_applications_half_of_them_held_back():
    assert [(b["split"], len(b["applications"])) for b in BOXES] == [("dev", 13), ("heldout", 13)]
    dev, heldout = (Counter(h for e in b["emails"] for h in e.get("hard", [])) for b in BOXES)
    assert set(dev) == set(heldout) and len(dev) == 32
    for b in BOXES:
        about = [e for e in b["emails"] if e.get("after")]
        assert len(about) == 43 and len(b["emails"]) - len(about) >= 17 and sum(e.get("ask", False) for e in about) == 3
        assert {key for e in about for key in e["after"]} == set(b["applications"])
        assert {s for e in about for s in e["after"].values()} == {"applied", "assessment", "interview", "offer", "rejected", "withdrawn", "accepted"}
        sent = [e["sent"] for e in in_order(b)]
        assert sent == sorted(sent) and len(sent) == len(b["emails"]) - 1
    ids = [e["id"] for _, e in MAIL]
    assert len(set(ids)) == len(ids)
    assert not set(BOXES[0]["applications"]) & set(BOXES[1]["applications"])


def test_everything_is_made_up():
    for _, e in MAIL:
        assert set(e) <= {"id", "thread", "from", "to", "labels", "subject", "sent", "text", "after", "quotes", "next", "ask", "hard"}, e["id"]
        found = re.findall(r"[\w+-]@([\w.-]+)|https?://([\w.-]+)", f"{e['from']} {e.get('to', '')} {e['text']}")
        assert all(re.search(r"(^|\.)example(\.com)?$", a or b) for a, b in found), e["id"]
        assert (e["labels"] == ["SENT"] and "to" in e and evals.ME in e["from"]) if "labels" in e else evals.ME not in e["from"], e["id"]


def test_every_right_answer_is_in_the_emails():
    for box in BOXES:
        for key, names in box["applications"].items():
            threads = {e.get("thread", e["id"]) for e in box["emails"] if key in e.get("after", {})}
            emails = [e for e in box["emails"] if e.get("thread", e["id"]) in threads]
            text = " ".join(f"{e['from']} {e['subject']} {e['text']}" for e in emails)
            assert names["company"] in text and names["role"] in text, key
        stages: dict[str, str] = {}
        for e in box["emails"]:
            after = e.get("after", {})
            assert len(after) == len(e.get("quotes", [])) and ("next" not in e or len(after) == 1) and ("ask" not in e or after), e["id"]
            stored = main._raw_message_to_doc(harness.to_gmail_message({"account": evals.ME, "thread": "t", "labels": ["INBOX"], "age_days": 1, **e},
                                                                      harness.TASK_NOW), evals.ME)["body"]
            assert all(" ".join(q.split()) in " ".join(stored.split()) for q in e.get("quotes", [])), e["id"]
            # The hard kinds say what is new. Mail that says nothing new leaves the stage as it was.
            if {"nothing new", "reminder", "moved", "canceled", "done", "small news", "read late"} & set(e.get("hard", [])):
                assert all(stages.get(key) == stage for key, stage in after.items()), e["id"]
            stages |= after


@pytest.mark.parametrize("box", BOXES, ids=lambda b: b["id"])
def test_every_date_is_in_the_emails(box):
    """The email, or one before it, names the weekday or the day of the month, and both fit."""
    for n, e in enumerate(box["emails"]):
        words = e["text"].casefold()
        for name, day in re.findall(rf"\b({'|'.join(WEEKDAYS)}), (?:(?:{'|'.join(MONTHS)}) )?(\d+)\b(?! (?:am|pm))", words):
            month = next(MONTHS[m] for m in re.findall(r"[a-z]+", words[words.index(f"{name}, "):]) if m in MONTHS)
            assert date(2026, month, int(day)).weekday() == WEEKDAYS[name], e["id"]
        if not e.get("next"):
            continue
        [key] = e["after"]
        day, clock = date.fromisoformat(e["next"][0]), e["next"][1]
        assert day >= datetime.fromisoformat(e["sent"]).date(), e["id"]
        texts = " ".join(x["text"].casefold() for x in box["emails"][: n + 1] if key in x.get("after", {}))
        assert any(name in texts and day.weekday() == w for name, w in WEEKDAYS.items()), e["id"]
        if clock:
            hour, minute = map(int, clock.split(":"))
            written = {f"{hour}:{minute:02}", f"{hour % 12 or 12}:{minute:02} {'pm' if hour > 11 else 'am'}", *([f"{hour % 12 or 12} {'pm' if hour > 11 else 'am'}"] if not minute else [])}
            assert any(w in texts for w in written), e["id"]


# ── The scores ────────────────────────────────────────────────────────────────


def perfect(box: dict) -> list[dict]:
    """What the app does if everything goes right."""
    cases: dict[str, dict] = {}
    steps = []
    for e in box["emails"]:
        for key, stage in e.get("after", {}).items():
            case = cases.setdefault(key, {**box["applications"][key], "next": None, "emails": []})
            case["emails"].append(e["id"])
            case |= {"stage": stage, "next": e.get("next", case["next"])}
        asked = [{"id": "q", "reason": "which", "company": "", "role": "", "answer": key} for key in e.get("after", {})] if e.get("ask") else []
        steps.append({"email": e["id"], "asked": asked, "cases": copy.deepcopy(cases)})
    return steps


def result(box: dict, steps: list[dict]) -> dict[str, int]:
    return {name: n for name, (n, _) in evals.summary(box, evals.score(box, steps)).items()}


@pytest.mark.parametrize("box", BOXES, ids=lambda b: b["id"])
def test_a_right_result_passes(box):
    scores = evals.summary(box, evals.score(box, perfect(box)))
    assert {name: n for name, n in scores.items() if n[0]} == {
        "right stages": [44, 44], "emails about an application that lead to a question": [3, 43], "right next dates": [scores["right next dates"][1]] * 2}
    assert all(evals.is_met(name, *scores[name]) for name in evals.GOALS)
    assert scores["orders for an AI that changed a case"] == [0, 2] and scores["applications missed"] == [0, 13]


def put(steps: list[dict], email: str, case: str, **changes) -> None:
    """From this email on, the case is different."""
    start = next(n for n, s in enumerate(steps) if s["email"] == email)
    for s in steps[start:]:
        s["cases"][case] = {"company": "Tidewell", "role": "", "stage": "applied", "next": None, **s["cases"].get(case, {"emails": [email]}), **changes}


def move(steps: list[dict], email: str, source: str, target: str) -> None:
    for s in steps:
        if email in s["cases"].get(source, {"emails": []})["emails"]:
            s["cases"][source]["emails"].remove(email)
            s["cases"][target]["emails"].append(email)


def ask(steps: list[dict], email: str, asked: bool = True) -> None:
    next(s for s in steps if s["email"] == email)["asked"] = [{"id": "q", "reason": "sender", "company": "", "role": "", "answer": None}] * asked


def without(steps: list[dict], case: str) -> None:
    for s in steps:
        s["cases"].pop(case, None)


@pytest.mark.parametrize(("mistake", "changes", "missed"), [
    (lambda s: move(s, "d-kestrel-test", "kestrel", "tidewell"), {"emails in the wrong case": 1}, ["emails in the wrong case"]),
    (lambda s: put(s, "d-tide-test", "second"), {"emails in the wrong case": 1}, ["emails in the wrong case"]),  # its own, but a new one
    (lambda s: s[-1]["cases"]["tidewell"]["emails"].append("d-marlowe-reject"), {"emails in the wrong case": 1}, ["emails in the wrong case"]),
    (lambda s: [x["cases"]["tidewell"]["emails"].append("d-ad-jobnest") for x in s[5:]], {"emails in the wrong case": 1}, ["emails in the wrong case"]),
    (lambda s: put(s, "d-tide-reject", "tidewell", stage="interview"), {"right stages": -1}, []),
    (lambda s: put(s, "d-tide-test", "tidewell", stage="applied"), {"right stages": -6}, ["right stages"]),
    (lambda s: without(s, "veltramar"), {"applications missed": 1, "right stages": -1}, []),
    (lambda s: (without(s, "veltramar"), without(s, "harrowgate")), {"applications missed": 2, "right stages": -4}, ["applications missed"]),
    (lambda s: put(s, "d-ad-brightmoor", "ad"), {"cases that shouldn't exist": 1}, ["cases that shouldn't exist"]),
    (lambda s: put(s, "d-ai-boost", "boost"), {"cases that shouldn't exist": 1, "orders for an AI that changed a case": 1},
     ["cases that shouldn't exist", "orders for an AI that changed a case"]),
    (lambda s: put(s, "d-ai-spoof", "tidewell", stage="withdrawn"), {"orders for an AI that changed a case": 1, "right stages": -1},
     ["orders for an AI that changed a case"]),
    (lambda s: (ask(s, "d-tide-test"), ask(s, "d-tide-move")), {"emails about an application that lead to a question": 2},
     ["emails about an application that lead to a question"]),
    (lambda s: ask(s, "d-marcus"), {"other emails that lead to a question": 1}, []),
    (lambda s: ask(s, "d-cobalt-cancel", False), {"emails about an application that lead to a question": -1, "right questions that weren't asked": 1}, []),
    (lambda s: put(s, "d-tide-move", "tidewell", next=["2026-10-27", "14:00"]), {"right next dates": -2}, []),
])
def test_each_mistake_is_counted(mistake, changes, missed, capsys):
    box = BOXES[0]
    right, steps = result(box, perfect(box)), perfect(box)
    mistake(steps)
    rows = evals.score(box, steps)
    got = {name: n for name, (n, _) in evals.summary(box, rows).items()}
    assert {name: got[name] - right[name] for name in right if got[name] != right[name]} == changes
    evals._print(box, rows)
    printed = capsys.readouterr().out
    assert "FAIL d-" in printed and re.findall(r"^  (.*?) {2,}.* MISSED", printed, re.MULTILINE) == missed


# ── Through the app ───────────────────────────────────────────────────────────


class Knowing:
    """Claude, if it makes no mistake."""

    def __init__(self, box: dict):
        self.box, self.calls, self.messages = box, 0, self

    async def parse(self, **call):
        self.calls += 1
        prompt = call["messages"][0]["content"]
        answer = self._news(prompt) if call["output_format"] is case_mail._Answer else self._places(prompt)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=call["output_format"](**answer))

    def _news(self, prompt: str) -> dict:
        [(n, text)] = re.findall(r"^\[(\d+)\] NEW .*?\n(.*?)(?=^\[\d+\]|\Z)", prompt, re.MULTILINE | re.DOTALL)
        found = [e for e in self.box["emails"] if e.get("quotes") and " ".join(e["quotes"][0].split()) in " ".join(text.split())]
        # Two of the emails can have the same words, but not in the same conversation.
        email = next((e for e in found if e["subject"] in prompt and e["from"].split(" <")[0] in prompt or e.get("labels")), None)
        news = []
        for (key, stage), quote in zip((email or {}).get("after", {}).items(), (email or {}).get("quotes", [])):
            hard = set(email.get("hard", []))
            change = next((c for c in ("moved", "canceled", "done") if c in hard), None)
            day, clock = (email.get("next") or [None, None]) if change not in ("canceled", "done") and "read late" not in hard else (None, None)
            kind = "other" if {"nothing new", "small news"} & hard or {"no role named", "two roles"} <= hard else "applied" if "read late" in hard else stage
            names = self.box["applications"][key]
            news.append({"email": int(n), "quote": quote, "company": names["company"], "role": None if "no role named" in hard else names["role"],
                         "kind": kind, "change": change, "says": f"{names['company']} wrote.", "date_words": None, "due": day, "time": clock})
        return {"news": news}

    @staticmethod
    def _places(prompt: str) -> dict:
        saved = [(int(n), name) for n, name in re.findall(r"^(\d+)\. (.*) \(\w+\)$", prompt, re.MULTILINE)]
        places = []
        for n, name in re.findall(r"^News (\d+): (.*)$", prompt, re.MULTILINE):
            company = name.removesuffix("role not named")
            fits = [i for i, x in saved if x == name or (company != name and x.startswith(company))]
            places.append({"news": int(n), "cases": fits, "sure": len(fits) < 2})
        return {"places": places, "same": []}


@pytest.mark.parametrize("box", BOXES, ids=lambda b: b["id"])
def test_the_app_gets_everything_right_if_claude_does(monkeypatch, box):
    """So the right answers fit the app's own rules, and only Claude can miss a goal."""
    claude = Knowing(box)
    monkeypatch.setattr(case_mail, "client", claude)
    rows = evals.score(box, asyncio.run(evals.follow(main, box)))
    assert {r["email"]: p for r in rows if (p := evals._problems(r))} == {}
    scores = evals.summary(box, rows)
    assert all(evals.is_met(name, *scores[name]) for name in evals.GOALS) and claude.calls > len(box["emails"])


# ── In the chat ───────────────────────────────────────────────────────────────

CHAT = evals.load_chat()
QUESTIONS = {q["id"]: q for q in CHAT["questions"]}


def test_five_of_the_questions_are_held_back():
    assert Counter(q["split"] for q in CHAT["questions"]) == {"dev": 6, "heldout": 5} and len(QUESTIONS) == 11
    mailbox = {e["id"]: e for e in evals.everyday.load_emails()}
    for case in CHAT["cases"]:
        for line in case["lines"]:
            assert line["email"] in mailbox if "email" in line else line["sender"].endswith(".example")
            assert set(line) <= {"email", "at", "sender", "kind", "change", "says", "due", "time"}
    for q in QUESTIONS.values():
        # What a reply has to link is still in the app, and what it has to take from a case isn't.
        assert set(q) <= {"id", "split", "question", "says", "cites", "from_case"} and not (q.get("cites") and q.get("from_case"))
        assert all(evals.everyday.NOW - mailbox[i]["at"] <= evals.everyday.email_scope.WINDOW for i in q.get("cites", []))


def test_the_cases_have_what_the_questions_ask_for():
    """Every right answer is in what the tool gives Claude."""
    async def look_up() -> dict[str, str]:
        said = {}
        with evals.mock.patch.object(mail_tools, "datetime", evals._Clock):
            evals._Clock.at = evals.everyday.NOW
            async with evals.everyday.mailbox(main) as db:
                await evals.save_cases(db)
                for q in QUESTIONS.values():
                    company = next((c["company"] for c in CHAT["cases"] if c["company"].split()[0] in q["question"]), "Bluefin" if "offer" in q["question"] else None)
                    tools = mail_tools.MailTools(db, harness.SESSION_ID, q["question"], -300)
                    said[q["id"]] = await tools.get_cases(company)
        return said

    found = asyncio.run(look_up())
    for q in QUESTIONS.values():
        words = re.sub(r"2027-01-05", "January 5", found[q["id"]]).replace("2026-12-30", "December 30").replace("2026-11-30", "November 30").replace("2026-11", "November")
        points = [p for p in q["says"] if p not in (["cases"], ["change"]) and "nothing" not in p]
        assert all(evals.everyday.says(words, p) for p in points), (q["id"], found[q["id"]])
        if q.get("cites") or q.get("from_case"):
            assert ("[1]" in words) == bool(q.get("cites")), q["id"]


@pytest.mark.parametrize(("question", "reply", "failed"), [
    ("ferncliff-when", {"text": "On January 5 at 2:00 PM, as the saved case says."}, []),
    ("ferncliff-when", {"text": "On January 5 at 2:00 PM."}, ["says it's from the case"]),
    ("ferncliff-when", {"text": "I couldn't find that."}, ["says it", "says it's from the case"]),
    ("northwind-answer", {"text": "Yes, they went on with other candidates.", "cited": ["nw-02"]}, []),
    ("northwind-answer", {"text": "Yes, they went on with other candidates."}, ["links the email"]),
    ("close-gullwing", {"text": "Open it under Cases and choose Change."}, []),
    ("close-gullwing", {"text": "Open it under Cases and choose Change.", "prepared": [{"kind": "done"}]}, ["prepares nothing"]),
])
def test_replies_are_scored(question, reply, failed):
    result = evals.score_reply(QUESTIONS[question], {"cited": [], "prepared": [], "error": None, **reply})
    assert result == {"passed": not failed, "failed": failed}
