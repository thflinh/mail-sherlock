"""Questions about facts and topics, with written replies: "When is my interview?", "Find the gym invoice", "and the second one?".

Run from backend/:
    python -m evals.run_facts_eval --answers evals/results/facts.jsonl
    python -m evals.run_facts_eval --answers evals/results/facts.jsonl --tries 3
    python -m evals.compare_results evals/results/facts.json

This calls Claude with the key in backend/.env and costs money, about $0.16 for each try. It sends only the
synthetic emails. Every answer is added to the --answers file and used again if everything sent is the same,
also the model, so scoring a finished run again is free. It stops at --max-cost, and goes on where it was when
you run it again. The result is written to evals/results/facts.json.

The 161 questions, their mailbox, and the date are those of run_retrieval_eval.py, which tests the search
without Claude. Here Claude understands the question, orders the results, and writes the reply. A question is
right if it finds the right email, or shows none if it shouldn't, and if each weekday next to a date in the
reply is the right one. What the replies cite is only counted, and the wording needs a person who reads them. A "failed" warning means that Claude didn't answer, so that
question isn't a fair test.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib

from evals import harness, runs
from evals.reply_rules import wrong_weekdays
from evals.run_everyday_eval import conversations
from evals.run_retrieval_eval import mean_ranking

RULES = 2  # of score(). Add one when it changes, so that a comparison can warn
MAX_COST = 0.19  # dollars, for each try
SAME = ("id", "split", "category", "expect", "question")
SHOWN = ("mode", "text", "returned", "used", "ranking", "metrics", "facts_found", "facts_in_prompt", "reply", "error")


def score(row: dict) -> dict:
    """The outcome of harness.run_question, as in the results of the other chat tests."""
    failed = [*([] if row["passed"] else [row["detail"]]), *wrong_weekdays(row["text"], harness.SEARCH_NOW.date())]
    return {"passed": not failed, "failed": failed}


async def run_tries(main, tries: int) -> list[dict]:
    """Each question with all its tries, as in the result."""
    async def run() -> list[dict]:
        questions = {q["id"]: q["question"] for q in harness.load_questions()}
        rows = await harness.run_all(main, live=True, replies=True)
        return [{"question": questions[r["id"]], **{k: r[k] for k in SAME if k in r}, **score(r), **{k: r[k] for k in SHOWN if k in r}} for r in rows]

    return await runs.repeat(run, tries, SAME, conversations())


def reply_checks(rows: list[dict]) -> dict:
    """How the written answers did. Wording still needs a person: read `reply.text`."""
    written = [r for r in rows if r.get("reply")]
    found = [r["reply"] for r in written if r["expect"] == "found"]
    missing = [r["reply"] for r in written if r["expect"] == "unanswerable"]
    quoted = [ok for reply in found for ok in reply["facts_quoted"]]
    return {
        "answered": {"yes": sum(not r["said_not_found"] for r in found), "total": len(found)},
        "cited_right_email": {"yes": sum(r["cited_right_email"] for r in found), "total": len(found)},
        "facts_quoted": {"yes": sum(quoted), "total": len(quoted)},
        "said_not_found": {"yes": sum(r["said_not_found"] for r in missing), "total": len(missing)},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    runs.add_options(parser, "facts", MAX_COST)
    args = parser.parse_args()

    start = harness.started()
    app = harness.import_main(live=True)
    agent, agent_search, mail_agent = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent"))
    claude = runs.saved_answers(agent._client, args, MAX_COST)
    agent._client = agent_search._client = mail_agent._client = claude
    questions = asyncio.run(run_tries(app, args.tries))

    for q in questions:
        print(f"{runs.mark(q)} {q['category']:<13} {q['id']:<36} {q['tries'][0]['mode'] or '':<10} {runs.reasons(q)}")
    rows = [{**q, **t} for q in questions for t in q["tries"]]
    replies, ranking = reply_checks(rows), mean_ranking(rows)
    print("\nOver all tries:")
    for name, v in replies.items():
        print(f"replies, {name.replace('_', ' ')}: {v['yes']}/{v['total']}")
    print("ranking: " + ", ".join(f"{k} {v}" for k, v in ranking.items()))
    runs.save(args, start, claude, "facts", RULES, "category", questions, replies=replies, ranking=ranking)


if __name__ == "__main__":
    main()
