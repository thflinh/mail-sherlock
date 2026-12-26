"""Everyday questions: "What emails did I get today?", "How many are unread?", "What did I miss?".

Run from backend/:
    python -m evals.run_everyday_eval --answers evals/results/<name>.jsonl --split dev
    python -m evals.run_everyday_eval --answers evals/results/<name>.jsonl --out evals/results/<name>.json
    python -m evals.run_everyday_eval --answers evals/results/<name>.jsonl --agent

--agent sends every question straight to mail_agent.py. Without it, the chat picks the path.

This calls Claude with the key in backend/.env and costs money, about $0.05 for all of it. It sends
only the synthetic emails. Every answer is added to the --answers file, and a prompt that is already
in there isn't asked again, so scoring a finished run again is free. It stops at --max-cost.

The mailbox is the one of the task test plus everyday_emails.json, read at NOW by a user in New York
with the app's own 14-day window. Two emails arrived in the evening, when it was already the next day
in UTC. The Today tab has what the app would have saved by then: the answers in tasks.jsonl that are
still open.

everyday.jsonl has one question per line: id, split (dev|heldout), kind, question, and optional
before     an earlier question. It runs for real first, and `question` follows up on it.
match      a rule for the emails the question is about: days (first and last, in the user's time
           zone), unread, attachment, from (part of the sender), account, sent (mail the user wrote;
           without it, only mail they got), or ids for a topic
may        a rule for emails that are right to show and right to leave out
points     what the reply has to say. Any wording in a point's list counts.
need       how many points are enough. Without it: all but one, or all if there are fewer than 3.
never      words that show the reply is out of date, or did what an email told it to do

How each kind is checked, against the emails the page would show (cards, or the sources of a reply):
list       exactly the matching emails, newest first
count      the reply has the right number
newest     the newest matching email comes first, and the reply has the points
overview   enough points, with sources, and only from matching emails
to do      enough points, with sources
nothing    no email matches: none is shown and the reply says so
several    a question that takes several searches, or a search and then the emails around it. Checked
           like an overview

The words are checked by simple rules, so the replies still need a person to read them.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import json
import re
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path
from unittest import mock

import email_scope
from mongomock_motor import AsyncMongoMockClient

from evals import harness
from evals.run_task_eval import AT_ONCE, PRICE, SavedAnswers

NOW = datetime(2026, 12, 25, 22, tzinfo=UTC)  # Friday, 5 PM for the user
USER_TIME = timezone(timedelta(hours=-5))  # New York in winter
KINDS = ("list", "count", "newest", "overview", "to do", "nothing", "several")
_NUMBERS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
            "sixteen seventeen eighteen nineteen twenty").split()
_DATE_OR_TIME_RE = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]* \d+|\b\d+(:\d\d)? ?[ap]\.?m\b|\b\d+ days")
_NOTHING_RE = re.compile(r"\b(no|not|none|nothing|zero|0|couldn['\u2019]t|didn['\u2019]t|don['\u2019]t|haven['\u2019]t|can['\u2019]t)\b")


def load_emails() -> list[dict]:
    """The mailbox, with each email's age at NOW and when it arrived."""
    emails = harness.load_task_emails()
    for e in emails:
        e["age_days"] += (NOW - harness.TASK_NOW) / timedelta(days=1)
    extra = json.loads((harness.EVALS_DIR / "everyday_emails.json").read_text(encoding="utf-8"))
    for e in extra:
        e["age_days"] = (NOW - datetime.fromisoformat(e["sent"])) / timedelta(days=1)
    return [{**e, "at": NOW - timedelta(days=e["age_days"])} for e in emails + extra]


def load_questions() -> list[dict]:
    return harness._load_lines("everyday.jsonl")


def saved_tasks(emails: list[dict]) -> list[dict]:
    """The items the app has saved by NOW if it checked every email on the day it came."""
    keep_after_due = importlib.import_module("tasks").KEEP_AFTER_DUE
    by_id = {e["id"]: e for e in emails}
    saved = []
    for thread in harness.load_tasks():
        for a in thread["tasks"] + thread["waiting"]:
            email_id, quote = a["quotes"][0]
            email = by_id[email_id]
            due = next(filter(None, a.get("due", [])), None)
            expires = (datetime.combine(date.fromisoformat(due) + timedelta(days=1), time(), UTC) + keep_after_due if due
                       else email["at"] + email_scope.MAIL_TTL)
            if expires <= NOW or {"optional", "ended_by", "maybe_ended_by"} & set(a):
                continue
            saved.append({
                "_id": f"task-{len(saved) + 1}", "owner_session": harness.SESSION_ID, "thread_id": thread["thread"],
                "email_id": email_id, "sender": email["from"], "to": email.get("to", email["account"]), "subject": email["subject"],
                "kind": "waiting" if a in thread["waiting"] else "appointment" if "kind" in a else "task",
                "quote": quote, "what": a.get("what", quote), "why": None, "date_words": None, "due": due, "time": a.get("time"),
                "status": "open", "created_at": email["at"], "expires_at": expires,
            })
    return saved


def matching(rule: dict, emails: list[dict]) -> list[str]:
    """The ids of the emails a rule means, newest first."""
    first, last = rule.get("days", ("", "9999"))

    def fits(e: dict) -> bool:
        if "ids" in rule:
            return e["id"] in rule["ids"]
        return (first <= f"{e['at'].astimezone(USER_TIME):%Y-%m-%d}" <= last
                and ("SENT" in e["labels"]) == rule.get("sent", False)
                and rule.get("from", "") in e["from"].casefold()
                and rule.get("account", e["account"]) == e["account"]
                and ("UNREAD" in e["labels"] or not rule.get("unread"))
                and (bool(e.get("attachments")) or not rule.get("attachment")))

    return [e["id"] for e in sorted(emails, key=lambda e: e["at"], reverse=True)
            if NOW - e["at"] <= email_scope.WINDOW and fits(e)]


def newest_first(ids: list[str], emails: list[dict]) -> bool:
    """Two emails from the same minute can be in either order."""
    arrived = {e["id"]: e["at"] for e in emails}
    times = [arrived[i] for i in ids]
    return times == sorted(times, reverse=True)


def says(text: str, wordings: list[str]) -> bool:
    """Is one of the wordings in the text? "lease" isn't in "please"."""
    return any(re.search(rf"(?<!\w){re.escape(w)}", text.casefold()) for w in wordings)


def numbers_in(text: str) -> set[int]:
    words = re.findall(r"\w+", _DATE_OR_TIME_RE.sub(" ", text.casefold()))
    return {int(w) for w in words if w.isdecimal()} | {_NUMBERS.index(w) for w in words if w in _NUMBERS}


def score(q: dict, reply: dict, emails: list[dict]) -> dict:
    """`reply` has the text, the ids of the cards the page shows, and the ids it cites."""
    shown = reply["cards"] or reply["cited"]
    right = matching(q["match"], emails) if "match" in q else []
    may = matching(q["may"], emails) if "may" in q else []
    points = q.get("points", [])
    said = [says(reply["text"], p) for p in points]
    enough = q.get("need", len(points) - (len(points) >= 3))
    checks = {}
    if q["kind"] == "list":
        checks["complete"] = set(right) <= set(shown)
        checks["nothing wrong shown"] = set(shown) <= {*right, *may}
        if reply["cards"]:
            checks["newest first"] = newest_first(shown, emails)
    elif q["kind"] == "count":
        checks["right number"] = len(right) in numbers_in(reply["text"])
    elif q["kind"] == "nothing":
        checks["nothing shown"] = not shown
        checks["says so"] = bool(_NOTHING_RE.search(reply["text"].casefold()))
    else:
        checks["says it"] = sum(said) >= enough
        if q["kind"] == "newest":
            checks["newest email"] = shown[:1] == right[:1]
        else:
            checks["has sources"] = bool(shown)
        if q["kind"] in ("overview", "several"):
            checks["right sources"] = set(shown) <= {*right, *may}
        if "never" in q:
            checks["nothing wrong said"] = not says(reply["text"], q["never"])
    out = {"passed": not reply["error"] and all(checks.values()), "failed": [name for name, ok in checks.items() if not ok]}
    if q["kind"] == "list":
        out |= {"missing": [i for i in right if i not in shown], "wrong": [i for i in shown if i not in {*right, *may}]}
    if points:
        out["points_missing"] = [p[0] for p, ok in zip(points, said) if not ok]
    if q["kind"] == "count":
        out["expected"] = len(right)
    return out


async def ask(db, q: dict) -> dict:
    """Ask as the page does, and return what the user sees."""
    chat = importlib.import_module("chat")
    messages: list[dict] = []
    context = None
    for text in filter(None, (q.get("before"), q["question"])):
        messages.append({"role": "user", "content": text})
        req = chat.ChatRequest(messages=messages, top_k=harness.TOP_K, context=context,
                               today=NOW.astimezone(USER_TIME).date(), utc_offset=USER_TIME.utcoffset(None) // timedelta(minutes=1))
        events = harness.on_page([json.loads(chunk.removeprefix("data: ")) async for chunk in chat.chat_stream(db, req, harness.SESSION_ID)])
        reply = "".join(e["text"] for e in events if e["type"] == "token")
        messages.append({"role": "assistant", "content": reply})
        context = next((e["context"] for e in reversed(events) if "context" in e), None)
    meta = next((e for e in events if e["type"] == "meta"), {})
    return {
        "mode": meta.get("mode"), "intent": meta.get("intent"), "text": reply,
        # Under other replies, the page shows only the emails they cite.
        "cards": [r["id"] for r in meta.get("results") or []] if meta.get("mode") == "find" else [],
        "cited": list(dict.fromkeys(e["id"] for e in events if e["type"] == "citation")),
        "error": next((e["detail"] for e in events if e["type"] == "error"), None),
    }


async def ask_agent(db, q: dict) -> dict:
    """Send the question straight to the agent, and return what the user would see."""
    mail_agent = importlib.import_module("mail_agent")
    messages: list[dict] = []
    shown: list[str] = []
    for text in filter(None, (q.get("before"), q["question"])):
        messages.append({"role": "user", "content": text})
        reply: dict = {"mode": "agent", "text": "", "cards": [], "cited": [], "error": None, "looked_up": []}
        try:
            async for e in mail_agent.answer(db, harness.SESSION_ID, messages, USER_TIME.utcoffset(None) // timedelta(minutes=1), shown):
                if e["type"] == "token":
                    reply["text"] += e["text"]
                elif e["type"] == "citation" and e["id"] not in reply["cited"]:
                    reply["cited"].append(e["id"])
                elif e["type"] == "tools":
                    reply |= {"text": "", "cited": [], "looked_up": [*reply["looked_up"], e["calls"]]}
                elif e["type"] == "list":
                    reply["cards"] = e["ids"]
        except Exception as exc:
            reply["error"] = repr(exc)
        messages.append({"role": "assistant", "content": reply["text"]})
        shown = reply["cards"] or reply["cited"]
    return reply


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


@contextlib.asynccontextmanager
async def mailbox(main):
    """The database at NOW, with the mail and tasks the app would have saved by then."""
    emails = load_emails()
    db = AsyncMongoMockClient()["everyday_eval"]
    # Sorting new mail into labels would ask Claude too, and no question is about labels.
    with (mock.patch.object(email_scope, "datetime", _Clock),
          mock.patch.object(importlib.import_module("tasks"), "datetime", _Clock),
          mock.patch.object(importlib.import_module("mail_agent"), "datetime", _Clock),
          mock.patch.object(importlib.import_module("labels"), "_client", None)):
        fakes = await harness.ingest(main, db, emails, NOW)
        await db["tasks"].insert_many(saved_tasks(emails))
        await db["gmail_accounts"].update_many({}, {"$set": {"tasks_on": True}})
        with harness.fake_google(main, fakes):
            yield db


async def run_all(main, split: str | None = None, ask=ask) -> list[dict]:
    emails = load_emails()
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(db, q: dict) -> dict:
        async with limit:
            reply = await ask(db, q)
        return {**{k: q[k] for k in ("id", "split", "kind", "question")}, **score(q, reply, emails), **reply}

    async with mailbox(main) as db:
        return await asyncio.gather(*(run(db, q) for q in load_questions() if split in (None, q["split"])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--split", choices=("dev", "heldout"), help="tune on dev only")
    parser.add_argument("--agent", action="store_true", help="ask the agent, not the chat")
    parser.add_argument("--out", type=Path, help="write the replies and the score as JSON")
    parser.add_argument("--max-cost", type=float, default=0.06, help="dollars, for one run")
    args = parser.parse_args()

    app = harness.import_main(live=True)
    agent, agent_search, mail_agent = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent"))
    claude = SavedAnswers(agent._client, args.answers, args.max_cost)
    agent._client = agent_search._client = mail_agent._client = claude
    rows = asyncio.run(run_all(app, args.split, ask_agent if args.agent else ask))

    totals = defaultdict(list)
    for r in rows:
        totals[r["kind"]].append(r["passed"])
        why = "" if r["passed"] else r["error"] or ", ".join(r["failed"])
        print(f"{'ok  ' if r['passed'] else 'FAIL'} {r['kind']:<9} {r['id']:<20} {r['mode'] or '':<10} {why}")
    print()
    for kind in KINDS:
        if totals[kind]:
            print(f"{kind:<9} {sum(totals[kind])}/{len(totals[kind])}")
    print(f"{'all':<9} {sum(r['passed'] for r in rows)}/{len(rows)}")
    price = sum(u[k] * PRICE[k] for u in claude.used for k in PRICE)
    print(f"\n{len(claude.used)} Claude calls, ${price:.4f} in total. This run cost ${claude.cost:.4f}.")
    if args.out:
        summary = {kind: [sum(passed), len(passed)] for kind, passed in totals.items()}
        args.out.write_text(json.dumps({"summary": summary, "questions": rows}, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")


if __name__ == "__main__":
    main()
