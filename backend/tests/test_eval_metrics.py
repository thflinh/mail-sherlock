"""Ranking metrics and the run comparison report."""

import math

import pytest
from evals import compare_results, harness


def test_relevant_email_first_scores_perfectly():
    m = harness.ranking_metrics(["a", "x", "y"], ["a"])
    assert m == {"first_rank": 1, "recall@5": 1.0, "recall@10": 1.0, "mrr": 1.0, "ndcg@10": 1.0}


def test_relevant_email_third():
    m = harness.ranking_metrics(["x", "y", "a"], ["a"])
    assert m["first_rank"] == 3 and m["mrr"] == pytest.approx(1 / 3, abs=1e-3)
    assert m["ndcg@10"] == 0.5  # 1/log2(4) over the ideal 1/log2(2)


def test_rank_seven_counts_for_recall_at_10_only():
    m = harness.ranking_metrics(["x1", "x2", "x3", "x4", "x5", "x6", "a"], ["a"])
    assert (m["recall@5"], m["recall@10"]) == (0.0, 1.0)


def test_missing_or_beyond_rank_depth_scores_zero():
    for ranking in ([], ["x"], [f"x{i}" for i in range(harness.RANK_DEPTH)] + ["a"]):
        m = harness.ranking_metrics(ranking, ["a"])
        assert m == {"first_rank": None, "recall@5": 0.0, "recall@10": 0.0, "mrr": 0.0, "ndcg@10": 0.0}


def test_two_relevant_emails_one_found():
    m = harness.ranking_metrics(["a", "x"], ["a", "b"])
    assert m["recall@5"] == 0.5
    assert m["ndcg@10"] == pytest.approx(1 / (1 + 1 / math.log2(3)), abs=1e-3)


def _row(qid, passed, rank=None, facts=None, prompt=None):
    metrics = None if rank is None else {"first_rank": rank or None}
    return {"id": qid, "passed": passed, "metrics": metrics, "facts_found": facts, "facts_in_prompt": prompt}


def test_compare_reports_fixes_regressions_and_rank_moves():
    old = {"summary": {"passed": 2}, "questions": [
        _row("q1", True, rank=1), _row("q2", False, rank=4, facts=[False]), _row("q3", True), _row("gone", True)]}
    new = {"summary": {"passed": 2, "ranking": {"all": {"mrr": 0.5}}}, "questions": [
        _row("q1", False, rank=0), _row("q2", True, rank=1, facts=[True]), _row("q3", True, rank=2, facts=[True]),
        _row("q4", True)]}
    lines = compare_results.compare(old, new)
    text = "\n".join(lines)
    assert "q1: REGRESSED, rank 1 -> -" in text
    assert "q2: fixed, rank 4 -> 1, facts 0/1 -> 1/1" in text
    assert "q3" not in text  # the old run didn't measure rank or facts: not a change
    assert "q4: added" in text and "gone: removed" in text
    assert any(line.startswith("MRR") and "n/a" in line for line in lines)  # old run predates the metric


def test_compare_reports_facts_that_now_reach_the_prompt():
    old = {"summary": {"facts_in_prompt": {"found": 0}}, "questions": [_row("q1", True, facts=[True], prompt=[False])]}
    new = {"summary": {"facts_in_prompt": {"found": 1}}, "questions": [_row("q1", True, facts=[True], prompt=[True])]}
    lines = compare_results.compare(old, new)
    assert "  q1: facts in prompt 0/1 -> 1/1" in lines
    assert any(line.startswith("facts in prompt") and line.endswith("+1") for line in lines)
