"""The release run: all chat questions, 3 times each. The only run that asks the held-back questions.

Run from backend/, before you commit a change to the chat's instructions, the Claude model, or the search:
    python -m evals.run_release

It asks everything from the three chat tests (run_everyday_eval.py, run_facts_eval.py, run_router_eval.py) and all hard
questions that count (hard.py). It says the price first and waits for a yes. This calls Claude with the key in backend/.env,
sends only made-up emails, and costs about $1.10. It stops at --max-cost. Every answer is saved in evals/results/release.jsonl,
so a run that was stopped goes on where it was, and a finished one is free the second time.

The report has four parts, each with its margin of error: the regular set, the choice between the two paths, the known hard
questions, and the held-back ones. Each part is compared with the last release, which is the version of
evals/results/release.json that was committed last. So commit that file with the change.

A hard question that was right in 3 of 3 tries at two releases in a row moves to the regular set, and the report names it.

With --cases, the same questions are asked with cases turned on, which adds a tool and a few lines to what Claude gets. Without
cases Claude gets the same as before. That result is in evals/results/release-cases.json. It is compared with the release.json
that is there, and it moves no question.

With --tries 1, everything is asked only once, for a third of the price. That shows only a big difference, so it isn't a release,
and its results are in release-short.json and release-short-cases.json. A release uses its answers again.

The script still misses some mistakes. So after the run, Claude reads all replies to the hard questions in release.json, and
the owner decides about the doubtful ones.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import os
from pathlib import Path

from evals import compare_results, hard, harness, run_case_eval, run_facts_eval, run_hard_eval, run_router_eval, runs
from evals import run_everyday_eval as everyday
from evals.review import said_yes

TRIES = 3
PATHS = "paths"  # the choice between the quick path and the agent
SETS = (hard.REGULAR, PATHS, hard.KNOWN, hard.HELD_BACK)
RULES = {"everyday": everyday.RULES, "facts": run_facts_eval.RULES, "router": run_router_eval.RULES, "hard": run_hard_eval.RULES}
PRICE = 0.31  # dollars for each try of the three chat tests
PRICE_HARD = 0.0016  # for each try of a hard question
MAX_COST = 1.20  # dollars, for one run
KEPT = ("passed", "failed", "text", "error", "cards", "cited")  # of each try


async def ask_all(main, questions: list[dict], tries: int) -> list[dict]:
    """All questions with their tries, each with the set it belongs to."""
    parts = {"everyday": await everyday.run_tries(main, tries), "facts": await run_facts_eval.run_tries(main, tries),
             "router": await run_router_eval.run_tries(tries),
             "hard": await run_hard_eval.run_tries(main, tries, questions) if questions else []}
    return [{"id": f"path of {q['id']}" if test == "router" else q["id"], "test": test,
             "set": PATHS if test == "router" else q.get("set", hard.REGULAR), **({"mistake": q["mistake"]} if test == "hard" else {}),
             "question": q["question"], "about": q["about"], "tries": [{k: t[k] for k in KEPT if k in t} for t in q["tries"]]}
            for test, asked in parts.items() for q in asked]


def last_release(path: Path, asked: list[dict]) -> dict | None:
    """The one that was committed last. None if there is none, or if this run only repeats it."""
    def replies(questions: list[dict]) -> list:
        return [(q["id"], q["question"], q["tries"]) for q in questions]

    try:
        before = compare_results.load(f"HEAD:{Path(os.path.relpath(path)).as_posix()}")
    except SystemExit:
        return None
    return None if replies(before["questions"]) == replies(asked) else before


def compared(asked: list[dict], before: dict | None) -> str:
    """Better or worse than at the last release, by the questions of this set that were asked then too."""
    old = {(q["id"], q["question"]): q for q in before["questions"]} if before else {}
    shared = [q for q in asked if (q["id"], q["question"]) in old]
    if not shared:
        return "nothing to compare with"
    different = f" (only {len(shared)} of {len(asked)} were asked then)" if len(shared) < len(asked) else ""
    return runs.verdict([old[q["id"], q["question"]] for q in shared], shared) + different


def always_right(asked: list[dict]) -> set[str]:
    return {q["id"] for q in asked if q["test"] == "hard" and len(q["tries"]) >= TRIES and all(t["passed"] for t in q["tries"])}


def move_to_regular(asked: list[dict], before: dict | None) -> list[str]:
    """The hard questions that aren't hard anymore: right in all tries, now and at the last release."""
    if not before:
        return []
    easy = always_right(asked) & always_right(before["questions"])
    questions = hard.load()
    moved = [q for q in questions if q["id"] in easy and hard.now_in(q) != hard.REGULAR]
    for q in moved:
        q["moved"] = hard.REGULAR
    if moved:
        hard.save(questions)
    return [q["id"] for q in moved]


def report(asked: list[dict], before: dict | None) -> dict:
    """Print the report, and return what the result keeps of it."""
    print(f"\nCompared with {'the release of ' + before['run_at'] if before else 'no other release'}")
    if before and before["rules"] != RULES:
        print(f"warning: the last release was scored with other rules ({before['rules']}, now {RULES}), so a change can come from them")
    sets = {}
    for name in SETS:
        some = [q for q in asked if q["set"] == name]
        if not some:
            print(f"\n{name}: no questions")
            continue
        sets[name] = {**runs.total(some), "verdict": compared(some, before)}
        print(f"\n{name}: {runs.shown(sets[name])}, {sets[name]['verdict']}")
        for q in some:
            if runs.right_tries(q) < len(q["tries"]):
                print(f"  {runs.mark(q)} {q['id']:<36} {runs.reasons(q)}")
    return sets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max-cost", type=float, default=MAX_COST, help="dollars, for one run")
    parser.add_argument("--cases", action="store_true", help="with cases turned on")
    parser.add_argument("--tries", type=int, default=TRIES, help="how often each question is asked. With fewer than 3 it isn't a release")
    args = parser.parse_args()
    name = "release" if args.tries >= TRIES else "release-short"
    release = harness.RESULTS / f"{name}.json"
    args.answers, args.out = harness.RESULTS / "release.jsonl", harness.RESULTS / f"{name}-cases.json" if args.cases else release

    questions, emails = hard.load(), hard.load_emails()
    if problems := hard.problems(questions, emails):
        raise SystemExit("\n".join(["Stopped before asking Claude:", *problems]))
    counting = [q for q in questions if hard.counts(q, emails)]
    print(hard.left_out(questions, emails, counting))
    price = args.tries * (PRICE + PRICE_HARD * len(counting))
    already = "Answers that are saved already cost nothing. " if args.answers.exists() else ""
    cases = ", with cases turned on" if args.cases else ""
    if not said_yes(f"Ask all chat questions and {len(counting)} hard ones, {args.tries} times each{cases}? This costs about ${price:.2f}, "
                    f"and stops at ${args.max_cost:.2f}. {already}"):
        print("Nothing was asked.")
        return

    start = harness.started()
    app = harness.import_main(live=True)
    agent, agent_search, mail_agent = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent"))
    claude = runs.saved_answers(agent._client, args, MAX_COST)
    agent._client = agent_search._client = mail_agent._client = claude
    with run_case_eval.cases_on() if args.cases else contextlib.nullcontext():
        asked = asyncio.run(ask_all(app, counting, args.tries))

    if args.cases:
        before = compare_results.load(str(release)) if release.exists() else None
    else:
        before = last_release(release, asked)
    sets, moved = report(asked, before), [] if args.cases else move_to_regular(asked, before)
    print(f"\nMoved to the regular set, after two releases without a mistake: {', '.join(moved) or 'none'}")
    print(f"\n{len(claude.used)} Claude calls, ${claude.price:.4f} in total. This run cost ${claude.cost:.4f}.")
    harness.save_result(args.out, start, {"cases": args.cases}, claude, test="release", tries=args.tries, rules=RULES,
                        compared_with=before and before["run_at"], summary=sets, moved=moved, questions=asked)
    print("Now let Claude read all replies to the hard questions in this file, and decide about the doubtful ones.")


if __name__ == "__main__":
    main()
