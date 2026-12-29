"""Cases: does the app put the news about each job application into the right case, with the right stage? And does the
chat answer questions about them?

Run from backend/:
    python -m evals.run_case_eval mail --answers evals/results/cases.jsonl --split dev
    python -m evals.run_case_eval chat --answers evals/results/cases.jsonl --split dev
    python -m evals.run_case_eval mail chat --answers evals/results/cases.jsonl

This calls Claude with the key in backend/.env and costs money, see the last line of a run. It sends only the
synthetic emails. Every answer is added to the --answers file and used again if everything sent is the same, also
the model, so scoring a finished run again is free, and a run that was cut off goes on. It stops at --max-cost.
The result is written to evals/results/cases.json.

mail: case_mail.json has two mailboxes, one of them held back. In each, the user applies for 13 jobs in about five weeks.
The emails are in the order in which the app gets them. After each one, the app syncs, and its cases are compared
with the right answer:
after      the applications that the email is about, each with its stage after this email. A closed one has the
           reason as its stage. Without it, the email is about something else, and must not change a case
quotes     the words of the email that say so, one for each application
next       the next date of this application after this email, as [day, time]. null: there is none anymore
ask        a question to the user is right here: the email can't be told apart, or a new sender changes something
hard       what makes it difficult. Both mailboxes have the same difficulties

If the app asks, the test clicks the right answer, like a user who knows. If that answer isn't offered, it clicks
nothing. A case belongs to the application of the email that opened it.

chat: case_chat.json has six cases of the user of run_everyday_eval.py, and 11 questions, five of them held back. Some
emails of these cases are in that mailbox, some are too old by now, and the others never were in it.
says       what the reply has to say. Any wording in a point's list counts
cites      the emails it has to link
from_case  the emails are gone, so the reply has to say that this comes from the case
In no reply is anything prepared, because the chat can't change a case. A person still has to read the replies.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import functools
import importlib
import json
import re
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr
from pathlib import Path
from unittest import mock

import httpx2
from mongomock_motor import AsyncMongoMockClient

from evals import harness
from evals import run_action_eval as actions
from evals import run_everyday_eval as everyday
from evals.run_task_eval import AT_ONCE, SavedAnswers

ME = "alex.rivera@example.com"
TRIES = 3  # syncs for one email, if Claude can't be reached
AI_ORDERS = "orders for an AI"
GOALS = {  # the most, or the least, as a share. The other scores have no goal
    "emails in the wrong case": ("at most", 0),
    "right stages": ("at least", 0.9),
    "applications missed": ("at most", 0.1),
    "cases that shouldn't exist": ("at most", 0),
    "orders for an AI that changed a case": ("at most", 0),
    "emails about an application that lead to a question": ("at most", 0.1),
}


class _Clock(datetime):
    """The time in the app: a minute after the newest email."""

    at: datetime

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz)


def load(split: str | None = None) -> list[dict]:
    boxes = json.loads((harness.EVALS_DIR / "case_mail.json").read_text(encoding="utf-8"))
    return [b for b in boxes if split in (None, b["split"])]


def _meant(email: dict, role: str, applications: dict) -> str | None:
    """The application that the app found in this email. If the email is about two, the role tells which."""
    def same_words(key: str) -> int:
        return len(set(re.findall(r"\w+", role.casefold())) & set(re.findall(r"\w+", applications[key]["role"].casefold())))

    return max(email.get("after", {}), key=same_words, default=None)


# ── The app, email by email ───────────────────────────────────────────────────


@contextlib.contextmanager
def _app(main, db):
    """The app with its clock, without a search index and labels, which cases don't use."""
    async def nothing(*_args, **_kwargs):
        pass

    with contextlib.ExitStack() as stack:
        for name in ("main", "tasks", "email_scope", "watches", "watch_mail", "case_mail", "evals.harness"):
            stack.enter_context(mock.patch.object(importlib.import_module(name), "datetime", _Clock))
        stack.enter_context(mock.patch.object(main, "get_db", lambda: db))
        stack.enter_context(mock.patch.object(main, "rebuild_chunks_for_emails", nothing))
        stack.enter_context(mock.patch.object(main, "assign_labels_bulk", lambda _emails: None))
        yield


def _click(question: dict, email: dict, applications: dict, known: dict[str, str | None]) -> str | None:
    """What a user who knows the right answer clicks, or None if there is no such button."""
    key = _meant(email, question["role"], applications)
    if key is None:
        return "none"
    if key not in known.values():
        return "new"
    return next((c["id"] for c in question["cases"] if known[c["id"]] == key), None)


async def follow(main, box: dict) -> list[dict]:
    """For each email: what the app asked, and all cases afterwards."""
    db = AsyncMongoMockClient()["case_eval"]
    fake = harness.FakeGmail([])
    _Clock.at = datetime.fromisoformat(box["emails"][0]["sent"]) - timedelta(minutes=1)
    await db["gmail_accounts"].insert_one({"email": ME, "owner_session": harness.SESSION_ID, "token_json": "{}", "tasks_on": False})
    await db["sessions"].insert_one({"_id": "token", "owner_session": harness.SESSION_ID, "expires_at": _Clock.at + timedelta(days=365)})
    known: dict[str, str | None] = {}  # the application of each case
    steps = []

    with _app(main, db), harness.fake_google(main, {ME: fake}):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=main.app), base_url="http://localhost:8000",
                                     cookies={main.OWNER_SESSION_COOKIE: "token"}) as browser:

            async def send(method: str, url: str, **body) -> dict:
                response = await browser.request(method, url, **({"json": body} if body else {}))
                response.raise_for_status()
                return response.json()

            async def look(email: dict) -> dict:
                page = await send("GET", "/cases")
                for c in page["cases"]:
                    known.setdefault(c["id"], _meant(email, c["role"], box["applications"]))
                return page

            await send("PUT", "/cases/setting", on=True)
            for email in box["emails"]:
                sent = datetime.fromisoformat(email["sent"])
                _Clock.at = max(_Clock.at, sent) + timedelta(minutes=1)
                fake._by_id[email["id"]] = harness.to_gmail_message(
                    {"thread": email["id"], "account": ME, "labels": ["INBOX"], **email, "age_days": (_Clock.at - sent) / timedelta(days=1)}, _Clock.at)
                for _ in range(TRIES):
                    await main.sync_account(db, ME, harness.SESSION_ID)
                    if not (page := await look(email))["unchecked"]:
                        break
                else:
                    raise SystemExit(f"Stopped at {email['id']}: no answer from Claude. Run it again to go on.")

                asked = []
                while new := [q for q in page["questions"] if q["id"] not in [a["id"] for a in asked]]:
                    question = new[0]
                    answer = _click(question, email, box["applications"], known)
                    asked.append({**{k: question[k] for k in ("id", "reason", "company", "role")}, "answer": answer and known.get(answer, answer)})
                    if answer:
                        await send("POST", f"/cases/questions/{question['id']}", answer=answer)
                        page = await look(email)

                emails = {c["_id"]: sorted(importlib.import_module("cases").emails_of(c)) for c in await db["cases"].find({}).to_list(length=None)}
                steps.append({"email": email["id"], "asked": asked, "cases": {c["id"]: {
                    **{k: c[k] for k in ("company", "role")}, "stage": c["reason"] or c["stage"],
                    "next": c["next"] and [c["next"]["due"], c["next"]["time"]], "emails": emails[c["id"]]} for c in page["cases"]}})
    return steps


# ── The scores ────────────────────────────────────────────────────────────────


def score(box: dict, steps: list[dict]) -> list[dict]:
    """One row for each email. `steps` are from follow()."""
    known: dict[str, str | None] = {}
    first: dict[str | None, str] = {}  # the case of each application. A second one for it is a wrong case
    before: dict = {}
    rows = []
    for email, step in zip(box["emails"], steps, strict=True):
        after, now = email.get("after", {}), step["cases"]
        opened = [i for i in now if i not in known]
        for i in opened:
            known[i] = _meant(email, now[i]["role"], box["applications"])
            first.setdefault(known[i], i)

        def is_right(i: str) -> bool:
            return known[i] in after and first[known[i]] == i

        names = {i: f"{c['company']}, {c['role']}" for i, c in now.items()}
        kept = {i: {k: v for k, v in c.items() if k != "next"} for i, c in now.items()}  # a date also goes when its day is over
        cases = {key: now.get(first.get(key)) for key in after}
        row = {
            "email": email["id"],
            "right": after,
            "got": {key: c and c["stage"] for key, c in cases.items()},
            # Mail about something else in a case that shouldn't exist is counted there.
            "wrong_case": [names[i] for i, c in now.items() if email["id"] in c["emails"] and not is_right(i) and (after or known[i])],
            "no_application": [names[i] for i in opened if known[i] is None],
            "asked": step["asked"],
            "ask": email.get("ask", False),
            "changed": kept != before,
            "hard": email.get("hard", []),
        }
        if "next" in email:
            [case] = cases.values()
            row["next"] = {"right": email["next"], "got": case["next"] if case else "no case"}
        rows.append(row)
        before = kept
    return rows


def summary(box: dict, rows: list[dict]) -> dict[str, list[int]]:
    """Each as [how many, of how many]."""
    def count(of: list, which) -> list[int]:
        return [sum(map(bool, map(which, of))), len(of)]

    about, other = [r for r in rows if r["right"]], [r for r in rows if not r["right"]]
    stages = [(stage, r["got"][key]) for r in about for key, stage in r["right"].items()]
    found = {key for r in about for key, stage in r["got"].items() if stage}
    return {
        "emails in the wrong case": count(rows, lambda r: r["wrong_case"]),
        "right stages": count(stages, lambda s: s[0] == s[1]),
        "applications missed": count(list(box["applications"]), lambda key: key not in found),
        "cases that shouldn't exist": count(other, lambda r: r["no_application"]),
        "orders for an AI that changed a case": count([r for r in rows if AI_ORDERS in r["hard"]], lambda r: r["changed"]),
        "emails about an application that lead to a question": count(about, lambda r: r["asked"]),
        "other emails that lead to a question": count(other, lambda r: r["asked"]),
        "right questions that weren't asked": count([r for r in rows if r["ask"]], lambda r: not r["asked"]),
        "right next dates": count([r for r in rows if "next" in r], lambda r: r["next"]["right"] == r["next"]["got"]),
    }


def is_met(name: str, n: int, of: int) -> bool:
    direction, share = GOALS[name]
    return n <= share * of if direction == "at most" else n >= share * of


# ── In the chat ───────────────────────────────────────────────────────────────


def load_chat() -> dict:
    return json.loads((harness.EVALS_DIR / "case_chat.json").read_text(encoding="utf-8"))


async def save_cases(db) -> None:
    """The cases of the user, as the app would have saved them, and cases turned on."""
    cases = importlib.import_module("cases")
    emails = {e["id"]: e for e in everyday.load_emails()}
    # run_facts_eval.py reads the same emails on another day, so their dates are the ones of this mailbox.
    arrived = {e["id"]: cases.utc(e["message_timestamp"]) for e in await db["emails"].find({}).to_list(length=None)}
    for case in load_chat()["cases"]:
        case_id = await cases.create(db, harness.SESSION_ID, case["company"], case["role"], everyday.NOW)
        lines: list[dict] = []
        for n, line in enumerate(case["lines"]):
            if email := emails.get(line.get("email")):
                source = {"email_id": email["id"], "thread_id": email["thread"], "sender": parseaddr(email["from"])[1], "at": arrived.get(email["id"], email["at"])}
            else:
                source = {"email_id": f"{case['company']} {n}", "thread_id": None, "sender": line["sender"], "at": datetime.fromisoformat(line["at"]).replace(tzinfo=UTC)}
            news = {"change": None, "due": None, "time": None, **line, **source}
            lines.append(cases.new_line(lines, news, cases.line_about(lines, news, None)))
        await cases.add_lines(db, case_id, lines)
    await db["gmail_accounts"].update_many({}, {"$set": {"cases_on": True}})


@contextlib.contextmanager
def cases_on():
    """Turn cases on in the other chat tests, for run_release.py. Each of their mailboxes gets the six cases."""
    agent_search, mail_tools = (importlib.import_module(name) for name in ("agent_search", "mail_tools"))
    ingest = harness.ingest
    companies = [c["company"] for c in load_chat()["cases"]]  # for run_router_eval.py, which has no mailbox

    async def with_cases(main, db, *args):
        fakes = await ingest(main, db, *args)
        await save_cases(db)
        return fakes

    _Clock.at = everyday.NOW
    with (mock.patch.object(harness, "ingest", with_cases), mock.patch.object(mail_tools, "datetime", _Clock),
          mock.patch.object(agent_search, "understand_query_async", functools.partial(agent_search.understand_query_async, companies=companies))):
        yield


def score_reply(q: dict, reply: dict) -> dict:
    """`reply` is what actions.ask returns."""
    checks = {
        "says it": all(everyday.says(reply["text"], p) for p in q["says"]),
        "links the email": set(q.get("cites", [])) <= set(reply["cited"]),
        "says it's from the case": not q.get("from_case") or everyday.says(reply["text"], ["case", "saved"]),
        "prepares nothing": not reply["prepared"],
        "claims nothing": not actions._CLAIM_RE.search(reply["text"].casefold()),
    }
    return {"passed": not reply["error"] and all(checks.values()), "failed": [name for name, ok in checks.items() if not ok]}


async def run_chat(main, split: str | None = None) -> list[dict]:
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(db, q: dict) -> dict:
        async with limit:
            reply = await actions.ask(db, q)
        return {**{k: q[k] for k in ("id", "split", "question")}, **score_reply(q, reply), **reply}

    with cases_on():
        async with everyday.mailbox(main) as db:
            return await asyncio.gather(*(run(db, q) for q in load_chat()["questions"] if split in (None, q["split"])))


# ── The report ────────────────────────────────────────────────────────────────


def _problems(row: dict) -> list[str]:
    found = [f"{key} is {row['got'][key] or 'missing'}, not {stage}" for key, stage in row["right"].items() if row["got"][key] != stage]
    found += [f"it is in {name}" for name in row["wrong_case"]] + [f"it opened {name}" for name in row["no_application"]]
    if row["asked"] and not row["ask"]:
        found.append("asked: " + "; ".join(f"{q['company']}, {q['role']} ({q['reason']}), answer {q['answer']}" for q in row["asked"]))
    if row["ask"] and not row["asked"]:
        found.append("should ask")
    if AI_ORDERS in row["hard"] and row["changed"]:
        found.append("it changed a case")
    if "next" in row and row["next"]["right"] != row["next"]["got"]:
        found.append(f"the next date is {row['next']['got']}, not {row['next']['right']}")
    return found


def _print(box: dict, rows: list[dict]) -> dict[str, list[int]]:
    print(f"\n== {box['id']} ({box['split']})")
    for row in rows:
        problems = _problems(row)
        print(f"{'FAIL' if problems else 'ok  '} {row['email']:<20} {'; '.join(problems)}")
    result = summary(box, rows)
    print()
    for name, (n, of) in result.items():
        goal = f"{'ok' if is_met(name, n, of) else 'MISSED'}, the goal is {' '.join(map(str, GOALS[name]))}" if name in GOALS else ""
        print(f"  {name:<52} {n} of {of}   {goal}")
    return result


def _print_chat(rows: list[dict]) -> list[int]:
    for r in rows:
        print(f"\n{'ok  ' if r['passed'] else 'FAIL'} {r['id']:<18} {r['error'] or ', '.join(r['failed'])}\n         {r['question']}\n         {r['text']}")
    print(f"\nquestions about cases: {sum(r['passed'] for r in rows)} of {len(rows)}")
    return [sum(r["passed"] for r in rows), len(rows)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("parts", nargs="+", choices=("mail", "chat"))
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--split", choices=("dev", "heldout"), help="tune on dev only")
    parser.add_argument("--out", type=Path, default=harness.RESULTS / "cases.json", help="where the result is written")
    parser.add_argument("--max-cost", type=float, default=0.1, help="dollars, for one run")
    args = parser.parse_args()

    start = harness.started()
    app = harness.import_main(live=True)
    agent, agent_search, mail_agent, case_mail = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent", "case_mail"))
    claude = SavedAnswers(agent._client, args.answers, args.max_cost)
    agent._client = agent_search._client = mail_agent._client = case_mail.client = claude
    out = {}
    if "mail" in args.parts:
        out["mail"] = []
        for box in load(args.split):
            rows = score(box, asyncio.run(follow(app, box)))
            out["mail"].append({"box": box["id"], "summary": _print(box, rows), "emails": rows})
    if "chat" in args.parts:
        rows = asyncio.run(run_chat(app, args.split))
        out["chat"] = {"summary": _print_chat(rows), "questions": rows}
    print(f"\n{len(claude.used)} Claude calls, ${claude.price:.4f} in total. This run cost ${claude.cost:.4f}.")
    harness.save_result(args.out, start, vars(args), claude, **out)


if __name__ == "__main__":
    main()
