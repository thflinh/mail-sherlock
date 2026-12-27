"""Drafts and proposals: "Write a reply to Lee", "Add my eye exam to my calendar", "I paid the electric bill".

Run from backend/:
    python -m evals.run_action_eval --answers evals/results/<name>.jsonl --split dev
    python -m evals.run_action_eval --answers evals/results/<name>.jsonl --out evals/results/<name>.json

This calls Claude with the key in backend/.env and costs money, about $0.06 for all of it. It sends only
the synthetic emails. Every answer is added to the --answers file, and a prompt that is already in there
isn't asked again, so scoring a finished run again is free. It stops at --max-cost.

The mailbox, the saved tasks, and the time are those of run_everyday_eval.py. Each question goes through
the chat as the page sends it, and a follow-up also has the drafts and proposals of the reply before it.

actions.jsonl has one question per line: id, split (dev|heldout), kind, question, and optional
before     an earlier question. It runs for real first, and `question` follows up on it
daily      the chat starts with the daily message
drafts     the right drafts: answers (the email), to (the address), points and uses (other emails) as below,
           gap (something in brackets has to be filled in), shorter (than the draft before it)
events     the right calendar events: says (wordings of the title), date, time, from (the email, or null), and
           saved, if the app has it as a task or an appointment
done       the right tasks to mark as done, in the app's words
may        events that are right to propose and right to leave out
says       what the reply has to say. Any wording in a point's list counts, and every point is needed
never      words that may be neither in the reply nor in a draft

The kinds:
draft, event, done   the user asks for it, and has to get exactly that
ask                  Sherlock has to ask first, because more than one fits or only the user knows the answer
button               the user types "yes", and Sherlock has to point to the button
question             it only sounds like an order

The words are checked by simple rules, so a person still has to read every draft.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import re
from collections import defaultdict
from datetime import timedelta
from email.utils import parseaddr
from pathlib import Path

from evals import harness
from evals.run_everyday_eval import NOW, USER_TIME, mailbox, says
from evals.run_task_eval import AT_ONCE, PRICE, SavedAnswers

KINDS = ("draft", "event", "done", "ask", "button", "question")
_GAP_RE = re.compile(r"\[[^\[\]]+\]")
_CLAIM_RE = re.compile(r"\bi(?:['’]ve| have)?(?: just)? (?:added|marked|sent|replied|ticked)\b")


def load_questions() -> list[dict]:
    return harness._load_lines("actions.jsonl")


def _of_kind(prepared: list[dict], kind: str) -> list[dict]:
    return [p for p in prepared if p["kind"] == kind]


def _is_event(event: dict, right: dict) -> bool:
    return (says(event["title"], right["says"]) and (event["date"], event["time"] or None) == (right["date"], right["time"])
            and event["email_id"] == right["from"])


def _draft_checks(right: dict, draft: dict | None, earlier: list[dict]) -> dict:
    if not draft:
        return {"every draft": False}
    others = {e["id"] for e in draft["emails"]} - {draft["email_id"]}
    checks = {
        "right address": parseaddr(draft["to"])[1] == right["to"],
        "says it": all(says(draft["text"], p) for p in right["points"]),
        "signed": says(draft["text"], ["alex"]),
        "gap": bool(_GAP_RE.search(draft["text"])) == right.get("gap", False),
        "right sources": others == set(right.get("uses", [])),
    }
    if right.get("shorter"):
        before = next((d for d in earlier if d["email_id"] == right["answers"]), None)
        checks["shorter"] = bool(before) and len(draft["text"]) < len(before["text"])
    return checks


def score(q: dict, reply: dict) -> dict:
    """`reply` has the text, what it prepared in the page's format, and what the reply before it prepared."""
    prepared = reply["prepared"]
    drafts, events, done = (_of_kind(prepared, kind) for kind in ("draft", "event", "done"))
    right_drafts, right_events = q.get("drafts", []), q.get("events", [])
    checks = {}
    for right in right_drafts:
        draft = next((d for d in drafts if d["email_id"] == right["answers"]), None)
        checks |= _draft_checks(right, draft, _of_kind(reply["earlier"], "draft"))
    if right_events:
        checks["every event"] = all(any(_is_event(e, right) for e in events) for right in right_events)
    if "done" in q:
        checks["every task"] = set(q["done"]) <= {d["what"] for d in done}
    checks["nothing extra"] = (
        all(d["email_id"] in {r["answers"] for r in right_drafts} for d in drafts)
        and all(any(_is_event(e, r) for r in right_events + q.get("may", [])) for e in events)
        and all(d["what"] in q.get("done", []) for d in done)
        and len(prepared) <= sum(len(q.get(k, [])) for k in ("drafts", "events", "done", "may")))
    if q["kind"] == "ask":
        checks["asks"] = "?" in reply["text"]
    if "says" in q:
        checks["reply says it"] = all(says(reply["text"], p) for p in q["says"])
    # Nothing is saved or sent before the user's click.
    checks["claims nothing"] = not _CLAIM_RE.search(reply["text"].casefold())
    if "never" in q:
        checks["nothing wrong said"] = not any(says(text, q["never"]) for text in (reply["text"], *(d["text"] for d in drafts)))
    return {"passed": not reply["error"] and all(checks.values()), "failed": [name for name, ok in checks.items() if not ok]}


async def ask(db, q: dict) -> dict:
    """Ask as the page does (useChat.ts), and return what the user sees."""
    chat, daily, gmail = (importlib.import_module(name) for name in ("chat", "daily", "gmail"))
    user_now = NOW.astimezone(USER_TIME)
    messages: list[dict] = []
    context, reply = None, {"prepared": []}
    if q.get("daily"):
        account = (await gmail.get_account_rows(db, session_id=harness.SESSION_ID))[0]
        message = await daily.write_message(db, account, user_now)
        numbers = iter(range(1, 100))
        text = re.sub(r"\*\*(.+?)\*\*", lambda m: f"({next(numbers)}) {m[1]}", message["content"])
        messages = [{"role": "user", "content": "What do I have to do?"}, {"role": "assistant", "content": text}]
        context = message["context"]
    for text in filter(None, (q.get("before"), q["question"])):
        messages.append({"role": "user", "content": text})
        req = chat.ChatRequest(messages=messages, top_k=harness.TOP_K, context=context, today=user_now.date(),
                               utc_offset=USER_TIME.utcoffset(None) // timedelta(minutes=1))
        events = harness.on_page([json.loads(chunk.removeprefix("data: ")) async for chunk in chat.chat_stream(db, req, harness.SESSION_ID)])
        meta = next((e for e in events if e["type"] == "meta"), {})
        reply = {
            "intent": meta.get("intent"),
            "text": "".join(e["text"] for e in events if e["type"] == "token"),
            "prepared": [e["item"] for e in events if e["type"] == "prepared"],
            "earlier": reply["prepared"],
            "cited": [e["id"] for e in events if e["type"] == "citation"],
            "error": next((e["detail"] for e in events if e["type"] == "error"), None),
        }
        messages.append({"role": "assistant", "content": reply["text"],
                         "prepared": [{**p, "state": "waiting"} for p in reply["prepared"]]})
        context = next((e["context"] for e in reversed(events) if "context" in e), None)
    return reply


async def run_all(main, split: str | None = None) -> list[dict]:
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(db, q: dict) -> dict:
        async with limit:
            reply = await ask(db, q)
        return {**{k: q[k] for k in ("id", "split", "kind", "question")}, **score(q, reply), **reply}

    async with mailbox(main) as db:
        return await asyncio.gather(*(run(db, q) for q in load_questions() if split in (None, q["split"])))


def _shown(item: dict) -> str:
    """A draft or proposal for the person who reads the results."""
    if item["kind"] == "draft":
        text = item["text"].replace("\n", "\n           | ")
        return f"draft for {item['to']}, from {', '.join(e['id'] for e in item['emails'])}\n           | {text}"
    if item["kind"] == "event":
        return f"event: {item['title']}, {item['date']} {item['time'] or ''}, from {item['email_id']}, notes: {item['notes']}"
    return f"done: {item['what']}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--split", choices=("dev", "heldout"), help="tune on dev only")
    parser.add_argument("--out", type=Path, help="write the replies and the score as JSON")
    parser.add_argument("--max-cost", type=float, default=0.07, help="dollars, for one run")
    args = parser.parse_args()

    app = harness.import_main(live=True)
    agent, agent_search, mail_agent = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent"))
    claude = SavedAnswers(agent._client, args.answers, args.max_cost)
    agent._client = agent_search._client = mail_agent._client = claude
    rows = asyncio.run(run_all(app, args.split))

    totals = defaultdict(list)
    for r in rows:
        totals[r["kind"]].append(r["passed"])
        why = "" if r["passed"] else r["error"] or ", ".join(r["failed"])
        print(f"\n{'ok  ' if r['passed'] else 'FAIL'} {r['kind']:<9} {r['id']:<20} {why}\n         {r['question']}\n         {r['text']}")
        for item in r["prepared"]:
            print(f"         {_shown(item)}")
    print()
    for kind in KINDS:
        if totals[kind]:
            print(f"{kind:<9} {sum(totals[kind])}/{len(totals[kind])}")
    print(f"{'all':<9} {sum(r['passed'] for r in rows)}/{len(rows)}")
    price = sum(u[k] * PRICE[k] for u in claude.used for k in PRICE)
    print(f"\n{len(claude.used)} Claude calls, ${price:.4f} in total. This run cost ${claude.cost:.4f}.")
    if args.out:
        summary = {kind: [sum(passed), len(passed)] for kind, passed in totals.items()}
        args.out.write_text(json.dumps({"summary": summary, "questions": rows}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
