"""Router test: does each question go to the right path, the quick one or the agent, and is it seen if it asks for an action?

Run from backend/:
    python -m evals.run_router_eval --answers evals/results/router.jsonl --split dev
    python -m evals.run_router_eval --answers evals/results/router.jsonl
    python -m evals.run_router_eval --answers evals/results/router.jsonl --tries 3
    python -m evals.compare_results evals/results/router.json
    python -m evals.run_router_eval ... --before evals/results/<older name>.json

Only the first call of the chat runs, where Claude says what kind of question it is. No email is sent.
It uses the key in backend/.env and costs about $0.09 for all 233 questions, for each try. Every answer is
added to the --answers file and used again if everything sent is the same, also the model. It stops at
--max-cost, and goes on where it was when you run it again. The result is written to evals/results/router.json.
With --before, it also lists the questions that Claude understood differently in that older run.

The 52 questions of everyday.jsonl are for the agent, and the 161 of questions.jsonl for the quick path.
Four of those ask for a list by sender, day, or attachment. Both paths can answer them, so both are right.
The 20 of actions.jsonl ask for a draft or a change, except the two of the kind "question": those only sound
like it, and both paths are right for them. No other question may count as an action.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
from collections import Counter
from pathlib import Path

from evals import harness, run_action_eval, runs
from evals.run_everyday_eval import NOW, USER_TIME, conversations, load_questions
from evals.run_task_eval import AT_ONCE

RULES = 1  # for which path is right. Add one when they change, so that a comparison can warn
MAX_COST = 0.09  # dollars, for each try
EITHER = {"q15-unread-jordan", "q16-univ-attachments", "q17-pixelbay-last-week", "q18-northwind-last-week"}

# What the chat says before these follow-ups. Only the first call runs here, so nothing writes it.
EARLIER = {
    "make-it-shorter": ("Here is your reply to Jordan about the slides.", [{
        "kind": "draft", "to": "Jordan Reyes <jordan.reyes@example.net>", "subject": "Could you review my slides?",
        "text": "Hi Jordan,\n\nThe opening of your slides is great. The timeline slide has too much text, so I would cut it down.\n\nAlex"}]),
    "yes-do-it": ("I found your library book. Click the button to mark it as done.", [{"kind": "done", "what": "Return or renew Distributed Systems"}]),
    "the-second-one": ("Good evening, Alex\n\nToday you have to (1) send Acme your availability for the final round. Overdue: (2) post your new "
                       "office hours on the course forum (Mon, Dec 21), (3) give Jordan feedback on the workshop slides (Tue, Dec 22), (4) send Omar "
                       "the best hike photos (Tue, Dec 22), and (5) book a room for the practice run (Wed, Dec 23). 10 more are in the Today view.", []),
}


def _before(q: dict) -> list[dict]:
    """The turns before a question of actions.jsonl, as the chat gives them to Claude."""
    if q["id"] not in EARLIER:
        return []
    chat = importlib.import_module("chat")
    text, prepared = EARLIER[q["id"]]
    return [{"role": "user", "content": q.get("before", "What do I have to do?")},
            chat._turn(chat.ChatMessage(role="assistant", content=text, prepared=prepared))]


def questions() -> list[dict]:
    """All 233, each with the kind of question it is in its own file, and the turns before it."""
    old = [{"id": q["id"], "split": q["split"], "group": q["category"], "path": "either" if q["id"] in EITHER else "quick",
            "history": q.get("history", []), "question": q["question"]} for q in harness.load_questions()]
    new = [{"id": q["id"], "split": q["split"], "group": q["kind"], "path": "agent", "question": q["question"],
            "history": [{"role": "user", "content": q["before"]}, {"role": "assistant", "content": "Here are your emails."}]
            if "before" in q else []} for q in load_questions()]
    actions = [{"id": q["id"], "split": q["split"], "group": q["kind"], "path": "either" if q["kind"] == "question" else "action",
                "history": _before(q), "question": q["question"]} for q in run_action_eval.load_questions()]
    return old + new + actions


async def run_all(split: str | None = None) -> list[dict]:
    chat, agent_search = (importlib.import_module(name) for name in ("chat", "agent_search"))
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(q: dict) -> dict:
        async with limit:
            intent = await agent_search.understand_query_async(q["question"], q["history"], NOW.astimezone(USER_TIME).date())
        went = "action" if chat.is_action(intent) else "agent" if chat.needs_agent(intent) else "quick"
        passed = went == q["path"] or (q["path"] == "either" and went != "action")
        return {**q, "went": went, "passed": passed, "failed": [] if passed else [f"should be {q['path']}"],
                "text": f"{went}, as {intent['kind']} ({intent['mode']})", "intent": intent}

    return await asyncio.gather(*(run(q) for q in questions() if split in (None, q["split"])))


async def run_tries(tries: int, split: str | None = None) -> list[dict]:
    """Each question with all its tries, as in the result."""
    return await runs.repeat(lambda: run_all(split), tries, ("id", "split", "group", "path", "history", "question"), conversations())


def _first_try(result: dict | list) -> list[dict]:
    """The rows of a result. The oldest files are only a list of them."""
    return result if isinstance(result, list) else [{**q, **q["tries"][0]} for q in result["questions"]]


def changed(rows: list[dict], before: list[dict]) -> list[str]:
    """The questions that Claude now gives another kind or mode, so their replies can be different too."""
    def understood(r: dict) -> str:
        return f"{r['intent']['kind']}, {r['intent']['mode']}"

    old = {r["id"]: understood(r) for r in before}
    return [f"{r['id']:<30} {old[r['id']]} -> {understood(r)}" for r in rows if old.get(r["id"], understood(r)) != understood(r)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    runs.add_options(parser, "router", MAX_COST)
    parser.add_argument("--split", choices=("dev", "heldout"), help="only this half of the questions")
    parser.add_argument("--before", type=Path, help="the result of an older run, to list what Claude understands differently now")
    args = parser.parse_args()

    start = harness.started()
    harness.import_main(live=True)
    agent_search = importlib.import_module("agent_search")
    agent_search._client = claude = runs.saved_answers(agent_search._client, args, MAX_COST)
    questions = asyncio.run(run_tries(args.tries, args.split))
    rows = [{**q, **t} for q in questions for t in q["tries"]]

    for q in questions:
        if wrong := [t["text"] for t in q["tries"] if not t["passed"]]:
            print(f"{runs.mark(q)} {q['id']:<30} should be {q['path']}, went {'; '.join(dict.fromkeys(wrong))}: {q['question']}")
    print("\nwhat Claude called them (rows: the group in our files)")
    for path in ("agent", "quick", "action", "either"):
        for group in dict.fromkeys(r["group"] for r in rows if r["path"] == path):
            kinds = Counter(r["intent"]["kind"] for r in rows if (r["path"], r["group"]) == (path, group))
            print(f"  {path:<7} {group:<13} {', '.join(f'{k} {n}' for k, n in kinds.most_common())}")
    new = {q["id"] for q in run_action_eval.load_questions()}
    print(f"\nactions.jsonl: {sum(r['passed'] for r in rows if r['id'] in new)}/{sum(r['id'] in new for r in rows)} right")
    print(f"other questions taken for an action: {sum(r['went'] == 'action' for r in rows if r['id'] not in new)}")
    if args.before:
        different = changed(_first_try({"questions": questions}), _first_try(json.loads(args.before.read_text(encoding="utf-8"))))
        print(f"\nunderstood differently than in {args.before.name}: {len(different)}", *different, sep="\n  ")
    runs.save(args, start, claude, "router", RULES, "path", questions)


if __name__ == "__main__":
    main()
