"""Retrieval evaluation: which emails the chat path finds or answers from for each question.

Run from backend/:
    python -m evals.run_retrieval_eval
    python -m evals.run_retrieval_eval --out <name>.json
    python -m evals.run_retrieval_eval --live
    python -m evals.run_retrieval_eval --live --replies

Offline (default) makes no Claude calls: each question's `intent` stands in for query
understanding, and rerank uses the app's no-key fallback. It needs the local MiniLM model.
--live uses real Claude query understanding and rerank with the key in backend/.env; it
sends only the synthetic fixtures. A "failed" warning means Claude didn't answer and that
question isn't a fair test. --replies also has Claude write the answers, and checks what they
cite. Both cost money, each time: about $0.10 for --live, and $0.04 more with --replies.
The result of --live is written to evals/results/facts.json.

Reports pass/fail, ranking metrics (recall@5, recall@10, MRR, nDCG@10) for questions that
ran a search, expected facts found in the top chunks of the right email and in the prompt sent
to Claude, and latency.
Compare two saved runs with `python -m evals.compare_results OLD.json NEW.json`.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import math
from pathlib import Path

from evals import harness
from evals.run_task_eval import SavedAnswers

RANKING_METRICS = ("recall@5", "recall@10", "mrr", "ndcg@10")


def summarize(rows: list[dict]) -> dict:
    def tally(key: str) -> dict:
        out: dict = {}
        for r in rows:
            entry = out.setdefault(r[key], {"passed": 0, "total": 0})
            entry["passed"] += bool(r["passed"])
            entry["total"] += 1
        return out

    def grouped_ranking(key: str) -> dict:
        groups: dict = {}
        for r in rows:
            groups.setdefault(r[key], []).append(r)
        return {k: mean_ranking(v) for k, v in groups.items()}

    scored = [r for r in rows if r["hit"] is not None]
    facts = [found for r in rows for found in r.get("facts_found") or []]
    prompt_facts = [found for r in rows for found in r.get("facts_in_prompt") or []]
    return {
        "passed": sum(bool(r["passed"]) for r in rows),
        "total": len(rows),
        "relevant_found": {"hits": sum(r["hit"] for r in scored), "total": len(scored)},
        "by_split": tally("split"),
        "by_category": tally("category"),
        "ranking": {"all": mean_ranking(rows), "by_split": grouped_ranking("split"), "by_category": grouped_ranking("category")},
        "facts_in_top_chunks": {"found": sum(facts), "total": len(facts)},
        "facts_in_prompt": {"found": sum(prompt_facts), "total": len(prompt_facts)},
        "latency_ms": latency(rows),
        "questions_with_out_of_window_mail": sum(bool(r["out_of_window"]) for r in rows),
        "errors": sum(bool(r.get("error")) for r in rows),
    }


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


def mean_ranking(rows: list[dict]) -> dict:
    """Average ranking metrics over the questions that ran a search and expect an email."""
    scored = [r["metrics"] for r in rows if r.get("metrics")]
    out: dict = {"n": len(scored)}
    for name in RANKING_METRICS:
        out[name] = round(sum(m[name] for m in scored) / len(scored), 3) if scored else None
    return out


def latency(rows: list[dict]) -> dict:
    """p50 and p95 (nearest rank) per step, over the questions where the step ran."""
    steps = sorted({step for r in rows for step in r.get("latency_ms") or {}})
    out = {}
    for step in steps:
        values = sorted(r["latency_ms"][step] for r in rows if step in (r.get("latency_ms") or {}))
        out[step] = {p: values[max(0, math.ceil(len(values) * q) - 1)] for p, q in (("p50", 0.5), ("p95", 0.95))}
    return out


def _format_ranking(name: str, m: dict) -> str:
    if not m["n"]:
        return f"  {name:<9} (n=0)"
    values = "  ".join(f"{k} {m[k]:.3f}" for k in RANKING_METRICS)
    return f"  {name:<9} (n={m['n']:>2})  {values}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="use real Claude calls on the synthetic fixtures")
    parser.add_argument("--replies", action="store_true", help="with --live, also write and check the answers")
    parser.add_argument("--out", type=Path, help="where the result is written. Without --live, only if this is given")
    args = parser.parse_args()
    if args.replies and not args.live:
        parser.error("--replies needs --live")

    start = harness.started()
    app = harness.import_main(live=args.live)
    claude = None
    if args.live:
        agent, agent_search, mail_agent, labels = (importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent", "labels"))
        claude = SavedAnswers(agent._client, None, math.inf)
        agent._client = agent_search._client = mail_agent._client = claude
        labels._client = None  # no question is about labels
    rows = asyncio.run(harness.run_all(app, live=args.live, replies=args.replies))
    summary = summarize(rows)
    if args.replies:
        summary["replies"] = reply_checks(rows)

    def fraction(found: list[bool] | None) -> str:
        return "" if found is None else f"{sum(found)}/{len(found)}"

    print(f"\n{'question':<36} {'split':<8} {'category':<13} {'result':<7} {'rank':<5} {'facts':<6} {'prompt':<7} detail")
    for r in rows:
        rank = "" if r["metrics"] is None else (r["metrics"]["first_rank"] or "-")
        facts, prompt = fraction(r["facts_found"]), fraction(r["facts_in_prompt"])
        result = "PASS" if r["passed"] else "FAIL"
        print(f"{r['id']:<36} {r['split']:<8} {r['category']:<13} {result:<7} {rank!s:<5} {facts:<6} {prompt:<7} {r['detail']}")
    print("\nrank: position of the first relevant email in the top 10 ('-' = not there); "
          "facts: expected facts in the top 3 chunks of the right email; "
          "prompt: expected facts in the text sent to Claude")
    splits = "  ".join(f"{k} {v['passed']}/{v['total']}" for k, v in summary["by_split"].items())
    print(f"\nPassed {summary['passed']}/{summary['total']}  ({splits})")
    print("By category: " + ", ".join(f"{k} {v['passed']}/{v['total']}" for k, v in summary["by_category"].items()))
    found = summary["relevant_found"]
    print(f"Relevant email found, ignoring scope problems: {found['hits']}/{found['total']}")
    print(f"Questions surfacing mail older than {harness.WINDOW_DAYS} days: {summary['questions_with_out_of_window_mail']}")
    print("\nRanking, questions that ran a search:")
    print(_format_ranking("all", summary["ranking"]["all"]))
    for split, m in summary["ranking"]["by_split"].items():
        print(_format_ranking(split, m))
    facts = summary["facts_in_top_chunks"]
    print(f"Expected facts in the top {harness.FACT_CHUNKS} chunks of the right email: {facts['found']}/{facts['total']}")
    facts = summary["facts_in_prompt"]
    print(f"Expected facts in the prompt sent to Claude: {facts['found']}/{facts['total']}")
    for name, v in summary.get("replies", {}).items():
        print(f"Replies, {name.replace('_', ' ')}: {v['yes']}/{v['total']}")
    print("Latency ms (p50/p95): " + "  ".join(
        f"{step} {v['p50']:.0f}/{v['p95']:.0f}" for step, v in summary["latency_ms"].items()
    ) + "  (search includes rerank)")

    if claude:
        print(f"{len(claude.used)} Claude calls. This run cost ${claude.cost:.4f}.")
    if out := args.out or (harness.RESULTS / "facts.json" if args.live else None):
        harness.save_result(out, start, vars(args), claude, mode="live" if args.live else "offline", top_k=harness.TOP_K,
                            rank_depth=harness.RANK_DEPTH, fact_chunks=harness.FACT_CHUNKS, summary=summary, questions=rows)


if __name__ == "__main__":
    main()
