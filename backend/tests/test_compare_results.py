"""Two runs of a chat test: how sure a score is, and when a new run is better or worse."""

import itertools
import json
import random
import subprocess
import sys

import pytest
from evals import compare_results, runs


def question(name: str, *passed: bool, about: str = "", text: str = "It was moved.") -> dict:
    return {"id": name, "question": f"What about {name}?", "about": about,
            "tries": [{"passed": p, "failed": [] if p else ["says it"], "text": text if p else "I don't know."} for p in passed]}


def result(questions: list[dict], **changes) -> dict:
    return {"run_at": "2026-12-28T12:00:00+00:00", "git_commit": "abc1234", "uncommitted_changes": False, "options": {}, "claude": [{"model": "claude-haiku-5-5"}],
            "test": "everyday", "tries": len(questions[0]["tries"]), "rules": 1, "questions": questions, **changes}


def two_runs(worse: int, better: int = 0, same: int = 40, about=lambda n: "") -> tuple[list[dict], list[dict]]:
    old = [question(f"q{n}", n >= better, about=about(n)) for n in range(worse + better + same)]
    new = [question(f"q{n}", not better <= n < better + worse, about=about(n)) for n in range(worse + better + same)]
    return old, new


# ── How sure it is ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("worse", "better", "says"), [
    (5, 0, "no clear difference"), (6, 0, "worse"), (0, 5, "no clear difference"), (0, 6, "better"), (0, 0, "no clear difference"),
    (7, 1, "no clear difference"), (8, 1, "worse"), (3, 3, "no clear difference"),
])
def test_one_try_for_each_question(worse, better, says):
    assert runs.verdict(*two_runs(worse, better)) == says


def test_questions_about_the_same_conversation_count_once():
    assert runs.verdict(*two_runs(6, about=lambda n: "t-acme" if n < 2 else "")) == "no clear difference"
    assert runs.verdict(*two_runs(7, about=lambda n: "t-acme" if n < 2 else "")) == "worse"
    assert runs.verdict(*two_runs(30, about=lambda n: "t-acme")) == "no clear difference"


def test_a_question_that_is_right_only_sometimes_counts_with_its_share():
    old = [question(f"q{n}", True, True, True) for n in range(10)]
    one_try_less = [question(f"q{n}", True, True, n >= 6) for n in range(10)]
    assert runs.verdict(old, one_try_less) == "worse" and runs.verdict(one_try_less, old) == "better"
    assert runs.verdict(old, [question(f"q{n}", True, True, n >= 5) for n in range(10)]) == "no clear difference"
    # One try and three tries.
    assert runs.verdict([question(f"q{n}", True) for n in range(10)], one_try_less) == "worse"


def test_the_chance_is_exact():
    """The same as going through every way to give the differences a plus or a minus."""
    some = random.Random(1)
    for _ in range(30):
        differences = [some.randint(-3, 3) for _ in range(9)]
        ways = [abs(sum(s * d for s, d in zip(signs, differences))) for signs in itertools.product((1, -1), repeat=9)]
        assert runs.chance(differences) == pytest.approx(sum(w >= abs(sum(differences)) for w in ways) / len(ways))


def test_every_total_has_a_margin():
    separate = [question(f"q{n}", n >= 4) for n in range(52)]
    assert runs.total(separate) == {"right": 48, "of": 52, "low": 0.818, "high": 0.97}  # as in any table for this interval
    assert runs.shown(runs.total(separate)) == "48/52     92%  (95% sure: 82% to 97%)"
    everything = runs.total([question(f"q{n}", True) for n in range(52)])
    assert everything["high"] == 1 and 0.92 < everything["low"] < 0.94  # full marks aren't certain either
    together = runs.total([question(f"q{n}", n >= 4, about="t-acme" if n < 4 else "") for n in range(52)])
    assert together["low"] < 0.818 and together["right"] == 48
    # The more tries agree, the surer it is. Three times the same answer isn't three questions.
    three = runs.total([question(f"q{n}", *[n >= 4] * 3) for n in range(52)])
    assert (three["low"], three["high"]) == (0.818, 0.97)


def test_the_margin_covers_the_real_share_about_95_times_in_100():
    some, covered = random.Random(2), 0
    for _ in range(1000):
        questions = [question(f"q{n}", some.random() < 0.8) for n in range(40)]
        t = runs.total(questions)
        covered += t["low"] <= 0.8 <= t["high"]
    assert 920 <= covered <= 980


# ── The report ────────────────────────────────────────────────────────────────


@pytest.fixture
def compare(monkeypatch, tmp_path, capsys):
    def command(old: dict, new: dict) -> str:
        paths = [tmp_path / name for name in ("old.json", "new.json")]
        for path, run in zip(paths, (old, new)):
            path.write_text(json.dumps(run), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["compare", *map(str, paths)])
        compare_results.main()
        return capsys.readouterr().out

    return command


def test_the_questions_that_changed_are_listed_with_both_replies(compare):
    old = result([question("today", True, True, True), question("sink", False, False, False), question("lee", True, True, True, text="Same 😀")])
    new = result([question("today", True, False, True), question("sink", True, True, True), question("lee", True, True, True, text="Same 😀")])
    said = compare(old, new)
    worse, better = said.index("Worse: today, 3/3 -> 2/3"), said.index("Better: sink, 0/3 -> 3/3")
    assert "What about today?" in said[worse:better] and said[worse:better].count("It was moved.") == 2  # once for each run
    assert "new  (wrong: says it)\n       I don't know." in said[worse:better]
    assert "lee" not in said and "warning" not in said
    assert "1 better, 1 worse, 1 the same: no clear difference" in said
    assert "code abc1234, claude-haiku-5-5, 3 tries" in said and "95% sure" in said


def test_the_verdict_is_in_the_report(compare):
    for changed, says in ((5, "no clear difference"), (6, "worse")):
        old, new = two_runs(changed)
        assert compare(result(old), result(new)).endswith(f"0 better, {changed} worse, 40 the same: {says}\n")


def test_only_shared_questions_are_compared(compare):
    old, new = two_runs(6)
    other = {**question("q0", False), "question": "Another question with the same name?"}
    said = compare(result(old), result([other, *new[1:], question("new", False)]))
    assert "warning: the runs have different questions. Only the 45 that are in both are compared (1 are only in the old run, 2 only in the new one)" in said
    assert "0 better, 5 worse, 40 the same: no clear difference" in said
    assert "verdict" not in compare(result(old), result([question("new", True)]))


def test_unfair_comparisons_come_with_a_warning(compare):
    old, new = two_runs(1)
    assert "scored with different rules (version 1 and 2)" in compare(result(old), result(new, rules=2))
    three = [{**q, "tries": q["tries"] * 3} for q in new]
    assert "warning: the questions were asked 1 and 3 times" in compare(result(old), result(three))


def test_other_results_cant_be_compared(compare):
    run = result([question("today", True)])
    with pytest.raises(SystemExit, match="two different tests"):
        compare(run, {**run, "test": "router"})
    with pytest.raises(SystemExit, match="old.json was saved before"):
        compare({"summary": {}, "questions": []}, run)


def test_one_file_is_compared_with_its_last_committed_version(monkeypatch, tmp_path, capsys):
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b.example", *args], cwd=tmp_path, check=True, capture_output=True)

    folder = tmp_path / "backend"
    (folder / "results").mkdir(parents=True)
    monkeypatch.chdir(folder)
    path = folder / "results" / "everyday.json"
    git("init")
    for passed in (False, True, False):
        path.write_text(json.dumps(result([question("today", passed)])), encoding="utf-8")
        git("add", "."), git("commit", "--allow-empty", "-m", "a run")
    path.write_text(json.dumps(result([question("today", True)])), encoding="utf-8")
    for args, says in ((["results/everyday.json"], "1 better, 0 worse"), (["HEAD~1:results/everyday.json", "results/everyday.json"], "0 better, 0 worse")):
        monkeypatch.setattr(sys, "argv", ["compare", *args])
        compare_results.main()
        assert says in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["compare", "results/other.json"])
    with pytest.raises(SystemExit, match="no results/other.json in HEAD"):
        compare_results.main()
