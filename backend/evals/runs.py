"""What the chat tests share: several tries of each question, the scores with their margin, and the comparison of two runs.

The result of a chat test has, after where it comes from (see harness.save_result):
test, tries, rules   its name, how often each question was asked, and the version of its scoring rules
summary              the total, and one for each group of questions, see total()
questions            for each one: id, question, about, and for each try passed, failed (the reasons), and text (the reply)

`about` names the conversations that a question is about. Questions about the same ones tend to go wrong together, so they
count as one group when the margin is worked out, and in a comparison.
"""

from __future__ import annotations

import argparse
import math
from collections import Counter, defaultdict
from pathlib import Path

from evals import harness
from evals.run_task_eval import TRY, SavedAnswers

SURE = 1.96  # standard errors, for 95%
CHANCE = 0.05  # how likely a difference may be without a reason


def add_options(parser: argparse.ArgumentParser, test: str, max_cost: float) -> None:
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--tries", type=int, default=1, help="how often each question is asked. 3 before a release")
    parser.add_argument("--out", type=Path, default=harness.RESULTS / f"{test}.json", help="where the result is written")
    parser.add_argument("--max-cost", type=float, help=f"dollars, for one run. Without it, {max_cost} for each try")


def saved_answers(client, args: argparse.Namespace, max_cost: float) -> SavedAnswers:
    return SavedAnswers(client, args.answers, args.max_cost if args.max_cost is not None else max_cost * args.tries)


async def repeat(run, tries: int, same: tuple[str, ...], conversations: dict[str, str]) -> list[dict]:
    """Ask all questions `tries` times. `run` gives one row for each question, and `same` are its fields that no try changes."""
    rows = []
    for n in range(1, tries + 1):
        TRY.set(n)
        rows.append(await run())
    return [{**{k: of_one[0][k] for k in same}, "about": conversations.get(of_one[0]["id"], ""),
             "tries": [{k: v for k, v in r.items() if k not in same} for r in of_one]}
            for of_one in zip(*rows, strict=True)]


def about(ids: list[str], emails: list[dict]) -> str:
    """The conversations of these emails."""
    threads = {e["id"]: e["thread"] for e in emails}
    return " ".join(sorted({threads[i] for i in ids}))


# ── Scores ────────────────────────────────────────────────────────────────────


def right_tries(q: dict) -> int:
    return sum(t["passed"] for t in q["tries"])


def share(q: dict) -> float:
    return right_tries(q) / len(q["tries"])


def _groups(questions: list[dict]) -> list[list[dict]]:
    groups = defaultdict(list)
    for q in questions:
        groups[q["about"] or f"only {q['id']}"].append(q)
    return list(groups.values())


def total(questions: list[dict]) -> dict:
    """How many are right, where a question counts with its share of right tries, and between which shares it is with 95%.

    This is a Wilson interval, which also fits few questions and scores near 100%. It takes as many questions as would vary as
    much as these groups do.
    """
    n, groups = len(questions), _groups(questions)
    right = sum(map(share, questions))
    p = right / n
    spread = sum(sum(share(q) - p for q in group) ** 2 for group in groups)
    if spread > 1e-9:
        # Never more than all tries: those that agree with each other don't show that other questions would too.
        size = min(n * n * p * (1 - p) / spread, n * len(questions[0]["tries"]))
    else:
        size = len(groups)
    z = SURE ** 2 / size
    middle, half = (p + z / 2) / (1 + z), math.sqrt(p * (1 - p) * z + z * z / 4) / (1 + z)
    return {"right": round(right, 2), "of": n, "low": round(max(middle - half, 0), 3), "high": round(min(middle + half, 1), 3)}


def shown(t: dict) -> str:
    return f"{t['right']:g}/{t['of']}".ljust(9) + f"{t['right'] / t['of']:4.0%}  (95% sure: {t['low']:.0%} to {t['high']:.0%})"


def summary(questions: list[dict], by: str) -> dict:
    groups = defaultdict(list)
    for q in questions:
        groups[q[by]].append(q)
    return {"all": total(questions), **{name: total(some) for name, some in groups.items()}}


def mark(q: dict) -> str:
    """How a question did, for the list that a test prints."""
    right, of = right_tries(q), len(q["tries"])
    if of > 1:
        return f"{right}/{of} "
    return "ok  " if right else "FAIL"


def reasons(q: dict) -> str:
    return "; ".join(dict.fromkeys(reason for t in q["tries"] for reason in ([t["error"]] if t.get("error") else t["failed"])))


def print_totals(result: dict) -> None:
    print()
    for name in (*(n for n in result if n != "all"), "all"):
        print(f"{name:<{max(map(len, result))}}  {shown(result[name])}")


def save(args: argparse.Namespace, start: dict, claude: SavedAnswers, test: str, rules: int, by: str, questions: list[dict], **more) -> dict:
    """Print the scores and the cost, and write the result."""
    result = summary(questions, by)
    print_totals(result)
    print(f"\n{len(claude.used)} Claude calls, ${claude.price:.4f} in total. This run cost ${claude.cost:.4f}.")
    options = {k: v for k, v in vars(args).items() if k != "tries"}
    harness.save_result(args.out, start, options, claude, test=test, tries=args.tries, rules=rules, summary=result, **more, questions=questions)
    return result


# ── Two runs ──────────────────────────────────────────────────────────────────


def chance(differences: list[int]) -> float:
    """How likely a difference at least this big is if both runs are equally good.

    Then each group could just as well have changed the other way. So this counts all ways to give the differences a plus or a
    minus, and how many of them add up to at least as much. It is exact, also for a few questions.
    """
    ways = {0: 1}  # how many ways lead to each sum
    for d in filter(None, differences):
        longer = Counter()
        for s, n in ways.items():
            longer[s + d] += n
            longer[s - d] += n
        ways = longer
    return sum(n for s, n in ways.items() if abs(s) >= abs(sum(differences))) / sum(ways.values())


def verdict(old: list[dict], new: list[dict]) -> str:
    """Is `new` better than `old`? Both have the same questions."""
    parts = math.lcm(len(old[0]["tries"]), len(new[0]["tries"]))  # so that shares can be added up without rounding
    before = {q["id"]: right_tries(q) * parts // len(q["tries"]) for q in old}
    differences = [sum(right_tries(q) * parts // len(q["tries"]) - before[q["id"]] for q in group) for group in _groups(new)]
    if chance(differences) >= CHANCE:
        return "no clear difference"
    return "better" if sum(differences) > 0 else "worse"
