"""The agent looks things up, stops at its limits, and only shows and cites what the tools found."""

import asyncio
import json
from types import SimpleNamespace

import mail_agent
import mail_tools
import pytest
from anthropic.types.beta import BetaMessage
from evals import harness
from evals import run_everyday_eval as everyday
from evals.run_task_eval import SavedAnswers

main = harness.import_main()
EMAILS = everyday.load_emails()
BY_ID = {e["id"]: e for e in EMAILS}
QUESTIONS = {q["id"]: q for q in everyday.load_questions()}
TODAY = {"first_day": "2026-12-25", "last_day": "2026-12-25"}


def use(name: str, **given) -> dict:
    return {"type": "tool_use", "id": f"use-{name}-{len(json.dumps(given))}", "name": name, "input": given}


def text(words: str) -> dict:
    return {"type": "text", "text": words}


class FakeClaude:
    """Gives the next reply of a script for each request, and the last one again after that."""

    def __init__(self, *script: list[dict], stop_reason: str = "end_turn"):
        self.script, self.stop_reason, self.calls = script, stop_reason, []
        self.beta = SimpleNamespace(messages=self)

    async def create(self, **call) -> BetaMessage:
        self.calls.append(call)
        rounds = sum(isinstance(m["content"], list) for m in call["messages"] if m["role"] == "user")
        content = self.script[min(rounds, len(self.script) - 1)]
        if call.get("tool_choice") == {"type": "none"}:
            content = [text("That's all I found.")]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else self.stop_reason
        return BetaMessage.model_validate({
            "id": "msg", "type": "message", "role": "assistant", "model": call["model"], "content": content,
            "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 100}})

    def results(self) -> list[str]:
        """What the tools gave back, in the last request."""
        return [b["content"] if isinstance(b["content"], str) else b["content"][0]["text"]
                for m in self.calls[-1]["messages"] if m["role"] == "user" and isinstance(m["content"], list) for b in m["content"]]


@pytest.fixture
def ask(monkeypatch, tmp_path):
    def run(claude: FakeClaude, *messages: str, **given) -> list[dict]:
        monkeypatch.setattr(mail_agent, "_client", SavedAnswers(claude, tmp_path / f"{id(claude)}.jsonl", max_cost=1))
        turns = [{"role": ("user", "assistant")[i % 2], "content": m} for i, m in enumerate(messages or ("What's new?",))]

        async def scenario():
            async with everyday.mailbox(main) as db:
                return [e async for e in mail_agent.answer(db, harness.SESSION_ID, turns, -300, **given)]

        return asyncio.run(scenario())

    return run


def reply(events: list[dict]) -> str:
    """The text that stays on the page."""
    last = max((i for i, e in enumerate(events) if e["type"] == "tools"), default=-1)
    return "".join(e["text"] for e in events[last + 1:] if e["type"] == "token")


def test_looks_things_up_and_answers_with_sources(ask):
    claude = FakeClaude(
        [text("Let me look."), use("search_emails", words="eye exam moved")],
        [use("read_conversation", number=1)],
        [text("Your eye exam moved [1].")],
    )
    events = ask(claude, "When is my eye exam?")
    assert reply(events) == "Your eye exam moved."
    assert [[c["name"] for c in e["calls"]] for e in events if e["type"] == "tools"] == [["search_emails"], ["read_conversation"]]
    source = next(e for e in events if e["type"] == "citation")
    assert source["n"] == 1 and source["id"].startswith("eye-") and "eye exam" in source["quote"].lower()

    first = claude.calls[0]
    assert "name is Alex Rivera" in first["system"] and "Friday, December 25, 2026. It is 17:00" in first["system"]
    assert "Sat 2026-12-19" in first["system"] and "earlier replies" not in first["system"]
    # The question asks for nothing, so no email is in it yet. Later they come as tool results only.
    assert first["messages"] == [{"role": "user", "content": "When is my eye exam?"}]
    for call in claude.calls:
        assert call["system"] == first["system"] and call["tools"] == first["tools"]
    assert "eye-0" not in json.dumps(claude.calls[-1]), "Claude never gets an email's ID"


def test_each_round_starts_with_what_the_one_before_sent(ask):
    """Only then does the caching make it cheaper."""
    claude = FakeClaude([use("search_emails", words="eye exam moved")], [use("read_conversation", number=1)], [text("It moved.")])
    ask(claude)
    assert len(claude.calls) == 3 and all(c["cache_control"] == {"type": "ephemeral"} for c in claude.calls)
    for before, after in zip(claude.calls, claude.calls[1:]):
        assert after["messages"][:len(before["messages"])] == before["messages"]
        assert (after["system"], after["tools"]) == (before["system"], before["tools"])


def test_a_list_comes_from_the_database_and_not_from_claude(ask):
    right = everyday.matching(QUESTIONS["today"]["match"], EMAILS)
    looks = FakeClaude([use("list_emails", **TODAY)], [text("You got 6 emails today.")])
    assert "list" not in {e["type"] for e in ask(looks)}
    shows = FakeClaude([use("list_emails", **TODAY, show=True)], [text("Here is one of them.")])
    assert ask(shows)[-1] == {"type": "list", "ids": right, "count": len(right)}
    assert "The page shows" in shows.results()[0] and "The page shows" not in looks.results()[0]


def test_two_lists_become_one_newest_first(ask):
    claude = FakeClaude([use("list_emails", sender="priya", show=True), use("list_emails", sender="maya lin", show=True)], [text("Here they are.")])
    shown = ask(claude)[-1]
    assert {BY_ID[i]["from"].split()[0] for i in shown["ids"]} == {"Priya", "Maya"} and everyday.newest_first(shown["ids"], EMAILS)
    assert shown["count"] == len(shown["ids"]) == len(set(shown["ids"]))


def test_a_long_list_is_cut_but_its_count_is_real(ask, monkeypatch):
    monkeypatch.setattr(mail_tools, "LISTED", 3)
    unread = everyday.matching({"unread": True}, EMAILS)
    # The second list is part of the first one, and no email is counted twice.
    claude = FakeClaude([use("list_emails", unread=True, show=True), use("list_emails", unread=True, sender="priya", show=True)], [text("Here.")])
    assert ask(claude)[-1] == {"type": "list", "ids": unread[:3], "count": len(unread)}


def test_stops_after_the_last_round_and_says_so(ask):
    claude = FakeClaude([use("list_emails", **TODAY)])
    events = ask(claude)
    assert len(claude.calls) == mail_agent.ROUNDS + 1 and len(claude.results()) == mail_agent.ROUNDS
    assert ["tool_choice" in c for c in claude.calls] == [False] * mail_agent.ROUNDS + [True]
    assert reply(events) == "That's all I found." + mail_agent._LIMIT_NOTE


def test_stops_giving_email_text_at_the_limit_and_says_so(ask, monkeypatch):
    monkeypatch.setattr(mail_agent, "MAX_CHARS", 4000)
    claude = FakeClaude([use("list_emails", **TODAY)], [use("list_emails")], [use("list_emails", sender="priya")], [text("You got 6.")])
    events = ask(claude)
    first, too_long, short = claude.results()
    assert first.startswith("Emails that fit: 6") and too_long == mail_agent._NO_ROOM and short.startswith("Emails that fit: ")
    assert len(first) + len(short) <= 4000
    assert reply(events) == "You got 6." + mail_agent._LIMIT_NOTE


def test_only_cites_emails_the_tools_found(ask):
    claude = FakeClaude([use("list_emails", **TODAY)], [text("One [2]. Two [99]. Three [0]. Four [1, 2].")])
    events = ask(claude)
    today = everyday.matching(QUESTIONS["today"]["match"], EMAILS)
    assert [(e["n"], e["id"]) for e in events if e["type"] == "citation"] == [(1, today[1]), (2, today[0]), (1, today[1])]
    assert reply(events) == "One. Two. Three. Four."


def test_a_follow_up_starts_with_the_emails_on_the_page(ask):
    claude = FakeClaude([use("read_emails", numbers=[2])], [text("It's about photos [2].")])
    events = ask(claude, "Show me mail from Priya", "Here it is.", "What does the second one say?", shown=["priya-01", "maya-01"], open_id="xmas-06")
    assert "in this order: [1], [2]." in claude.calls[0]["system"] and "email [3] open" in claude.calls[0]["system"]
    assert "Your earlier replies" in claude.calls[0]["system"]
    assert [m["role"] for m in claude.calls[0]["messages"]] == ["user", "assistant", "user"]
    assert BY_ID["maya-01"]["subject"] in claude.results()[0]
    assert next(e for e in events if e["type"] == "citation")["id"] == "maya-01"


def test_the_second_one_can_come_from_the_same_email_as_the_first(ask):
    """The daily message lists an email again for each thing that comes from it."""
    def order(shown: list[str]) -> str:
        ask(claude := FakeClaude([text("Fine.")]), shown=shown)
        return next(line for line in claude.calls[0]["system"].split("\n") if line.startswith("The page showed"))

    assert "in this order: [1], [1], [2]. \"The second one\" is [1]." in order(["priya-01", "priya-01", "maya-01"])
    assert "in this order: [1], [2]. \"The second one\" is [2]." in order(["priya-01", "maya-01"])


def test_the_page_cannot_open_mail_that_is_out_of_reach(ask):
    claude = FakeClaude([use("read_emails", numbers=[1])], [text("It says hello [1].")])
    events = ask(claude, shown=["not-mine"])
    assert claude.results() == ["The app doesn't have this email anymore."]
    assert not [e for e in events if e["type"] == "citation"]


def test_a_wrong_input_goes_back_to_claude(ask):
    claude = FakeClaude([use("list_emails", first_day="last Monday")], [text("I couldn't look that up.")])
    assert reply(ask(claude)) == "I couldn't look that up." and "first_day" in claude.results()[0]


@pytest.mark.parametrize(("said", "stop_reason"), [([text("I can't")], "refusal"), ([], "end_turn"), ([text(" ")], "max_tokens")])
def test_an_unfinished_reply_is_an_error(ask, said, stop_reason):
    with pytest.raises(RuntimeError, match=stop_reason):
        ask(FakeClaude(said, stop_reason=stop_reason))


def test_every_question_runs_and_a_second_run_is_free(monkeypatch, tmp_path):
    def run(claude) -> tuple[list[dict], SavedAnswers]:
        saved = SavedAnswers(claude, tmp_path / "answers.jsonl", max_cost=1)
        monkeypatch.setattr(mail_agent, "_client", saved)
        return asyncio.run(everyday.run_all(main, ask=everyday.ask_agent)), saved

    thinking = {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"}
    claude = FakeClaude([thinking, use("list_emails", **TODAY, show=True)], [text("You got 6 emails.")])
    rows, first = run(claude)
    assert [r["id"] for r in rows] == list(QUESTIONS) and not any(r["error"] for r in rows)
    assert {r["id"] for r in rows if r["passed"]} == {"today", "count-today", "count-yesterday"}
    assert claude.calls[-1]["messages"][-2]["content"][0] == thinking, "Claude gets its own thinking back unchanged"

    again, second = run(None)
    assert again == rows and second.cost == 0 < first.cost and len(second.used) == len(first.used)
