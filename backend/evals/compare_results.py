"""Compare two saved evaluation runs: summary deltas and per-question changes.

Run from backend/:
    python -m evals.compare_results evals/results/OLD.json evals/results/NEW.json

Runs saved before a metric existed show it as n/a, and per-question changes skip it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

SUMMARY_ROWS = [
    ("passed", ("passed",)),
    ("relevant found", ("relevant_found", "hits")),
    ("recall@5", ("ranking", "all", "recall@5")),
    ("recall@10", ("ranking", "all", "recall@10")),
    ("MRR", ("ranking", "all", "mrr")),
    ("nDCG@10", ("ranking", "all", "ndcg@10")),
    ("facts in top chunks", ("facts_in_top_chunks", "found")),
    ("facts in prompt", ("facts_in_prompt", "found")),
    ("latency p50 ms", ("latency_ms", "total", "p50")),
]


def _get(data: dict, path: tuple[str, ...]):
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def _fmt(value) -> str:
    if value is None:
        return "n/a"
    return f"{value:.3f}" if isinstance(value, float) else str(value)


def _delta(old, new) -> str:
    if old is None or new is None:
        return ""
    diff = new - old
    if not diff:
        return "="
    return f"{diff:+.3f}" if isinstance(diff, float) else f"{diff:+d}"


def _rank(row: dict) -> str:
    metrics = row.get("metrics")
    if not metrics:
        return "n/a"
    return str(metrics["first_rank"] or "-")


def _facts(row: dict, key: str = "facts_found") -> str:
    found = row.get(key)
    return "n/a" if found is None else f"{sum(found)}/{len(found)}"


def _prompt_facts(row: dict) -> str:
    return _facts(row, "facts_in_prompt")


def compare(old: dict, new: dict) -> list[str]:
    lines = [
        f"old: {old.get('run_at')} {old.get('mode')} {old.get('git_commit')}",
        f"new: {new.get('run_at')} {new.get('mode')} {new.get('git_commit')}",
    ]
    if old.get("mode") != new.get("mode"):
        lines.append("warning: the runs used different modes (offline vs live)")

    lines.append(f"\n{'metric':<22} {'old':>8} {'new':>8} {'change':>8}")
    for label, path in SUMMARY_ROWS:
        a, b = _get(old["summary"], path), _get(new["summary"], path)
        lines.append(f"{label:<22} {_fmt(a):>8} {_fmt(b):>8} {_delta(a, b):>8}")

    old_rows = {r["id"]: r for r in old["questions"]}
    new_rows = {r["id"]: r for r in new["questions"]}
    changes = []
    for qid, b in new_rows.items():
        a = old_rows.get(qid)
        if a is None:
            changes.append(f"{qid}: added ({'PASS' if b['passed'] else 'FAIL'}, rank {_rank(b)}, facts {_facts(b)})")
            continue
        parts = []
        if a["passed"] != b["passed"]:
            parts.append("fixed" if b["passed"] else "REGRESSED")
        # n/a on either side means one run didn't measure it, which isn't a change.
        for label, show in (("rank", _rank), ("facts", _facts), ("facts in prompt", _prompt_facts)):
            before, after = show(a), show(b)
            if before != after and "n/a" not in (before, after):
                parts.append(f"{label} {before} -> {after}")
        if parts:
            changes.append(f"{qid}: {', '.join(parts)}")
    changes += [f"{qid}: removed" for qid in old_rows if qid not in new_rows]

    lines.append("\nPer-question changes:" if changes else "\nNo per-question changes.")
    lines += [f"  {c}" for c in changes]
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    args = parser.parse_args()
    old, new = (json.loads(p.read_text(encoding="utf-8")) for p in (args.old, args.new))
    print("\n".join(compare(old, new)))


if __name__ == "__main__":
    main()
