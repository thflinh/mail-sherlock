"""The chat with the agent: who answers a question, what the page gets, and what follow-ups count in."""

import asyncio
import json
from datetime import timedelta

import agent
import agent_search
import mail_agent
import pytest
from chat import ChatRequest, _conversation_search_key, chat_stream
from evals import harness
from evals import run_everyday_eval as everyday
from evals.run_task_eval import SavedAnswers
from test_chat_replies import FakeClaude as QuickClaude
from test_chat_replies import meta, text
from test_mail_agent import EMAILS, QUESTIONS, TODAY, FakeClaude, use
from test_mail_agent import text as said

main = harness.import_main()
UNREAD = everyday.matching({"unread": True}, EMAILS)
LIST_UNREAD = [use("list_emails", unread=True, show=True)]


@pytest.fixture
def chat(monkeypatch, tmp_path):
    """Send messages one after the other, as the page does. Each is (question, intent, extra fields of the request)."""
    def run(claude: FakeClaude, *turns: tuple, quick: QuickClaude | None = None, before=None, history=(),
            mail_since=None) -> list[list[dict]]:
        intents = {question: fields for question, fields, *_ in turns}

        async def understand(question, history=None, today=None, **_):
            return {**agent_search._fallback(question), "mode": "answer", **intents[question]}

        monkeypatch.setattr("chat.understand_query_async", understand)
        monkeypatch.setattr(agent, "_client", quick or QuickClaude())
        monkeypatch.setattr(mail_agent, "_client", SavedAnswers(claude, tmp_path / f"{id(claude)}.jsonl", max_cost=1))

        async def scenario():
            replies, messages, context = [], list(history), None
            async with everyday.mailbox(main) as db:
                if before:
                    await before(db)
                for question, _, *extra in turns:
                    messages.append({"role": "user", "content": question})
                    req = ChatRequest(**{"messages": messages, "context": context, "utc_offset": -300, **(extra[0] if extra else {})})
                    events = [json.loads(e.removeprefix("data: ")) async for e in chat_stream(db, req, harness.SESSION_ID, mail_since)]
                    replies.append(events)
                    messages.append({"role": "assistant", "content": text(harness.on_page(events))})
                    context = next((e["context"] for e in reversed(events) if "context" in e), None)
            return replies

        return asyncio.run(scenario())

    return run


def cards(events: list[dict]) -> list[str]:
    return [r["id"] for r in meta(events)["results"]]


def steps(events: list[dict]) -> list[str]:
    return [e["done"] for e in events if e["type"] == "status"]


def test_a_list_shows_every_email_and_the_real_count(chat):
    [events] = chat(FakeClaude([said("Let me look."), *LIST_UNREAD], [said("Here they are.")]), ("Show my unread emails", {"kind": "list"}))
    assert [e["type"] for e in events] == ["thinking", "token", "status", "token", "meta", "done"]
    assert events[2]["text"] == "Looking through your mail" and text(harness.on_page(events)) == "Here they are."
    assert len(UNREAD) > 5 and cards(events) == UNREAD
    assert meta(events)["mode"] == "find" and meta(events)["total"] == len(UNREAD)
    assert meta(events)["context"]["result_ids"] == UNREAD and meta(events)["context"]["active_email_id"] is None
    assert not {"body", "to", "owner_session"} & set(meta(events)["results"][0])


def test_an_answer_shows_the_emails_it_cites(chat):
    script = [use("list_emails", **TODAY)], [said("One [1]."), use("get_tasks")], [said("Two [2]. One [1]. Two [2].")]
    [events] = chat(FakeClaude(*script), ("What did I get today?", {"kind": "summary"}))
    today = everyday.matching(QUESTIONS["today"]["match"], EMAILS)
    assert steps(events) == ["Looked through your mail", "Checked your tasks"]
    assert text(harness.on_page(events)) == "Two. One. Two."
    assert meta(events)["mode"] == "answer" and cards(events) == [today[1], today[0]]  # in the order of their numbers
    assert meta(events)["context"]["result_ids"] == [today[1], today[0]] and meta(events)["context"]["active_email_id"] is None
    assert events[-1] == {"type": "done"}

    [events] = chat(FakeClaude(script[0], [said("One [1].")]), ("What is new?", {"kind": "newest"}))
    assert meta(events)["context"]["active_email_id"] == today[0]


def test_the_page_gets_each_step_of_the_agent(chat):
    """Also of look-ups that run at the same time, and of one that Claude called in a wrong way."""
    script = [use("search_emails", words="rent"), use("read_emails", numbers=[1])], [use("read_emails", numbers="all")], [said("Done.")]
    [events] = chat(FakeClaude(*script), ("What about my rent?", {"kind": "summary"}))
    assert [e["text"] for e in events if e["type"] == "status"] == ["Searching for “rent”", "Reading 1 email", "Reading emails"]
    assert steps(events) == ["Searched for “rent”", "Read 1 email", "Read emails"]


def test_the_page_gets_the_steps_of_the_quick_path_too(chat):
    [found, answered] = chat(FakeClaude(), ("Emails about the poster", {"mode": "find"}), ("When is the poster session?", {}))
    assert steps(found) == ["Searched your mail"]
    assert steps(answered) == ["Searched your mail", "Read 5 emails"]
    assert meta(harness.on_page(answered))["results"] and text(answered)  # the steps come before the reply


def test_the_agent_gets_the_conversation_without_the_pages_greeting(chat):
    claude = FakeClaude(LIST_UNREAD, [said("Here.")])
    greeting = [{"role": "assistant", "content": "Hi! I'm your Sherlock assistant."}, {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": ""}]
    chat(claude, ("Show my unread emails", {"kind": "list"}), history=greeting)
    assert claude.calls[0]["messages"] == [{"role": "user", "content": "Hello"}, {"role": "user", "content": "Show my unread emails"}]


# ── Follow-ups ────────────────────────────────────────────────────────────────


def test_the_last_one_is_the_last_of_the_whole_list(chat):
    quick = QuickClaude()
    _, events = chat(FakeClaude(LIST_UNREAD, [said("Here.")]), ("Show my unread emails", {"kind": "list"}),
                     ("What does the last one say?", {"kind": "shown", "uses_prior_context": True, "context_ref": "last"}), quick=quick)
    assert meta(events)["context"]["active_email_id"] == UNREAD[-1] and len(quick.calls) == 1
    assert meta(events)["context"]["result_ids"] == UNREAD  # an answer about one email keeps the list


@pytest.mark.parametrize("shown", [5, 6])
def test_summarize_them_covers_a_list_of_any_length(chat, shown):
    """The quick path reads 5 emails, and would leave out the others without saying so."""
    claude, quick = FakeClaude([use("read_emails", numbers=[shown])], [said("All of it [1].")]), QuickClaude()
    context = {"result_ids": UNREAD[:shown], "search_key": _conversation_search_key(5, None)}
    chat(claude, ("Summarize them", {"mode": "summarize", "kind": "shown", "uses_prior_context": True, "context_ref": "all"},
                  {"context": context}), quick=quick)
    assert (len(claude.calls), len(quick.calls)) == ((0, 1) if shown == 5 else (2, 0))
    if claude.calls:
        assert "in this order: [1], [2], [3], [4], [5], [6]." in claude.calls[0]["system"]


def test_a_follow_up_on_a_count_goes_back_to_the_agent(chat):
    """The reply showed no emails, so the quick path would search all mail instead."""
    count = {"kind": "count"}, {"kind": "shown", "uses_prior_context": True}
    claude, quick = FakeClaude([use("list_emails", unread=True)], [said("You have 8.")]), QuickClaude()
    first, _ = chat(claude, ("How many are unread?", count[0]), ("Are any from my bank?", count[1]), quick=quick)
    assert cards(first) == [] and meta(first)["total"] is None and len(claude.calls) == 4 and not quick.calls
    # With an email open, "it" is that one, but "them" isn't.
    chat(claude, ("When is it due?", count[1], {"active_email_id": UNREAD[0]}), quick=quick)
    assert len(claude.calls) == 4 and len(quick.calls) == 1
    chat(claude, ("Are any of them bills?", {**count[1], "context_ref": "all"}, {"active_email_id": UNREAD[0]}), quick=quick)
    assert len(claude.calls) == 6 and len(quick.calls) == 1


def test_a_request_with_filters_stays_on_the_quick_path(chat):
    claude, quick = FakeClaude([said("Hi.")]), QuickClaude()
    chat(claude, ("Everything from Maya", {"kind": "list"}, {"filters": {"unread_only": True}}), quick=quick)
    assert not claude.calls and len(quick.calls) == 1


# ── Limits and failures ───────────────────────────────────────────────────────


def test_a_failed_look_up_is_an_error_without_details(chat):
    [events] = chat(FakeClaude([said("I can't")], stop_reason="refusal"), ("What did I miss?", {"kind": "summary"}))
    assert events[-1]["type"] == "error" and "refusal" not in events[-1]["detail"] and "meta" not in {e["type"] for e in events}


def test_during_a_long_sync_claude_knows_which_mail_is_there(chat):
    claude, usual = FakeClaude([said("Here.")]), FakeClaude([said("Here.")])
    turn = ("Show my unread emails", {"kind": "list"})
    chat(claude, turn, mail_since=everyday.NOW - timedelta(days=2))
    chat(usual, turn)
    [line] = set(claude.calls[0]["system"].split("\n")) - set(usual.calls[0]["system"].split("\n"))
    assert "All mail since Wed 2026-12-23 17:00 is there" in line  # on the user's clock


def test_the_daily_limit_is_said_and_costs_nothing(chat, monkeypatch):
    monkeypatch.setattr(mail_agent, "QUESTIONS_PER_DAY", 1)
    claude, quick = FakeClaude(LIST_UNREAD, [said("Here.")]), QuickClaude()
    turns = [(question, {"kind": "list"}) for question in ("Show my unread emails", "And again")]
    first, second, third = chat(claude, *turns, ("When is my eye exam?", {"kind": "fact"}), quick=quick)
    assert cards(first) == UNREAD and len(claude.calls) == 2
    assert "that's the limit" in text(second) and cards(second) == [] and second[-1]["type"] == "done"
    assert meta(second)["context"]["result_ids"] == UNREAD  # the list is still on the page
    assert text(third) and len(quick.calls) == 1, "a question about one email still works"


def test_questions_are_counted_for_each_user_and_day(monkeypatch):
    monkeypatch.setattr(mail_agent, "QUESTIONS_PER_DAY", 3)

    async def scenario():
        async with everyday.mailbox(main) as db:
            accounts = db["gmail_accounts"]
            await accounts.insert_one({"email": "someone@example.com", "owner_session": "someone-else"})
            mine = EMAILS[0]["account"]
            at_once = await asyncio.gather(*(mail_agent.count_question(db, mine) for _ in range(5)))
            other = await mail_agent.count_question(db, "someone@example.com")
            yesterday = f"{everyday.NOW - timedelta(days=1):%Y-%m-%d}"
            await accounts.update_one({"email": mine}, {"$set": {"agent_questions.day": yesterday}})
            return at_once, other, await mail_agent.count_question(db, mine), await accounts.find_one({"email": mine})

    at_once, other, next_day, saved = asyncio.run(scenario())
    assert at_once == [True] * 3 + [False] * 2 and other and next_day
    assert saved["agent_questions"] == {"day": f"{everyday.NOW:%Y-%m-%d}", "used": 1}
