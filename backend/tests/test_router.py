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
    ("list", True), ("count", True), ("newest", True), ("summary", True), ("to_do", True), ("several", True), ("unsure", True),
])
def test_the_kind_of_question_picks_the_path(kind, agent):
    assert chat.needs_agent(intent(kind=kind)) == agent


def test_every_kind_has_a_path():
    kinds = set(get_args(agent_search.Intent.model_fields["kind"].annotation))
    assert chat._AGENT_KINDS < kinds and kinds - chat._AGENT_KINDS == {"fact", "topic", "shown"}


@pytest.mark.parametrize("fields", [{"mode": "chitchat"}, {"needs_clarification": True}])
def test_nothing_to_look_up_never_needs_the_agent(fields):
    assert not chat.needs_agent(intent(kind="unsure", **fields))


def test_without_claude_a_question_stays_on_the_quick_path():
    assert not chat.needs_agent(agent_search._fallback("How many unread emails do I have?"))


class FakeClaude:
    """Calls every question a count."""

    def __init__(self):
        self.calls, self.messages = [], self

    async def parse(self, **call):
        self.calls.append(call)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=agent_search.Intent(**intent(kind="count")),
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


def test_the_test_counts_wrong_turns_and_a_second_run_is_free(monkeypatch, tmp_path):
    def run(claude) -> tuple[list[dict], SavedAnswers]:
        saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
        monkeypatch.setattr(agent_search, "_client", saved)
        return asyncio.run(run_router_eval.run_all()), saved

    claude = FakeClaude()
    rows, first = run(claude)
    paths = {path: [r for r in rows if r["path"] == path] for path in ("agent", "quick", "either")}
    assert {path: len(found) for path, found in paths.items()} == {"agent": 52, "quick": 157, "either": 4}
    assert all(r["passed"] for r in paths["agent"] + paths["either"])
    # A message that is only an order number needs no Claude call and stays on the quick path.
    assert {r["question"] for r in paths["quick"] if r["passed"]} == {"LO-58213", "AR-4471"}
    follow_up = next(c for c in claude.calls if c["messages"][-1]["content"] == "and on Wednesday?")
    assert [m["role"] for m in follow_up["messages"]] == ["user", "assistant", "user"]

    again, second = run(None)
    assert again == rows and second.cost == 0 < first.cost
