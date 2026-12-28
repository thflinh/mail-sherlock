"""Compare two runs of the same test: which questions changed, and is the new run better?

Run from backend/:
    python -m evals.compare_results evals/results/everyday.json
    python -m evals.compare_results HEAD~3:evals/results/everyday.json evals/results/everyday.json

The old run comes first. With one file, it is the version of that file that was committed last. An older version has the
commit before it, as in the second line.

For the chat tests, it compares question by question, never the totals, and says "better" or "worse" only if chance alone
would give such a difference in fewer than 5 of 100 cases. See chance() in runs.py. For the search test without Claude it
shows how the numbers and the ranks changed. Runs saved before a metric existed show it as n/a, and per-question changes
skip it.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from evals import runs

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


def _head(name: str, run: dict) -> str:
    models = ", ".join(dict.fromkeys(c["model"] for c in run["claude"]))
    options = "".join(f", {k} {v}" for k, v in run["options"].items())
    return (f"{name}: {run['run_at']}, code {run['git_commit']}{' with changes' if run['uncommitted_changes'] else ''}, {models}, "
            f"{run['tries']} {'try' if run['tries'] == 1 else 'tries'}{options}")


def _replies(name: str, q: dict) -> list[str]:
    """What each try said. The same reply is there only once."""
    lines = {}
    for t in q["tries"]:
        why = "right" if t["passed"] else f"wrong: {t.get('error') or ', '.join(t['failed'])}"
        shown = f" [shows {', '.join(t['cards'])}]" if t.get("cards") else ""
        text = f"{t['text']}{shown}".strip().replace("\n", "\n       ")
        lines[f"  {name}  ({why})\n       {text}"] = None
    return list(lines)


def compare_chat(old: dict, new: dict) -> list[str]:
    """Two runs of a chat test."""
    before, after = ({(q["id"], q["question"]): q for q in run["questions"]} for run in (old, new))
    shared = [key for key in after if key in before]
    lines = [_head("old", old), _head("new", new)]
    if len(shared) < len(before) or len(shared) < len(after):
        lines.append(f"warning: the runs have different questions. Only the {len(shared)} that are in both are compared "
                     f"({len(before) - len(shared)} are only in the old run, {len(after) - len(shared)} only in the new one)")
    if old["rules"] != new["rules"]:
        lines.append(f"warning: the runs were scored with different rules (version {old['rules']} and {new['rules']}), so a change can come from them")
    if old["tries"] != new["tries"]:
        lines.append(f"warning: the questions were asked {old['tries']} and {new['tries']} times")
    if not shared:
        return lines
    old_questions, new_questions = [before[key] for key in shared], [after[key] for key in shared]
    changed = [(a, b) for a, b in zip(old_questions, new_questions) if runs.share(a) != runs.share(b)]
    worse = [(a, b) for a, b in changed if runs.share(b) < runs.share(a)]
    for title, some in (("Worse", worse), ("Better", [pair for pair in changed if pair not in worse])):
        for a, b in some:
            lines += [f"\n{title}: {a['id']}, {runs.right_tries(a)}/{len(a['tries'])} -> {runs.right_tries(b)}/{len(b['tries'])}\n  {a['question']}",
                      *_replies("old", a), *_replies("new", b)]
    lines += [f"\nold  {runs.shown(runs.total(old_questions))}", f"new  {runs.shown(runs.total(new_questions))}",
              f"\n{len(changed) - len(worse)} better, {len(worse)} worse, {len(shared) - len(changed)} the same: {runs.verdict(old_questions, new_questions)}"]
    return lines


def load(name: str) -> dict:
    """A result from a file, or from an older commit as in "HEAD~3:evals/results/everyday.json"."""
    commit, _, path = name.partition(":")
    if Path(name).exists() or not path:
        return json.loads(Path(name).read_text(encoding="utf-8"))
    found = subprocess.run(["git", "show", f"{commit}:./{Path(path).as_posix()}"], capture_output=True, encoding="utf-8")
    if found.returncode:
        raise SystemExit(f"There is no {path} in {commit}: {found.stderr.strip()}")
    return json.loads(found.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("old", help="a result, or <commit>:<result>")
    parser.add_argument("new", nargs="?", help="a newer one of the same test. Without it, `old` is compared with its last committed version")
    args = parser.parse_args()
    names = (args.old, args.new) if args.new else (f"HEAD:{args.old}", args.old)
    old, new = map(load, names)
    tests = [run.get("test") if "tries" in run else "search" if "mode" in run else None for run in (old, new)]
    if None in tests:
        raise SystemExit(f"{names[tests.index(None)]} was saved before results could be compared")
    if tests[0] != tests[1]:
        raise SystemExit(f"These are two different tests and can't be compared: {tests[0]} and {tests[1]}")
    sys.stdout.reconfigure(errors="replace")  # a reply can have characters that a Windows console doesn't know
    print("\n".join((compare if tests[0] == "search" else compare_chat)(old, new)))


if __name__ == "__main__":
    main()
