"""Router test: does each question go to the right path, the quick one or the agent, and is it seen if it asks for an action?

Run from backend/:
    python -m evals.run_router_eval --answers evals/results/router.jsonl --split dev
    python -m evals.run_router_eval --answers evals/results/router.jsonl
    python -m evals.run_router_eval ... --before evals/results/<older name>.json

Only the first call of the chat runs, where Claude says what kind of question it is. No email is sent.
It uses the key in backend/.env and costs about $0.09 for all 233 questions. Every answer is added to the
--answers file and used again if everything sent is the same, also the model. It stops at --max-cost.
The result is written to evals/results/router.json.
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

from evals import harness, run_action_eval
from evals.run_everyday_eval import NOW, USER_TIME, load_questions
from evals.run_task_eval import AT_ONCE, SavedAnswers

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
        return {**q, "went": went, "passed": went == q["path"] or (q["path"] == "either" and went != "action"), "intent": intent}

    return await asyncio.gather(*(run(q) for q in questions() if split in (None, q["split"])))


def changed(rows: list[dict], before: list[dict]) -> list[str]:
    """The questions that Claude now gives another kind or mode, so their replies can be different too."""
    def understood(r: dict) -> str:
        return f"{r['intent']['kind']}, {r['intent']['mode']}"

    old = {r["id"]: understood(r) for r in before}
    return [f"{r['id']:<30} {old[r['id']]} -> {understood(r)}" for r in rows if old.get(r["id"], understood(r)) != understood(r)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--split", choices=("dev", "heldout"), help="tune on dev only")
    parser.add_argument("--out", type=Path, default=harness.RESULTS / "router.json", help="where the choices are written")
    parser.add_argument("--before", type=Path, help="the result of an older run, to list what Claude understands differently now")
    parser.add_argument("--max-cost", type=float, default=0.09, help="dollars, for one run")
    args = parser.parse_args()

    start = harness.started()
    harness.import_main(live=True)
    agent_search = importlib.import_module("agent_search")
    agent_search._client = claude = SavedAnswers(agent_search._client, args.answers, args.max_cost)
    rows = asyncio.run(run_all(args.split))

    for r in rows:
        if not r["passed"]:
            print(f"WRONG  {r['id']:<30} should be {r['path']}, went {r['went']} as {r['intent']['kind']:<8} {r['question']}")
    print("\nwhat Claude called them (rows: the group in our files)")
    for path in ("agent", "quick", "action", "either"):
        for group in dict.fromkeys(r["group"] for r in rows if r["path"] == path):
            kinds = Counter(r["intent"]["kind"] for r in rows if (r["path"], r["group"]) == (path, group))
            print(f"  {path:<7} {group:<13} {', '.join(f'{k} {n}' for k, n in kinds.most_common())}")
    print()
    for path in ("agent", "quick", "action"):
        right = [r["passed"] for r in rows if r["path"] == path]
        print(f"for the {path + ':':<7} {sum(right)}/{len(right)} went there")
    new = {q["id"] for q in run_action_eval.load_questions()}
    print(f"actions.jsonl: {sum(r['passed'] for r in rows if r['id'] in new)}/{sum(r['id'] in new for r in rows)} right")
    print(f"other questions taken for an action: {sum(r['went'] == 'action' for r in rows if r['id'] not in new)}")
    if args.before:
        before = json.loads(args.before.read_text(encoding="utf-8"))
        different = changed(rows, before if isinstance(before, list) else before["questions"])  # the oldest files are only a list
        print(f"\nunderstood differently than in {args.before.name}: {len(different)}", *different, sep="\n  ")
    print(f"\n{len(claude.used)} Claude calls. This run cost ${claude.cost:.4f}.")
    harness.save_result(args.out, start, vars(args), claude, questions=rows)


if __name__ == "__main__":
    main()
