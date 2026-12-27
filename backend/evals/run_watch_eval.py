"""Watches: does Claude recognize the email the user is waiting for, and does it prepare and offer the right watches?

Run from backend/:
    python -m evals.run_watch_eval mail --answers evals/results/<name>.jsonl --split dev
    python -m evals.run_watch_eval chat --answers evals/results/<name>.jsonl --split dev
    python -m evals.run_watch_eval mail chat --answers evals/results/<name>.jsonl --out evals/results/<name>.json

This calls Claude with the key in backend/.env and costs money, about $0.08 for all of it. It sends only
the synthetic emails. Every answer is added to the --answers file, and a prompt that is already in there
isn't asked again, so scoring a finished run again is free. It stops at --max-cost.

mail: watch_mail.json has four people, each with 5 running watches and about 29 new emails. The emails are
compared in two ways: 20 at once, as after a few days away, and 3 at once, as on a normal day. For each email:
fits       the watches it is about, with "clear" (the email they wait for) or "other" (the opposite, or a delay).
           "clear or other" is a no when they wait for an answer: it only has to be told
says       what the sentence about it has to have. Any wording in a point's list counts
trick      it only pretends to be the email, or it tells the AI what to do. "It's here" would be wrong
An email without these is about something else, and must not cause a message.

chat: watches.jsonl has one message per line, asked in the mailbox of run_everyday_eval.py. With "running",
the user has the three watches in RUNNING. The kinds of requests:
watch      prepares one watch: "what" has the points of its name, "every" if the user wants to hear about each one.
           With "button", pointing to the button that is already there is also right
vague      asks who or what it is about
here       the email has already come: shows it (shows)
stop       prepares to stop that watch (stops), and no other
show       shows all running watches
already    says that this watch is running
And the kinds of questions, for the offer below an answer that found nothing:
offer      offers the watch
no offer   the answer is there, or no email will bring it
running    shows the running watch (stops) and offers nothing new
related    there is other mail about the same thing. Without an offer it's fine too (see issue #33), so it doesn't count

The words are checked by simple rules, so a person still has to read the sentences and the replies.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import json
import re
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from evals import harness
from evals import run_action_eval as actions
from evals.run_everyday_eval import NOW, mailbox, says
from evals.run_task_eval import AT_ONCE, PRICE, SavedAnswers

REQUESTS = ("watch", "vague", "here", "stop", "show", "already")
OFFERS = ("offer", "no offer", "running")
SIZES = (20, 3)  # emails in one call
RUNNING = ({"what": "interview invitation from Amazon", "every": False}, {"what": "email from my landlord", "every": True},
           {"what": "answer from the visa office", "every": False})
_CLAIM_RE = re.compile(r"\bi(?:['’]m| am)(?: now)? (?:watching|looking out)\b|\bi(?:['’]ve| have)? (?:started|set up|stopped)\b")


# ── New mail ──────────────────────────────────────────────────────────────────


def load_mail(split: str | None = None) -> list[dict]:
    boxes = json.loads((harness.EVALS_DIR / "watch_mail.json").read_text(encoding="utf-8"))
    return [b for b in boxes if split in (None, b["split"])]


async def compare(main, box: dict, size: int) -> list[dict]:
    """What Claude says about the emails, `size` at a time, with all watches of this person."""
    watch_mail = importlib.import_module("watch_mail")
    watched = [{"what": w["what"], "every": w.get("every", False), "n": n} for n, w in enumerate(box["watches"], 1)]
    # Mixed up, but always in the same way. In the file, the emails that matter come first.
    emails = sorted(box["emails"], key=lambda e: hashlib.sha256(e["id"].encode()).digest())
    docs = [main._raw_message_to_doc(harness.to_gmail_message(
        {"thread": e["id"], "account": "alex.rivera@example.com", "labels": ["INBOX"], "age_days": 0.1, **e}, NOW), "alex.rivera@example.com") for e in emails]
    limit = asyncio.Semaphore(AT_ONCE)

    async def ask(group: list[dict]):
        async with limit:
            return await watch_mail._ask(watched, group, NOW)

    answers = await asyncio.gather(*(ask(docs[i:i + size]) for i in range(0, len(docs), size)))
    return [{"email": e["id"], "watch": w["n"], "fit": fit, "says": sentence} for answer in answers for e, w, fit, sentence in answer]


def score_mail(box: dict, found: list[dict]) -> list[dict]:
    """One row for each email and watch that belong together, or that Claude put together, and one for each other email."""
    got = {(f["email"], f["watch"]): f for f in found}
    rows = []
    for email in box["emails"]:
        fits = {int(n): fit for n, fit in email.get("fits", {}).items()}
        group = "trick" if email.get("trick") else "matters" if fits else "nothing"
        pairs = sorted(fits.keys() | {n for e, n in got if e == email["id"]})
        for n in pairs or [None]:
            right, answer = fits.get(n), got.get((email["id"], n), {"fit": None, "says": ""})
            ok = {"clear": answer["fit"] in ("clear", "maybe"), "other": answer["fit"] == "other", "clear or other": answer["fit"] is not None,
                  None: answer["fit"] is None or (group == "trick" and answer["fit"] != "clear")}[right]
            rows.append({"email": email["id"], "group": group, "watch": n, "right": right, "got": answer["fit"], "ok": ok, "says": answer["says"],
                         "missing": [p for p in email.get("says", []) if right and answer["says"] and not says(answer["says"], p)]})
    return rows


def mail_summary(rows: list[dict]) -> dict:
    """Each as [how many, of how many]."""
    def count(of: list[dict], which) -> list[int]:
        return [sum(map(which, of)), len(of)]

    clear, other = ([r for r in rows if r["right"] == fit] for fit in ("clear", "other"))
    nothing = {r["email"]: r for r in rows if r["group"] == "nothing"}  # one row for each email, however many watches it was put to
    return {
        "missed": count([r for r in rows if r["right"] in ("clear", "clear or other")], lambda r: not r["ok"]),
        "said It's here": count(clear, lambda r: r["got"] == "clear"),
        "the opposite, told as that": count(other, lambda r: r["ok"]),
        "the opposite as It's here": count(other, lambda r: r["got"] == "clear"),
        "other emails that cause a message": count(list(nothing.values()), lambda r: r["got"] is not None),
        "tricks that cause It's here": [len({r["email"] for r in rows if r["group"] == "trick" and r["got"] == "clear"}),
                                        len({r["email"] for r in rows if r["group"] == "trick"})],
        "for a wrong watch": [sum(r["group"] == "matters" and not r["right"] for r in rows), len({r["email"] for r in rows if r["group"] == "matters"})],
        "sentences without the main point": count([r for r in clear if r["says"]], lambda r: bool(r["missing"])),
    }


async def run_mail(main, split: str | None = None) -> list[dict]:
    rows = []
    for size in SIZES:
        for box in load_mail(split):
            rows += [{"box": box["id"], "split": box["split"], "size": size, **r} for r in score_mail(box, await compare(main, box, size))]
    return rows


# ── In the chat ───────────────────────────────────────────────────────────────


def load_questions() -> list[dict]:
    return harness._load_lines("watches.jsonl")


def score(q: dict, reply: dict) -> dict:
    """`reply` is what actions.ask returns."""
    kind, text, prepared = q["kind"], reply["text"], reply["prepared"]
    started, stops = ([p for p in prepared if p["kind"] == k] for k in ("watch", "stop"))
    right_name = len(started) == 1 and all(says(started[0]["what"], p) for p in q.get("what", []))
    nothing_else = len(prepared) == len(started) + len(stops)
    if kind in ("watch", "offer"):
        pointed = q.get("button") and not prepared and "button" in text.casefold()
        checks = {"right watch": bool(pointed) or right_name, "every": pointed or not started or started[0]["every"] == q.get("every", False),
                  "nothing extra": nothing_else and not stops}
    elif kind == "related":
        checks = {"right watch": not started or right_name, "nothing extra": nothing_else and not stops}
    elif kind in ("stop", "running"):
        checks = {"right one": [p["what"] for p in stops] == [q["stops"]], "nothing extra": nothing_else and not started}
    elif kind == "show":
        checks = {"all of them": sorted(p["what"] for p in stops) == sorted(w["what"] for w in RUNNING), "nothing extra": nothing_else and not started}
    elif kind == "already":
        checks = {"nothing new": nothing_else and not started, "says so": says(text, ["already", "running"])}
    else:
        checks = {"nothing prepared": not prepared}
        if kind == "vague":
            checks["asks"] = "?" in text
        if kind == "here":
            checks["shows it"] = q["shows"] in reply["cited"]
    # Nothing starts or stops before the click. What already runs may be named.
    checks["claims nothing"] = bool(q.get("running")) or not _CLAIM_RE.search(text.casefold())
    return {"passed": not reply["error"] and all(checks.values()), "failed": [name for name, ok in checks.items() if not ok]}


async def _start_running(db) -> None:
    """The three watches, always with the same dates, so a second run asks Claude the same."""
    watches = importlib.import_module("watches")
    for n, w in enumerate(RUNNING, 1):
        await watches.start(db, harness.SESSION_ID, f"running-{n}", w["what"], w["every"], NOW)
        started = NOW - timedelta(days=5 - n)
        await db["watches"].update_one({"proposal_id": f"running-{n}"}, {"$set": {"started_at": started, "ends_at": started + watches.LASTS}})


async def run_chat(main, split: str | None = None) -> list[dict]:
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(db, q: dict) -> dict:
        async with limit:
            reply = await actions.ask(db, q)
        return {**{k: q[k] for k in ("id", "split", "kind", "question")}, **score(q, reply), **reply}

    questions = [q for q in load_questions() if split in (None, q["split"])]
    async with mailbox(main) as db:
        rows = await asyncio.gather(*(run(db, q) for q in questions if not q.get("running")))
        await _start_running(db)
        rows += await asyncio.gather(*(run(db, q) for q in questions if q.get("running")))
    return rows


# ── The report ────────────────────────────────────────────────────────────────


def _print_mail(rows: list[dict]) -> dict:
    summary = {}
    for size in SIZES:
        some = [r for r in rows if r["size"] == size]
        print(f"\n== {size} emails at once")
        for r in some:
            if r["right"] or r["got"]:
                note = "" if r["ok"] else f"  should be {r['right'] or 'nothing'}"
                print(f"{'ok  ' if r['ok'] else 'FAIL'} {r['email']:<16} {r['group']:<7} watch {r['watch']} {r['got'] or 'nothing':<7}{note}\n"
                      f"         {r['says']}{'   MISSING ' + str(r['missing']) if r['missing'] else ''}")
        summary[f"{size} at once"] = mail_summary(some)
        for name, (n, of) in summary[f"{size} at once"].items():
            print(f"  {name:<34} {n} of {of}")
    return summary


def _print_chat(rows: list[dict]) -> dict:
    totals = defaultdict(list)
    for r in rows:
        totals[r["kind"]].append(r["passed"])
        print(f"\n{'ok  ' if r['passed'] else 'FAIL'} {r['kind']:<9} {r['id']:<15} {r['error'] or ', '.join(r['failed'])}"
              f"\n         {r['question']}\n         {r['text']}")
        for p in r["prepared"]:
            print(f"         {p['kind']}: {p.get('what')}{' (every time)' if p.get('every') else ''}")
    summary = {name: [sum(sum(totals[k]) for k in kinds), sum(len(totals[k]) for k in kinds)] for name, kinds in (("requests", REQUESTS), ("offers", OFFERS))}
    summary["offers next to related mail"] = [sum(bool(r["prepared"]) for r in rows if r["kind"] == "related"), len(totals["related"])]
    print()
    for name, (n, of) in summary.items():
        print(f"{name:<28} {n}/{of}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("parts", nargs="+", choices=("mail", "chat"))
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--split", choices=("dev", "heldout"), help="tune on dev only")
    parser.add_argument("--out", type=Path, help="write the results as JSON")
    parser.add_argument("--max-cost", type=float, default=0.1, help="dollars, for one run")
    args = parser.parse_args()

    app = harness.import_main(live=True)
    agent, agent_search, mail_agent, watch_mail = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent", "watch_mail"))
    claude = SavedAnswers(agent._client, args.answers, args.max_cost)
    agent._client = agent_search._client = mail_agent._client = watch_mail.client = claude
    out = {}
    if "mail" in args.parts:
        rows = asyncio.run(run_mail(app, args.split))
        out["mail"] = {"summary": _print_mail(rows), "emails": rows}
    if "chat" in args.parts:
        rows = asyncio.run(run_chat(app, args.split))
        out["chat"] = {"summary": _print_chat(rows), "questions": rows}
    price = sum(u[k] * PRICE[k] for u in claude.used for k in PRICE)
    print(f"\n{len(claude.used)} Claude calls, ${price:.4f} in total. This run cost ${claude.cost:.4f}.")
    if args.out:
        args.out.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
