"""Router test: does each question go to the right path, the quick one or the agent?

Run from backend/:
    python -m evals.run_router_eval --answers evals/results/<name>.jsonl --split dev
    python -m evals.run_router_eval --answers evals/results/<name>.jsonl --out evals/results/<name>.json

Only the first call of the chat runs, where Claude says what kind of question it is. No email is sent.
It uses the key in backend/.env and costs about $0.06 for all 213 questions. Every answer is added to the
--answers file, and a question that is already in there isn't asked again. It stops at --max-cost.

The 52 questions of everyday.jsonl are for the agent, and the 161 of questions.jsonl for the quick path.
Four of those ask for a list by sender, day, or attachment. Both paths can answer them, so both are right.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
from collections import Counter
from pathlib import Path

from evals import harness
from evals.run_everyday_eval import NOW, USER_TIME, load_questions
from evals.run_task_eval import AT_ONCE, SavedAnswers

EITHER = {"q15-unread-jordan", "q16-univ-attachments", "q17-pixelbay-last-week", "q18-northwind-last-week"}


def questions() -> list[dict]:
    """All 213, each with the kind of question it is in its own file, and the turns before it."""
    old = [{"id": q["id"], "split": q["split"], "group": q["category"], "path": "either" if q["id"] in EITHER else "quick",
            "history": q.get("history", []), "question": q["question"]} for q in harness.load_questions()]
    new = [{"id": q["id"], "split": q["split"], "group": q["kind"], "path": "agent", "question": q["question"],
            "history": [{"role": "user", "content": q["before"]}, {"role": "assistant", "content": "Here are your emails."}]
            if "before" in q else []} for q in load_questions()]
    return old + new


async def run_all(split: str | None = None) -> list[dict]:
    chat, agent_search = (importlib.import_module(name) for name in ("chat", "agent_search"))
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(q: dict) -> dict:
        async with limit:
            intent = await agent_search.understand_query_async(q["question"], q["history"], NOW.astimezone(USER_TIME).date())
        went = "agent" if chat.needs_agent(intent) else "quick"
        return {**q, "went": went, "passed": q["path"] in (went, "either"), "intent": intent}

    return await asyncio.gather(*(run(q) for q in questions() if split in (None, q["split"])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--split", choices=("dev", "heldout"), help="tune on dev only")
    parser.add_argument("--out", type=Path, help="write the choices as JSON")
    parser.add_argument("--max-cost", type=float, default=0.07, help="dollars, for one run")
    args = parser.parse_args()

    harness.import_main(live=True)
    agent_search = importlib.import_module("agent_search")
    agent_search._client = claude = SavedAnswers(agent_search._client, args.answers, args.max_cost)
    rows = asyncio.run(run_all(args.split))

    for r in rows:
        if not r["passed"]:
            print(f"WRONG  {r['id']:<30} should be {r['path']}, went {r['went']} as {r['intent']['kind']:<8} {r['question']}")
    print("\nwhat Claude called them (rows: the group in our files)")
    for path in ("agent", "quick", "either"):
        for group in dict.fromkeys(r["group"] for r in rows if r["path"] == path):
            kinds = Counter(r["intent"]["kind"] for r in rows if (r["path"], r["group"]) == (path, group))
            print(f"  {path:<7} {group:<13} {', '.join(f'{k} {n}' for k, n in kinds.most_common())}")
    print()
    for path in ("agent", "quick"):
        right = [r["passed"] for r in rows if r["path"] == path]
        print(f"for the {path + ':':<7} {sum(right)}/{len(right)} went there")
    print(f"\n{len(claude.used)} Claude calls. This run cost ${claude.cost:.4f}.")
    if args.out:
        args.out.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
