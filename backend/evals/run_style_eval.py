"""The style note: does Claude describe how someone writes, and do drafts with the note sound like them?

Run from backend/:
    python -m evals.run_style_eval --answers evals/results/style.jsonl --before evals/results/actions.jsonl --split dev
    python -m evals.run_style_eval --answers ... --before ... --pairs evals/results/style-pairs.md

This calls Claude with the key in backend/.env and costs money, about $0.03 for all of it. It sends only
made-up emails. Every answer is added to the --answers file and used again if everything sent is the same,
also the model, so a second run is free. It stops at --max-cost. The result is written to evals/results/style.json.

style_emails.json has two people. For each: 30 emails they sent, the habits that the note has to name (any
wording in a list counts), and the words it must never have (names, topics, and contact details from the
emails). An email with "skip" is one that the app must not learn from. The first person is the user of
the made-up mailbox. The second one is held back, and only shows that the note works for someone else.

The app learns the note with its own code. Then the 7 draft questions of actions.jsonl run with the first
person's note, and are scored as in run_action_eval.py. The drafts without a note are those of the last
run of that test (--before). They cost nothing, because without a note the app asks exactly the same. If
the model or the instructions have changed since then, run that test first.

--pairs writes both drafts for each question without saying which is which. A person picks the one that
sounds like the sent emails. The answers are in the result, under "with_note".
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from evals import harness
from evals import run_action_eval as actions
from evals.run_everyday_eval import mailbox, says
from evals.run_task_eval import AT_ONCE, SavedAnswers

SAMPLES = ("Re: climbing on sunday", "Meeting next week", "Contract")  # one for each kind of person


def load_people(split: str | None = None) -> list[dict]:
    people = json.loads((harness.EVALS_DIR / "style_emails.json").read_text(encoding="utf-8"))
    return [p for p in people if split in (None, p["split"])]


def draft_questions(split: str | None = None) -> list[dict]:
    return [q for q in actions.load_questions() if q["kind"] == "draft" and split in (None, q["split"])]


def sent_mail(person: dict) -> harness.FakeGmail:
    now = datetime.now(UTC)
    return harness.FakeGmail([harness.to_gmail_message(
        {"id": f"sent-{i}", "thread": f"sent-{i}", "account": person["address"], "labels": ["SENT"],
         "from": f"{person['name']} <{person['address']}>", **e}, now) for i, e in enumerate(person["emails"])])


async def learn(main, person: dict) -> str | None:
    """The note that the app writes when this person clicks "Learn from my sent emails"."""
    style = importlib.import_module("style")
    with harness.fake_google(main, {person["address"]: sent_mail(person)}):
        return await style.learn(await style.sent_emails(None, {"email": person["address"]}))


def check_note(person: dict, note: str | None) -> dict:
    """The habits it doesn't name, and the words it must not have."""
    text = (note or "").casefold()
    return {"missing": [name for name, wordings in person["habits"].items() if not says(text, wordings)],
            "leaked": [word for word in person["never"] if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text)]}


async def write_drafts(main, note: str | None, split: str | None = None) -> list[dict]:
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(db, q: dict) -> dict:
        async with limit:
            reply = await actions.ask(db, q)
        draft = next((p["text"] for p in reply["prepared"] if p["kind"] == "draft"), None)
        return {"id": q["id"], "question": q["question"], **actions.score(q, reply), "text": reply["text"], "draft": draft}

    async with mailbox(main) as db:
        if note:
            await db["gmail_accounts"].update_many({}, {"$set": {"style_note": note}})
        return await asyncio.gather(*(run(db, q) for q in draft_questions(split)))


def with_note(question_id: str) -> str:
    """Which draft of a pair has the note, A or B. Always the same one for a question, but in no visible order."""
    return "AB"[hashlib.sha256(f"style {question_id}".encode()).digest()[0] % 2]


def pairs(person: dict, before: list[dict], after: list[dict]) -> str:
    """Both drafts for each question, for someone who doesn't know which is which."""
    def quoted(text: str | None) -> str:
        return "\n".join(f"> {line}".rstrip() for line in (text or "(no draft)").strip().split("\n"))

    samples = [e["text"].split("\n\nOn ")[0].split("\n\n-- ")[0] for s in SAMPLES for e in person["emails"] if e["subject"] == s]
    out = [f"# Which draft did {person['name']} write?", "", f"This is how {person['name'].split()[0]} writes to a friend, a professor, and a company:", ""]
    out += ["\n\n---\n\n".join(map(quoted, samples)), "", "For each pair, pick the draft that sounds more like these."]
    for i, (old, new) in enumerate(zip(before, after, strict=True), 1):
        first, second = (new, old) if with_note(new["id"]) == "A" else (old, new)
        out += ["", f"## {i}. {new['question']}", "", "**A**", "", quoted(first["draft"]), "", "**B**", "", quoted(second["draft"])]
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--before", required=True, type=Path, help="the answers of the last run of run_action_eval.py")
    parser.add_argument("--split", choices=("dev", "heldout"), help="tune on dev only")
    parser.add_argument("--out", type=Path, default=harness.RESULTS / "style.json", help="where the notes, the drafts, and the score are written")
    parser.add_argument("--pairs", type=Path, help="write the drafts for a person to compare, as Markdown")
    parser.add_argument("--max-cost", type=float, default=0.04, help="dollars, for one run")
    args = parser.parse_args()

    start = harness.started()
    app = harness.import_main(live=True)
    modules = [importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent", "style")]
    real = modules[0]._client

    def use(answers: Path, max_cost: float) -> SavedAnswers:
        claude = SavedAnswers(real, answers, max_cost)
        for module in modules:
            module._client = claude
        return claude

    use(args.before, 0)  # stops if the app asks anything else than before
    before = asyncio.run(write_drafts(app, None, args.split))
    claude = use(args.answers, args.max_cost)
    notes = {}
    # The drafts are always for the first person. The second one is only there when everything runs.
    for person in load_people(None if args.split is None else "dev"):
        note = asyncio.run(learn(app, person))
        notes[person["id"]] = {"note": note, **check_note(person, note)}
        print(f"\n{person['name']}, {len(note or '')} characters\n{note}\n  missing: {notes[person['id']]['missing']}\n  leaked: {notes[person['id']]['leaked']}")
    alex = load_people("dev")[0]
    after = asyncio.run(write_drafts(app, notes[alex["id"]]["note"], args.split))
    for old, new in zip(before, after, strict=True):
        print(f"\n{'ok  ' if new['passed'] else 'FAIL'} {new['id']:<18} {', '.join(new['failed'])}   (without a note: {', '.join(old['failed']) or 'ok'})\n{new['draft']}\n  Sherlock: {new['text']}")
    print(f"\nRight with a note: {sum(r['passed'] for r in after)}/{len(after)}, without: {sum(r['passed'] for r in before)}/{len(before)}")
    print(f"{len(claude.used)} Claude calls, ${claude.price:.4f} in total. This run cost ${claude.cost:.4f}.")
    rows = [{**new, "with_note": with_note(new["id"]), "without": old} for old, new in zip(before, after, strict=True)]
    harness.save_result(args.out, start, vars(args), claude, notes=notes, drafts=rows)
    if args.pairs:
        args.pairs.write_text(pairs(alex, before, after), encoding="utf-8")


if __name__ == "__main__":
    main()
