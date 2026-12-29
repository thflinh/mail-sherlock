"""Everyday questions: "What emails did I get today?", "How many are unread?", "What did I miss?".

Run from backend/:
    python -m evals.run_everyday_eval --answers evals/results/everyday.jsonl --split dev
    python -m evals.run_everyday_eval --answers evals/results/everyday.jsonl
    python -m evals.run_everyday_eval --answers evals/results/everyday.jsonl --tries 3
    python -m evals.compare_results evals/results/everyday.json
    python -m evals.run_everyday_eval --answers evals/results/everyday.jsonl --agent
    python -m evals.run_everyday_eval --answers evals/results/everyday.jsonl --earlier 5

--agent sends every question straight to mail_agent.py. Without it, the chat picks the path.

--earlier 5 asks each question in a chat that already has 5 others about other topics, with their
replies: 10 messages. They come from the last full test. Without --split it also asks 30 questions of
questions.jsonl that were right in that test, because those take the quick path (see chat.py). The
replies need a person to read them: none may use an email from the other topics by mistake.

This calls Claude with the key in backend/.env and costs money, about $0.09 for all of it. It sends
only the synthetic emails. Every answer is added to the --answers file and used again if everything
sent is the same, also the model, so scoring a finished run again is free. It stops at --max-cost.
The result is written to evals/results/everyday.json, and the last line above compares it with the one
that was committed last. With --tries 3, each question is asked 3 times, and counts with its share of right
tries. A run that was stopped goes on where it was.

The mailbox is the one of the task test plus everyday_emails.json, read at NOW by a user in New York
with the last 14 days of mail, which is what the app kept when it was written. Two emails arrived in the evening, when it was already the next day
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
only_days  the only days in their month that the reply may name
done       what the user has already done, see called_open() in reply_rules.py. The reply may not call it open

How each kind is checked, against the emails the page would show (cards, or the sources of a reply):
list       exactly the matching emails, newest first
count      the reply has the right number
newest     the newest matching email comes first, and the reply has the points
overview   enough points, with sources, and only from matching emails
to do      enough points, with sources
nothing    no email matches: none is shown and the reply says so
several    a question that takes several searches, or a search and then the emails around it. Checked
           like an overview

In every reply, a weekday next to a date has to be the right one.

The words are checked by simple rules, so the replies still need a person to read them.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import json
import random
import re
from datetime import UTC, date, datetime, time, timedelta, timezone
from unittest import mock

import email_scope
from mongomock_motor import AsyncMongoMockClient

from evals import harness, runs
from evals.reply_rules import called_open, other_days, wrong_weekdays
from evals.run_task_eval import AT_ONCE

NOW = datetime(2026, 12, 25, 22, tzinfo=UTC)  # Friday, 5 PM for the user
USER_TIME = timezone(timedelta(hours=-5))  # New York in winter
WINDOW = timedelta(days=14)  # of this mailbox. The app itself has 7 days
RULES = 2  # of score(). Add one when it changes, so that a comparison can warn
MAX_COST = 0.11  # dollars, for each try
KINDS = ("list", "count", "newest", "overview", "to do", "nothing", "several")
FULL_TEST = {name: harness.EVALS_DIR / "results" / f"2026-12-26-{name}-full.json" for name in ("everyday", "old")}
OLD_QUESTIONS = 30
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
    tasks = importlib.import_module("tasks")
    keep_after_due, keep_without_date = tasks.KEEP_AFTER_DUE, tasks.KEEP_WITHOUT_DATE
    by_id = {e["id"]: e for e in emails}
    saved = []
    for thread in harness.load_tasks():
        for a in thread["tasks"] + thread["waiting"]:
            email_id, quote = a["quotes"][0]
            email = by_id[email_id]
            due = next(filter(None, a.get("due", [])), None)
            expires = (datetime.combine(date.fromisoformat(due) + timedelta(days=1), time(), UTC) + keep_after_due if due
                       else email["at"] + keep_without_date)
            if expires <= NOW or {"optional", "ended_by", "maybe_ended_by"} & set(a):
                continue
            saved.append({
                "_id": f"task-{len(saved) + 1}", "owner_session": harness.SESSION_ID, "thread_id": thread["thread"],
                "email_id": email_id, "sender": email["from"], "to": email.get("to", email["account"]), "subject": email["subject"],
                "kind": "waiting" if a in thread["waiting"] else "appointment" if "kind" in a else "task",
                "quote": quote, "what": a.get("what", quote), "why": None, "date_words": None, "due": due, "time": a.get("time"),
                "status": "open", "created_at": email["at"], "received": email["at"], "expires_at": expires,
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
            if NOW - e["at"] <= WINDOW and fits(e)]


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
    if "done" in q:
        checks["knows what is done"] = not called_open(reply["text"], **q["done"])
    today = NOW.astimezone(USER_TIME).date()
    wrong_days = [f"wrong day: {d}" for d in other_days(reply["text"], q["only_days"], today)] if "only_days" in q else []
    failed = [*(name for name, ok in checks.items() if not ok), *wrong_days, *wrong_weekdays(reply["text"], today)]
    out = {"passed": not reply["error"] and not failed, "failed": failed}
    if q["kind"] == "list":
        out |= {"missing": [i for i in right if i not in shown], "wrong": [i for i in shown if i not in {*right, *may}]}
    if points:
        out["points_missing"] = [p[0] for p, ok in zip(points, said) if not ok]
    if q["kind"] == "count":
        out["expected"] = len(right)
    return out


def load_turns(emails: list[dict]) -> list[dict]:
    """The questions of the last full test with their replies. `about` has every email of the topic."""
    chat, questions = importlib.import_module("chat"), {q["id"]: q for q in load_questions()}
    turns = []
    for r in json.loads(FULL_TEST["everyday"].read_text(encoding="utf-8"))["questions"]:
        shown, rules = r["cards"] or r["cited"], [questions[r["id"]][k] for k in ("match", "may") if k in questions[r["id"]]]
        turns.append({"id": r["id"], "question": r["question"], "text": r["text"], "mode": r["mode"], "shown": shown,
                      "about": {*shown, *(i for rule in rules for i in matching(rule, emails))},
                      "quick": not chat.needs_agent(r["intent"])})
    return turns


def saved_turns(emails: list[dict]) -> list[dict]:
    """The ones that make sense before any other question."""
    follow_ups = {q["id"] for q in load_questions() if "before" in q}
    return [t for t in load_turns(emails) if t["id"] not in follow_ups]


def old_turns() -> tuple[list[dict], list[dict]]:
    """Which old questions to ask, and those that can come before them. All were right and took the quick path."""
    emails, questions = harness.load_emails(), {q["id"]: q for q in harness.load_questions()}
    threads = {e["id"]: e["thread"] for e in emails}
    turns = []
    for r in json.loads(FULL_TEST["old"].read_text(encoding="utf-8"))["questions"]:
        by_agent = r["facts_in_prompt"] and not any(r["facts_in_prompt"])
        if not r["passed"] or not r.get("reply") or by_agent:
            continue
        shown = r["reply"]["cited"] or [r["used"]]
        about = {threads[i] for i in (*shown, *questions[r["id"]]["relevant_ids"])}
        turns.append({"id": r["id"], "question": questions[r["id"]]["question"], "text": r["reply"]["text"], "mode": r["mode"],
                      "shown": shown, "about": {i for i, thread in threads.items() if thread in about}, "quick": True})
    follow_ups = [t for t in turns if "history" in questions[t["id"]]]
    others = [t for t in turns if "history" not in questions[t["id"]]]
    return follow_ups + random.Random("old").sample(others, OLD_QUESTIONS - len(follow_ups)), others


def other_topics(turn: dict, saved: list[dict], count: int) -> list[dict]:
    """`count` turns that share no email with this one, so that no earlier reply gives its answer away."""
    others = [t for t in saved if t["id"] != turn["id"] and not t["about"] & turn["about"]]
    return random.Random(turn["id"]).sample(others, count)


def as_chat(turns: list[dict]) -> tuple[list[dict], dict | None]:
    """The turns as the page sends them with the next question (useChat.ts): the messages, and the last list."""
    chat = importlib.import_module("chat")
    messages: list[dict] = []
    context = None
    listed: list[str] = []
    for t in turns:
        plain = re.sub(r"[^\S\n]+", " ", re.sub(r"\*\*(.+?)\*\*", r"\1", t["text"])).strip()
        messages += [{"role": "user", "content": t["question"]}, {"role": "assistant", "content": plain}]
        if t["quick"]:  # it shows no list, so "the second one" still counts in the one before
            listed, active = listed or t["shown"][:1], next(iter(t["shown"]), None)
        else:
            listed, active = t["shown"], t["shown"][0] if len(t["shown"]) == 1 else None
        context = chat._build_chat_context_dict(t["mode"], listed, active, harness.TOP_K, None)
    return messages, context


async def ask(db, q: dict, earlier: tuple[list[dict], dict | None] = ([], None)) -> dict:
    """Ask as the page does, and return what the user sees."""
    chat = importlib.import_module("chat")
    messages, context = list(earlier[0]), earlier[1]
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
async def mailbox(main, emails: list[dict] | None = None):
    """The database at NOW, with the mail and tasks the app would have saved by then. Another mailbox than this one has no tasks."""
    tasks = [] if emails else saved_tasks(load_emails())
    emails = emails or load_emails()
    db = AsyncMongoMockClient()["everyday_eval"]
    # Sorting new mail into labels would ask Claude too, and no question is about labels.
    with (mock.patch.object(email_scope, "datetime", _Clock),
          mock.patch.object(email_scope, "WINDOW", WINDOW),
          mock.patch.object(importlib.import_module("tasks"), "datetime", _Clock),
          mock.patch.object(importlib.import_module("mail_agent"), "datetime", _Clock),
          mock.patch.object(importlib.import_module("action_tools"), "datetime", _Clock),
          mock.patch.object(importlib.import_module("labels"), "_client", None)):
        fakes = await harness.ingest(main, db, emails, NOW)
        if tasks:
            await db["tasks"].insert_many(tasks)
        await db["gmail_accounts"].update_many({}, {"$set": {"tasks_on": True}})
        with harness.fake_google(main, fakes):
            yield db


def _mixed(before: list[dict], shown: list[str]) -> dict:
    """Which questions came first, and the emails of the reply that belong to them. A person has to look at those."""
    return {"earlier": [t["id"] for t in before], "from_earlier": [i for i in shown if any(i in t["about"] for t in before)]}


async def run_all(main, split: str | None = None, ask=ask, earlier: int = 0) -> list[dict]:
    emails = load_emails()
    limit = asyncio.Semaphore(AT_ONCE)
    saved = saved_turns(emails) if earlier else []
    turns = {t["id"]: t for t in load_turns(emails)} if earlier else {}

    async def run(db, q: dict) -> dict:
        before = other_topics(turns[q["id"]], saved, earlier) if earlier else []
        async with limit:
            reply = await (ask(db, q, as_chat(before)) if earlier else ask(db, q))
        return {**{k: q[k] for k in ("id", "split", "kind", "question")}, **score(q, reply, emails), **reply,
                **(_mixed(before, reply["cards"] or reply["cited"]) if earlier else {})}

    async with mailbox(main) as db:
        return await asyncio.gather(*(run(db, q) for q in load_questions() if split in (None, q["split"])))


async def run_old(main, earlier: int) -> list[dict]:
    """Old questions after `earlier` others, on their own mailbox and at their own time."""
    chosen, saved = old_turns()
    questions = {q["id"]: q for q in harness.load_questions()}
    emails = harness.load_emails()
    ages = {e["id"]: e["age_days"] for e in emails}
    db = AsyncMongoMockClient()["old_eval"]
    rows = []
    with harness.clock(harness.SEARCH_NOW), harness.mail_window(), mock.patch.object(importlib.import_module("labels"), "_client", None):
        fakes = await harness.ingest(main, db, emails, harness.SEARCH_NOW)
        for turn in chosen:
            before = other_topics(turn, saved, earlier)
            q = {**questions[turn["id"]], "earlier": as_chat(before)}
            r = await harness.run_question(main, db, q, ages, fakes, live=True, replies=True)
            reply = r.get("reply") or {"text": "", "cited": [], "cited_right_email": False}  # a list isn't an answer
            failed = [*([] if r["passed"] else [r["detail"]]), *([] if reply.get("cited_right_email", True) else ["right source"]),
                      *wrong_weekdays(reply["text"], harness.SEARCH_NOW.date())]
            rows.append({"id": q["id"], "split": q["split"], "kind": "old", "question": q["question"], "passed": not failed,
                         "failed": failed, "mode": r["mode"], "text": reply["text"], "cards": [], "cited": reply["cited"],
                         "error": r.get("error"), **_mixed(before, reply["cited"])})
    return rows


def conversations() -> dict[str, str]:
    """Which conversations each question is about, also the old ones."""
    emails, old_emails = load_emails(), harness.load_emails()
    return {**{q["id"]: runs.about(matching(q["match"], emails), emails) for q in load_questions() if "match" in q},
            **{q["id"]: runs.about(q["relevant_ids"], old_emails) for q in harness.load_questions()}}


async def run_tries(main, tries: int, split: str | None = None, ask=ask, earlier: int = 0) -> list[dict]:
    """Each question with all its tries, as in the result."""
    async def run() -> list[dict]:
        rows = await run_all(main, split, ask, earlier)
        return rows + (await run_old(main, earlier) if earlier and not split else [])

    return await runs.repeat(run, tries, ("id", "split", "kind", "question"), conversations())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    runs.add_options(parser, "everyday", MAX_COST)
    parser.add_argument("--split", choices=("dev", "heldout"), help="only this half of the questions")
    parser.add_argument("--agent", action="store_true", help="ask the agent, not the chat")
    parser.add_argument("--earlier", type=int, default=0, help="how many questions about other topics come first")
    args = parser.parse_args()
    if args.agent and args.earlier:
        parser.error("--earlier only works without --agent")

    start = harness.started()
    app = harness.import_main(live=True)
    agent, agent_search, mail_agent = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent"))
    claude = runs.saved_answers(agent._client, args, MAX_COST)
    agent._client = agent_search._client = mail_agent._client = claude
    questions = asyncio.run(run_tries(app, args.tries, args.split, ask_agent if args.agent else ask, args.earlier))

    for q in questions:
        why = runs.reasons(q)
        if mixed := {i for t in q["tries"] for i in t.get("from_earlier", [])}:
            why += f" [from an earlier topic: {', '.join(sorted(mixed))}]"
        print(f"{runs.mark(q)} {q['kind']:<9} {q['id']:<20} {q['tries'][0]['mode'] or '':<10} {why}")
    runs.save(args, start, claude, "everyday", RULES, "kind", questions)


if __name__ == "__main__":
    main()
