"""The hard questions: made from Sherlock's real mistakes, with made-up people and emails.

Run from backend/:
    python -m evals.hard                              show how many there are, and what is wrong with them
    python -m evals.hard approve                      the owner reads each new one, and says if its right answer is right
    python -m evals.hard known hard-moved-dentist     a change was made because of this held-back question

run_hard_eval.py asks them. Nothing in them may come from real mail: no name, address, or sentence (docs/adr/0002).

hard_emails.json   their own mailbox, in the format of everyday_emails.json. It is read at the same time, by the same user.
hard.jsonl         one question per line:
id, mistake        `mistake` is its kind, by the name it has in the review
half               known or held back. Each kind of mistake is in both halves, with different people and emails
kind, question, before, match, may, points, need, never, only_days, done
                   as in everyday.jsonl, see run_everyday_eval.py. It is scored in the same way
emails             the ids of the emails that one needs to check the answer
answer             the right answer in plain words, for the owner
right, wrong       two replies: `text`, and in `shown` the emails under it. The rules have to pass the first and notice the
                   mistake in the second
The programs add:
tried, same        in how many of 3 tries Sherlock made the same mistake
approved           the owner said yes. `tried` and this name the version of the question they are for, so after a change of
                   the question, its answer, or its emails, both are needed again
comment            what the owner said is wrong with it
moved              where it is now, if not in its half: known, or regular after two releases in a row without a mistake

A question counts only if the owner approved it, and Sherlock made the same mistake in at least 1 of 3 tries.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta

import email_scope

from evals import harness
from evals import run_everyday_eval as everyday
from evals.review import said_yes

QUESTIONS, EMAILS = harness.EVALS_DIR / "hard.jsonl", harness.EVALS_DIR / "hard_emails.json"
KNOWN, HELD_BACK, REGULAR = "known", "held back", "regular"
FIELDS = {"id", "mistake", "half", "kind", "question", "emails", "answer", "right", "wrong"}
OPTIONAL = {"before", "match", "may", "points", "need", "never", "only_days", "done", "tried", "same", "approved", "comment", "moved"}


def load() -> list[dict]:
    return harness._load_lines(QUESTIONS) if QUESTIONS.exists() else []


def save(questions: list[dict]) -> None:
    QUESTIONS.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions), encoding="utf-8", newline="\n")


def load_emails() -> list[dict]:
    emails = json.loads(EMAILS.read_text(encoding="utf-8")) if EMAILS.exists() else []
    for e in emails:
        e["at"] = datetime.fromisoformat(e["sent"])
        e["age_days"] = (everyday.NOW - e["at"]) / timedelta(days=1)
    return emails


# ── Which ones count ──────────────────────────────────────────────────────────


def now_in(q: dict) -> str:
    return q.get("moved", q["half"])


def version(q: dict, emails: list[dict]) -> str:
    """Of what the owner approves. The rules for the score can change without them."""
    about = [{k: v for k, v in e.items() if k not in ("at", "age_days")} for e in emails if e["id"] in q["emails"]]
    return hashlib.sha256(json.dumps([q.get("before"), q["question"], q["answer"], about], sort_keys=True).encode()).hexdigest()[:12]


def is_tried(q: dict, emails: list[dict]) -> bool:
    return q.get("tried") == version(q, emails)


def fails(q: dict, emails: list[dict]) -> bool:
    """Did Sherlock make the same mistake with it?"""
    return is_tried(q, emails) and q["same"] >= 1


def counts(q: dict, emails: list[dict]) -> bool:
    return fails(q, emails) and q.get("approved") == version(q, emails)


def left_out(questions: list[dict], emails: list[dict], asked: list[dict]) -> str:
    """Which questions a run doesn't ask, for its report."""
    ids, why = {q["id"] for q in asked}, Counter()
    for q in questions:
        if q["id"] not in ids:
            why["not tried yet" if not is_tried(q, emails) else "without the mistake" if not fails(q, emails) else
                "not approved" if not counts(q, emails) else "held back until a release"] += 1
    return f"Left out: {', '.join(f'{n} {reason}' for reason, n in why.items()) or 'none'}"


def as_reply(q: dict, example: dict) -> dict:
    """An example as the reply that score() gets."""
    is_list = q["kind"] == "list"
    return {"text": example["text"], "cards": example["shown"] if is_list else [], "cited": [] if is_list else example["shown"], "error": None}


def same_mistake(q: dict, tries: list[dict], emails: list[dict]) -> int:
    """In how many tries the reply failed for a reason that the real mistake fails for too."""
    reasons = set(everyday.score(q, as_reply(q, q["wrong"]), emails)["failed"])
    return sum(bool(reasons & set(t["failed"])) for t in tries)


# ── What can be checked without a person ──────────────────────────────────────


def _people(q: dict, by_id: dict[str, dict]) -> set[str]:
    addresses = [a.casefold() for i in q["emails"] for a in re.findall(r"[\w.+-]+@[\w.-]+", f"{by_id[i]['from']} {by_id[i].get('to', '')}")]
    return set(addresses) - {e["account"] for e in by_id.values()}


def problems(questions: list[dict], emails: list[dict]) -> list[str]:
    """What is wrong with the questions or their emails. The tests want none."""
    by_id, found = {e["id"]: e for e in emails}, []
    for kind, ids in (("email", [e["id"] for e in emails]), ("question", [q["id"] for q in questions])):
        found += [f"{i}: two {kind}s have this id" for i, n in Counter(ids).items() if n > 1]
    for name, text in ((x["id"], json.dumps(x, ensure_ascii=False, default=str)) for x in (*emails, *questions)):
        for site in re.findall(r"@([\w.-]+)|https?://([\w.-]+)|\bwww\.([\w.-]+)", text):
            if not re.search(r"(^|\.)example(\.com|\.net|\.org)?$", "".join(site).rstrip(".")):
                found.append(f"{name}: {''.join(site)} could be a real address")
    found += [f"{e['id']}: outside the {email_scope.WINDOW.days} days" for e in emails if not timedelta(0) <= everyday.NOW - e["at"] <= email_scope.WINDOW]

    whole = []
    for q in questions:
        about = q["emails"] if "emails" in q else []
        if missing := FIELDS - q.keys():
            found.append(f"{q['id']}: has no {', '.join(sorted(missing))}")
        elif unknown := q.keys() - FIELDS - OPTIONAL:
            found.append(f"{q['id']}: unknown field {', '.join(sorted(unknown))}")
        elif q["half"] not in (KNOWN, HELD_BACK) or q["kind"] not in everyday.KINDS:
            found.append(f"{q['id']}: unknown half or kind")
        elif not about or not set(about) <= by_id.keys():
            found.append(f"{q['id']}: names no email, or one that doesn't exist")
        else:
            whole.append(q)
    for q in whole:
        matched = everyday.matching(q["match"], emails) if "match" in q else []
        if q["kind"] != "to do" and bool(matched) != (q["kind"] != "nothing"):
            found.append(f"{q['id']}: no email matches, or one does although it shouldn't")
        if not set(matched) <= set(q["emails"]):
            found.append(f"{q['id']}: `emails` leaves out {', '.join(sorted(set(matched) - set(q['emails'])))}")
        text = " ".join(f"{e['subject']} {e.get('text') or e.get('html')} {e['at'].astimezone(everyday.USER_TIME):%A %B %d}" for e in (by_id[i] for i in q["emails"]))
        found += [f"{q['id']}: no email says {' or '.join(p)}" for p in q.get("points", []) if not everyday.says(f"{len(matched)} {text}", p)]
        if why := everyday.score(q, as_reply(q, q["right"]), emails)["failed"]:
            found.append(f"{q['id']}: the right reply fails: {', '.join(why)}")
        if everyday.score(q, as_reply(q, q["wrong"]), emails)["passed"]:
            found.append(f"{q['id']}: the mistake isn't noticed")
    known, held_back = ([q for q in whole if q["half"] == half] for half in (KNOWN, HELD_BACK))
    for a in known:
        for b in held_back:
            threads = {by_id[i]["thread"] for i in a["emails"]} & {by_id[i]["thread"] for i in b["emails"]}
            if threads or _people(a, by_id) & _people(b, by_id):
                found.append(f"{a['id']} and {b['id']}: in different halves, but with the same people or emails")
    return found


def in_one_half(questions: list[dict]) -> list[str]:
    """The kinds of mistakes that are missing in one of the halves."""
    known, held_back = ({q["mistake"] for q in questions if q["half"] == half} for half in (KNOWN, HELD_BACK))
    return sorted(known ^ held_back)


# ── The owner's part ──────────────────────────────────────────────────────────


def shown_to_owner(q: dict, emails: list[dict]) -> str:
    lines = [f"\n{'=' * 80}", f"{q['id']}  (kind of mistake: {q['mistake']})", ""]
    for e in sorted((e for e in emails if e["id"] in q["emails"]), key=lambda e: e["at"]):
        body = (e.get("text") or e.get("html") or "").replace("\n", "\n    ")
        lines += [f"  {e['at'].astimezone(everyday.USER_TIME):%A, %B %d, %I:%M %p}, from {e['from']}: {e['subject']}", f"    {body}", ""]
    if "before" in q:
        lines.append(f"Asked before:  {q['before']}")
    return "\n".join([*lines, f"Question:      {q['question']}", f"Right answer:  {q['answer']}", f"The mistake:   {q['wrong']['text']}"])


def approve() -> None:
    questions, emails = load(), load_emails()
    waiting = [q for q in questions if fails(q, emails) and not counts(q, emails)]
    now = everyday.NOW.astimezone(everyday.USER_TIME)
    print(f"{len(waiting)} questions wait for you. For all of them, it is {now:%A, %B %d, %Y, %I:%M %p}.")
    for q in waiting:
        print(shown_to_owner(q, emails))
        if said_yes("Is this right answer right, and the only one?"):
            q["approved"] = version(q, emails)
            q.pop("comment", None)
        else:
            q["comment"] = input("What is wrong with it? ").strip()
        save(questions)


def mark_known(question_id: str) -> None:
    questions = load()
    q = next((q for q in questions if q["id"] == question_id), None)
    if not q or now_in(q) != HELD_BACK:
        raise SystemExit(f"There is no held-back question {question_id}.")
    q["moved"] = KNOWN
    save(questions)
    print(f"{question_id} is no longer held back.")


def show() -> None:
    questions, emails = load(), load_emails()
    for name in (KNOWN, HELD_BACK, REGULAR):
        some = [q for q in questions if now_in(q) == name]
        kinds = Counter(q["mistake"] for q in some)
        print(f"{name:<10} {len(some)} questions, {sum(counts(q, emails) for q in some)} count. {', '.join(f'{k} {n}' for k, n in kinds.items())}")
    print(left_out(questions, emails, [q for q in questions if counts(q, emails)]))
    if one_half := in_one_half(questions):
        print(f"Only in one half: {', '.join(one_half)}")
    for problem in problems(questions, emails):
        print(f"Problem: {problem}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("approve", help="read the new questions, and say if their right answers are right")
    commands.add_parser("known", help="a held-back question is no longer held back").add_argument("question")
    args = parser.parse_args()
    if args.command == "approve":
        approve()
    elif args.command == "known":
        mark_known(args.question)
    else:
        show()


if __name__ == "__main__":
    main()
