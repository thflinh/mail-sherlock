"""The hard questions: how many of the mistakes that Sherlock made with real mail does it still make?

Run from backend/:
    python -m evals.run_hard_eval --answers evals/results/hard.jsonl --new
    python -m evals.run_hard_eval --answers evals/results/hard.jsonl
    python -m evals.run_hard_eval --answers evals/results/hard.jsonl --tries 3
    python -m evals.compare_results evals/results/hard.json

--new asks the questions that weren't tried yet, 3 times each, and saves in hard.jsonl in how many tries Sherlock made the
same mistake. Without --new, it asks the known questions that count, and the ones that became regular. It never asks a
held-back one, and says how many it left out. Only a release run asks those, see run_release.py. hard.py says more about the
questions and when they count.

This calls Claude with the key in backend/.env and costs money, about $0.002 for each question and try. It sends only made-up
emails. Every answer is added to the --answers file and used again if everything sent is the same. It stops at --max-cost, and
goes on where it was. The result is written to evals/results/hard.json, and with --new to hard-new.json.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib

from evals import hard, harness, runs
from evals import run_everyday_eval as everyday
from evals.run_task_eval import AT_ONCE

RULES = everyday.RULES  # they are scored in the same way
MAX_COST = 0.10  # dollars, for each try
NEW_TRIES = 3
SAME = ("id", "set", "mistake", "question")


async def run_tries(main, tries: int, questions: list[dict]) -> list[dict]:
    """Each question with all its tries, as in the result."""
    emails, limit = hard.load_emails(), asyncio.Semaphore(AT_ONCE)

    async def run() -> list[dict]:
        async def one(db, q: dict) -> dict:
            async with limit:
                reply = await everyday.ask(db, q)
            return {"id": q["id"], "set": hard.now_in(q), "mistake": q["mistake"], "question": q["question"], **everyday.score(q, reply, emails), **reply}

        async with everyday.mailbox(main, emails) as db:
            return await asyncio.gather(*(one(db, q) for q in questions))

    return await runs.repeat(run, tries, SAME, {q["id"]: runs.about(q["emails"], emails) for q in questions})


def save_tries(asked: list[dict]) -> None:
    """How often Sherlock made the same mistake, for each new question."""
    questions, emails = hard.load(), hard.load_emails()
    results = {q["id"]: q["tries"] for q in asked}
    for q in questions:
        if q["id"] in results:
            q |= {"tried": hard.version(q, emails), "same": hard.same_mistake(q, results[q["id"]], emails)}
            print(f"\n{q['id']}: the same mistake in {q['same']} of {NEW_TRIES} tries{'' if q['same'] else ', so it does not count'}")
            for t in results[q["id"]]:
                print(f"  {'right' if t['passed'] else 'wrong: ' + (t['error'] or ', '.join(t['failed']))}\n    " + t["text"].strip().replace("\n", "\n    "))
    hard.save(questions)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    runs.add_options(parser, "hard", MAX_COST)
    parser.add_argument("--new", action="store_true", help=f"only the questions that weren't tried yet, {NEW_TRIES} times each")
    args = parser.parse_args()
    if args.new:
        args.tries = NEW_TRIES
        args.out = args.out.with_name("hard-new.json")

    questions, emails = hard.load(), hard.load_emails()
    if problems := hard.problems(questions, emails):
        raise SystemExit("\n".join(["Stopped before asking Claude:", *problems]))
    chosen = [q for q in questions if (not hard.is_tried(q, emails) if args.new else hard.counts(q, emails) and hard.now_in(q) != hard.HELD_BACK)]
    if not args.new:
        print(hard.left_out(questions, emails, chosen))
    if not chosen:
        raise SystemExit("There is no hard question to ask.")

    start = harness.started()
    app = harness.import_main(live=True)
    agent, agent_search, mail_agent = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent"))
    claude = runs.saved_answers(agent._client, args, MAX_COST)
    agent._client = agent_search._client = mail_agent._client = claude
    asked = asyncio.run(run_tries(app, args.tries, chosen))

    if args.new:
        save_tries(asked)
    else:
        for q in asked:
            print(f"{runs.mark(q)} {q['mistake']:<20} {q['id']:<30} {runs.reasons(q)}")
    runs.save(args, start, claude, "hard", RULES, "mistake", asked)


if __name__ == "__main__":
    main()
