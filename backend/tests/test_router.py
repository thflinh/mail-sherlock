"""The router: which questions go to the agent, and the test that measures it."""

import asyncio
from types import SimpleNamespace
from typing import get_args

import agent_search
import chat
import pytest
from evals import harness, run_router_eval
from evals.run_task_eval import SavedAnswers

main = harness.import_main()


def intent(**fields) -> dict:
    return {**agent_search._fallback("x"), "mode": "answer", **fields}


@pytest.mark.parametrize(("kind", "agent"), [
    ("fact", False), ("topic", False), ("shown", False),
    ("list", True), ("count", True), ("newest", True), ("summary", True), ("to_do", True), ("several", True), ("action", True), ("unsure", True),
])
def test_the_kind_of_question_picks_the_path(kind, agent):
    assert chat.needs_agent(intent(kind=kind)) == agent


def test_every_kind_has_a_path():
    kinds = set(get_args(agent_search.Intent.model_fields["kind"].annotation))
    assert chat._AGENT_KINDS < kinds and kinds - chat._AGENT_KINDS - {"action"} == {"fact", "topic", "shown"}


@pytest.mark.parametrize("fields", [{"mode": "chitchat"}, {"needs_clarification": True}])
def test_nothing_to_look_up_never_needs_the_agent(fields):
    assert not chat.needs_agent(intent(kind="unsure", **fields))


@pytest.mark.parametrize("fields", [{"mode": "chitchat"}, {"mode": "find"}, {"needs_clarification": True}])
def test_an_action_always_goes_to_the_agent(fields):
    """Also "yes, do it", which looks like small talk."""
    assert chat.needs_agent(intent(kind="action", **fields)) and chat.is_action(intent(kind="action", **fields))
    assert not chat.is_action(intent(kind="unsure", **fields))


def test_without_claude_a_question_stays_on_the_quick_path():
    assert not chat.needs_agent(agent_search._fallback("How many unread emails do I have?"))
    assert not chat.is_action(agent_search._fallback("I paid the electric bill"))


class FakeClaude:
    """Gives every question the same kind."""

    def __init__(self, kind: str = "count"):
        self.kind, self.calls, self.messages = kind, [], self

    async def parse(self, **call):
        self.calls.append(call)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=agent_search.Intent(**intent(kind=self.kind)),
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


def test_the_test_counts_wrong_turns_and_a_second_run_is_free(monkeypatch, tmp_path):
    def run(claude) -> tuple[list[dict], SavedAnswers]:
        saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
        monkeypatch.setattr(agent_search, "_client", saved)
        return asyncio.run(run_router_eval.run_all()), saved

    claude = FakeClaude()
    rows, first = run(claude)
    paths = {path: [r for r in rows if r["path"] == path] for path in ("agent", "quick", "action", "either")}
    assert {path: len(found) for path, found in paths.items()} == {"agent": 52, "quick": 157, "action": 18, "either": 6}
    assert all(r["passed"] for r in paths["agent"] + paths["either"]) and not any(r["passed"] for r in paths["action"])
    # A message that is only an order number needs no Claude call and stays on the quick path.
    assert {r["question"] for r in paths["quick"] if r["passed"]} == {"LO-58213", "AR-4471"}
    follow_up = next(c for c in claude.calls if c["messages"][-1]["content"] == "and on Wednesday?")
    assert [m["role"] for m in follow_up["messages"]] == ["user", "assistant", "user"]

    again, second = run(None)
    assert again == rows and second.cost == 0 < first.cost


def test_only_a_question_for_an_action_may_count_as_one(monkeypatch):
    monkeypatch.setattr(agent_search, "_client", FakeClaude("action"))
    rows = asyncio.run(run_router_eval.run_all())
    assert {r["path"] for r in rows if r["passed"]} == {"action", "quick"}  # quick: the two order numbers, which Claude never sees
    assert [r["passed"] for r in rows if r["id"] in ("answered-lee", "bill-due", "q15-unread-jordan")] == [False] * 3


def test_a_follow_up_on_something_prepared_has_what_the_page_showed():
    history = {q["id"]: q["history"] for q in run_router_eval.questions()}
    assert "<draft>\nHi Jordan," in history["make-it-shorter"][1]["content"]
    assert "(On the page: a proposal to mark this as done: Return or renew Distributed Systems." in history["yes-do-it"][1]["content"]
    assert "(2) post your new office hours" in history["the-second-one"][1]["content"] and history["electric-bill"] == []
    # Each question of actions.jsonl that follows up on something has it.
    assert {q["id"] for q in run_router_eval.run_action_eval.load_questions() if "before" in q or q.get("daily")} == set(run_router_eval.EARLIER)


def test_what_claude_understands_differently_is_listed():
    rows = [{"id": i, "intent": intent(kind=kind, mode=mode)} for i, kind, mode in (("a", "fact", "answer"), ("b", "list", "find"), ("new", "action", "answer"))]
    before = [{"id": "a", "intent": intent(kind="fact", mode="answer")}, {"id": "b", "intent": intent(kind="count", mode="find")}]
    assert [line.split() for line in run_router_eval.changed(rows, before)] == [["b", "count,", "find", "->", "list,", "find"]]
