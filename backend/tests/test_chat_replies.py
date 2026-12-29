"""Chat replies: failures are shown, follow-ups use the right email, and Claude gets what it needs."""

import asyncio
import contextlib
import json
import re
import threading
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import agent
import agent_search
import anthropic
import claude
import labels
import pytest
from chat import ChatRequest, _conversation_search_key, chat_stream
from evals import harness
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
EMAILS = harness.load_emails()
BODIES = {e["id"]: e.get("text") or e["html"] for e in EMAILS}
FAIL = RuntimeError("503 from Claude")


class FakeClaude:
    """Stands in for the async Claude client and records each call.

    Each streamed reply plays the next script: pieces of text, or an exception to raise at that point.
    """

    def __init__(self, *scripts):
        self.scripts, self.calls = list(scripts), []
        self.messages = self

    @contextlib.asynccontextmanager
    async def stream(self, **call):
        self.calls.append(call)
        script = self.scripts.pop(0) if self.scripts else ["Fine."]

        async def text_stream():
            for piece in script:
                if isinstance(piece, Exception):
                    raise piece
                yield piece

        async def get_final_message():
            return SimpleNamespace(stop_reason="end_turn")

        yield SimpleNamespace(text_stream=text_stream(), get_final_message=get_final_message)

    async def parse(self, **call):
        self.calls.append(call)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=None)


@pytest.fixture(autouse=True)
def whole_mailbox():
    with harness.mail_window():
        yield


@pytest.fixture
def chat(monkeypatch):
    """Send one message through the real chat path on the synthetic mailbox; returns the events."""
    db = AsyncMongoMockClient()["test"]
    asyncio.run(harness.ingest(main, db, EMAILS, datetime.now(UTC)))

    def send(question, intent=None, claude=None, mail_since=None, **request):
        async def understand(text, history=None, today=None, **_):
            assert today == req.today
            return {**agent_search._fallback(text), **(intent or {})}

        monkeypatch.setattr("chat.understand_query_async", understand)
        monkeypatch.setattr(agent, "_client", claude or FakeClaude())
        req = ChatRequest(messages=[{"role": "user", "content": question}], **request)

        async def events():
            return [json.loads(e.removeprefix("data: ")) async for e in chat_stream(db, req, harness.SESSION_ID, mail_since)]

        return asyncio.run(events())

    return send


def text(events: list[dict]) -> str:
    return "".join(e["text"] for e in events if e["type"] == "token")


def meta(events: list[dict]) -> dict:
    return next(e for e in events if e["type"] == "meta")


# ── Failures ──────────────────────────────────────────────────────────────────


def test_a_reply_that_fails_before_it_starts_is_retried_once(chat):
    events = chat("Find my refund", claude=FakeClaude([FAIL], ["Here is ", "your refund."]))
    assert text(events) == "Here is your refund."
    assert events[-1]["type"] == "done"


@pytest.mark.parametrize("script", [[FAIL], []], ids=["raises", "sends-nothing"])
def test_no_reply_from_claude_is_an_error_not_a_blank_message(chat, script):
    fake = FakeClaude(script, script)
    events = chat("Find my refund", claude=fake)
    assert len(fake.calls) == 2
    assert text(events) == ""
    assert meta(events)["results"]  # the emails were found, so the page can still list them
    assert events[-1]["type"] == "error" and events[-1]["detail"]


def test_a_reply_that_fails_halfway_is_not_answered_twice(chat):
    fake = FakeClaude(["The interview is on", FAIL], ["The interview is on Tuesday."])
    events = chat("When is my interview?", {"mode": "answer"}, claude=fake)
    assert text(events) == "The interview is on"
    assert events[-1]["type"] == "error"


def test_chitchat_shows_an_error_too(chat):
    events = chat("Hello", {"mode": "chitchat"}, claude=FakeClaude([FAIL], [FAIL]))
    assert events[-1]["type"] == "error"


def test_a_failed_search_ends_in_an_error_without_internal_details(chat, monkeypatch):
    def broken(_texts):
        raise RuntimeError("mongodb+srv://user:password@cluster")

    monkeypatch.setattr("search.encode", broken)
    events = chat("Find my refund")
    assert [e["type"] for e in events] == ["thinking", "status", "error"]
    assert "mongodb" not in events[-1]["detail"]


def test_a_missing_clarifying_question_is_not_sent_as_null(chat):
    events = chat("that one", {"needs_clarification": True, "clarifying_question": None})
    assert text(events) and meta(events)["clarification"]


# ── Follow-ups ────────────────────────────────────────────────────────────────

LIST = ["news-01", "acme-05", "acme-04"]


def shown(ids=LIST, active=None) -> dict:
    """The context the page echoes back after a reply that listed `ids`."""
    return {"result_ids": ids, "active_email_id": active, "mode": "find",
            "search_key": _conversation_search_key(5, None)}


def test_the_page_can_send_a_replys_context_straight_back(chat):
    first = meta(chat("Show my Acme Robotics emails"))
    context = first["context"]
    assert context["result_ids"] == [r["id"] for r in first["results"]]
    second = chat("What does the second one say?", {"mode": "answer", "uses_prior_context": True,
                                                    "context_ref": "second"}, context=context)
    assert meta(second)["context"]["active_email_id"] == first["results"][1]["id"]


@pytest.mark.parametrize("mode", ["answer", "extract", "summarize"])
def test_an_ordinal_picks_that_email_in_every_mode(chat, mode):
    intent = {"mode": mode, "uses_prior_context": True, "context_ref": "second"}
    reply = meta(chat("the second one", intent, context=shown(), active_email_id="acme-04"))
    assert reply["context"]["active_email_id"] == "acme-05"
    assert reply["results"][0]["id"] == "acme-05"


def test_the_one_that_fits_is_found_among_the_emails_shown(chat):
    """No ordinal and nothing open: "the onsite one" is a description, not the top result."""
    context = meta(chat("Show my Acme Robotics emails"))["context"]
    assert "acme-05" in context["result_ids"][1:]
    intent = {"mode": "answer", "uses_prior_context": True, "search_query": "onsite visit final round"}
    reply = meta(chat("What does the onsite one say?", intent, context=context))
    assert reply["context"]["active_email_id"] == "acme-05"
    # The dental reminder fits this better than anything shown, but it wasn't shown.
    intent["search_query"] = "dental cleaning appointment reminder"
    reply = meta(chat("And the appointment one?", intent, context=context))
    assert reply["context"]["active_email_id"] in context["result_ids"]


FOLLOW_UP = {"mode": "answer", "uses_prior_context": True, "context_ref": "active"}


def test_a_follow_up_moves_on_only_when_another_email_is_clearly_better(chat, monkeypatch):
    """After "what did I pay for the monitor?", "is it coming today?" needs the delivery email."""
    def answered_from(discussed: str, scores: dict[str, float], **request) -> str:
        monkeypatch.setattr("search.rank_emails", lambda _query, _vec, emails, _chunks: [
            (scores.get(e["id"], 0.0), "") for e in emails])
        reply = meta(chat("Is it coming today?", {**FOLLOW_UP, **request.pop("intent", {})},
                          context=shown(active=discussed), **request))
        assert reply["results"][0]["id"] == reply["context"]["active_email_id"]
        return reply["context"]["active_email_id"]

    assert answered_from("order-04", {"order-05": 1.0, "order-04": 0.85}) == "order-05"
    assert answered_from("order-04", {"order-05": 1.0, "order-04": 0.95}) == "order-04"  # a look-alike
    assert answered_from("lease-old", {"order-05": 1.0}) == "order-05"  # expired since it was discussed
    # An open email, or a request about the email itself, stays put whatever scores best.
    assert answered_from("order-04", {"order-05": 1.0}, active_email_id="order-04") == "order-04"
    assert answered_from("order-04", {"order-05": 1.0}, intent={"mode": "summarize"}) == "order-04"


def test_replies_are_written_for_the_rewritten_question(chat):
    question = "How much is the signing bonus at Bluefin Labs?"
    for mode in ("answer", "extract", "summarize", "find"):
        fake = FakeClaude()
        chat("And the bonus?", {"mode": mode, "question": question, "search_query": "bluefin offer bonus"}, claude=fake)
        assert question in fake.calls[0]["messages"][0]["content"], mode


def test_summarize_them_covers_every_email_shown(chat):
    intent = {"mode": "summarize", "uses_prior_context": True, "context_ref": "all"}
    fake = FakeClaude()
    reply = meta(chat("Summarize them", intent, claude=fake, context=shown(), active_email_id="acme-04"))
    assert [r["id"] for r in reply["results"]] == LIST
    assert fake.calls[0]["messages"][0]["content"].count("--- Email") == 3
    assert reply["context"]["active_email_id"] is None


def test_an_email_behind_two_things_is_summarized_once(chat):
    """The daily message lists an email again for each thing that comes from it."""
    intent = {"mode": "summarize", "uses_prior_context": True, "context_ref": "all"}
    fake = FakeClaude()
    reply = meta(chat("Summarize them", intent, claude=fake, context=shown(["acme-05", "acme-05", "acme-04"])))
    assert [r["id"] for r in reply["results"]] == ["acme-05", "acme-04"]
    assert fake.calls[0]["messages"][0]["content"].count("--- Email") == 2
    assert reply["context"]["result_ids"] == ["acme-05", "acme-05", "acme-04"]


def test_ordinals_count_in_the_list_the_user_last_saw(chat):
    """Answers don't show a list, so they must not replace the one "the second one" counts in."""
    asked = meta(chat("When is my dental appointment?", {"mode": "answer"}, context=shown()))
    assert asked["context"]["active_email_id"] == "dental-01"
    assert asked["context"]["result_ids"] == LIST
    alone = meta(chat("When is my dental appointment?", {"mode": "answer"}))
    assert alone["context"]["result_ids"] == ["dental-01"]


def test_the_email_named_is_the_one_the_answer_came_from(chat):
    """The open email is used even when search doesn't return it, and the reply has to say so."""
    fake = FakeClaude()
    reply = meta(chat("What does the refund say?", {"mode": "answer", "search_query": "refund order"},
                      claude=fake, active_email_id="parking-01"))
    assert "Parking permit renewal reminder" in fake.calls[0]["messages"][0]["content"]
    assert reply["context"]["active_email_id"] == "parking-01"
    assert reply["results"][0]["id"] == "parking-01"


# ── Which emails a reply uses ─────────────────────────────────────────────────


def prompt(chat, question, intent, **request) -> tuple[str, dict]:
    fake = FakeClaude()
    reply = meta(chat(question, intent, claude=fake, **request))
    return fake.calls[0]["messages"][0]["content"], reply


def test_a_reply_can_use_several_emails(chat):
    for mode in ("answer", "extract"):
        text, reply = prompt(chat, "When is the plumber coming for the kitchen sink?", {"mode": mode})
        assert "Wednesday between 1 and 3 PM" in text and "Friday between 9 and 11 AM" in text
        assert re.findall(r"^\[(\d)\] Email from: ", text, re.MULTILINE) == list("12345")
        assert "Email from: you | Date: " in text  # the user's own messages
        assert reply["context"]["active_email_id"] == reply["results"][0]["id"]
        assert len(reply["results"]) == 5 and not any("body" in r for r in reply["results"])


@pytest.mark.parametrize("mode", ["find", "answer", "summarize", "extract"])
def test_words_like_today_reach_claude_as_dates(chat, mode):
    sent = datetime.now(UTC) - timedelta(days=1) + timedelta(hours=14)  # order-05, on the clock of a user far in the east
    follow_up = {"uses_prior_context": True, "context_ref": "all" if mode == "summarize" else "first"}
    for intent, request in (({}, {}), (follow_up, {"context": shown(["order-05", "gym-01"])})):
        text, _ = prompt(chat, "Is my package out for delivery?", {"mode": mode, **intent}, utc_offset=14 * 60, **request)
        assert f"Your package is out for delivery {sent:%A, %B} {sent.day} and should arrive by 8 PM." in text


def test_a_quote_keeps_the_emails_own_words(chat):
    reply = chat("Is my package out for delivery?", {"mode": "answer"}, claude=FakeClaude(["Your package is out for delivery [1]."]))
    assert next(e for e in reply if e["type"] == "citation")["quote"].startswith("Your package is out for delivery today")


def test_an_email_named_by_position_is_the_only_one_used(chat):
    intent = {"mode": "answer", "uses_prior_context": True, "context_ref": "second"}
    text, _ = prompt(chat, "What does the second one say?", intent, context=shown())
    assert "Next steps after your Acme Robotics interview" in text and text.count("Email from: ") == 1


def test_the_open_email_goes_first_and_is_marked(chat):
    text, reply = prompt(chat, "When is my dental appointment?", {"mode": "answer"}, active_email_id="parking-01")
    _, first, second, *others = text.split("Email from: ")
    assert "Parking permit renewal reminder" in first and "Dr. Patel" in second
    assert text.split("\n\n")[-1] == "Question (asked while reading [1]): When is my dental appointment?"  # outside the emails
    assert len(others) == 3  # five in all, not five more
    assert reply["results"][0]["id"] == "parking-01"
    text, _ = prompt(chat, "When is my dental appointment?", {"mode": "answer"})
    assert text.endswith("\n\nQuestion: When is my dental appointment?")


def test_mail_that_left_the_scope_since_the_search_is_not_used(chat, monkeypatch):
    async def search(*_args, **_kwargs):
        # The first is older than 30 days, and the second belongs to nobody here.
        return {"results": [{"id": i, "score": 1.0} for i in ids], "accounts": ["alex.rivera@example.com"]}

    monkeypatch.setattr("search.semantic_search", search)
    ids = ["lease-old", "someone-elses", "building-01"]
    text, reply = prompt(chat, "What is my rent?", {"mode": "answer"})
    assert text.count("Email from: ") == 1 and "$1,450" not in text
    assert [r["id"] for r in reply["results"]] == ["building-01"]

    ids = ["lease-old"]
    fake = FakeClaude()
    events = chat("What is my rent?", {"mode": "answer"}, claude=fake)
    assert not fake.calls and meta(events)["results"] == []
    assert events[-1]["type"] == "done"


# ── Citations ─────────────────────────────────────────────────────────────────


def test_citations_name_the_emails_in_the_order_they_are_used(chat):
    fake = FakeClaude(["The total was $134.98 [", "2]. You got $89.99 back [1", "], without shipping [1][2][6]."])
    events = chat("How much did I pay and get back?", {"mode": "answer", "search_query": "Lumen order refund"}, claude=fake)
    top, second = (r["id"] for r in meta(events)["results"][:2])
    found = [(e["n"], e["id"], e["quote"]) for e in events if e["type"] == "citation"]
    assert [(n, email) for n, email, _ in found] == [(1, second), (2, top), (2, top), (1, second)]  # there is no sixth
    assert found[0][2] == "Order total: $134.98" and "refund of $89.99" in found[1][2]
    assert found[2][2] == "Shipping charges are not refundable."
    assert all(quote in " ".join(BODIES[email].split()) for _, email, quote in found)
    assert text(events) == "The total was $134.98. You got $89.99 back, without shipping."


def test_a_number_used_as_a_word_becomes_the_sender(chat):
    fake = FakeClaude(["I couldn't find that. Email [", "1] confirms the interview."])
    events = chat("Where is the final round?", {"mode": "answer"}, claude=fake, active_email_id="acme-04")
    assert text(events) == "I couldn't find that. Email from Priya Shah confirms the interview."


def test_a_follow_up_continues_from_the_email_that_was_cited(chat):
    events = chat("When is my interview?", {"mode": "answer"}, claude=FakeClaude(["Tuesday [3]."]))
    third = meta(events)["results"][2]["id"]
    assert meta(events)["context"]["active_email_id"] != third
    assert events[-1]["context"]["active_email_id"] == third
    assert events[-1]["context"]["result_ids"] == [third]
    # The list the user last saw stays, so "the second one" still counts in it.
    events = chat("When is my interview?", {"mode": "answer"}, context=shown(), claude=FakeClaude(["Tuesday [1]."]))
    assert events[-1]["context"]["result_ids"] == LIST


def test_an_answer_without_a_source_says_so(chat):
    warning = "couldn't link this answer to an email"
    for mode in ("answer", "extract"):
        for reply in ("Tuesday.", "Tuesday [9]."):
            assert warning in text(chat("When is my interview?", {"mode": mode}, claude=FakeClaude([reply])))
        not_found = f"{agent.NOT_FOUND} in your emails."
        assert text(chat("When is my interview?", {"mode": mode}, claude=FakeClaude([not_found]))) == not_found
    for mode in ("find", "summarize", "chitchat"):
        assert text(chat("Acme", {"mode": mode}, claude=FakeClaude(["Item [1]."]))) == "Item [1]."


@pytest.mark.parametrize(("mode", "nothing_there", "script"), [
    ("find", True, []), ("answer", True, []), ("answer", False, ["I couldn't find that. The last email from them is about rent [1]."])])
def test_during_a_long_sync_it_says_that_older_mail_is_missing(chat, monkeypatch, mode, nothing_there, script):
    async def nothing(*_args, **_kwargs):
        return {"results": [], "accounts": ["alex.rivera@example.com"]}

    if nothing_there:
        monkeypatch.setattr("search.semantic_search", nothing)
    question, note = "When is my interview?", " I'm still getting your older mail, so try again in a few minutes."
    usual = text(chat(question, {"mode": mode}, claude=FakeClaude(script)))
    assert "couldn't find" in usual and note not in usual
    events = chat(question, {"mode": mode}, claude=FakeClaude(script), mail_since=datetime.now(UTC) - timedelta(days=2))
    assert text(events) == usual + note and events[-1]["type"] == "done"


def test_an_answer_that_was_found_during_a_long_sync_has_no_note(chat):
    found = ["Tuesday [1]."]
    assert text(chat("When is my interview?", {"mode": "answer"}, claude=FakeClaude(found), mail_since=datetime.now(UTC))) == "Tuesday."


# ── What Claude receives ──────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["find", "answer", "summarize", "extract", "chitchat"])
def test_every_reply_knows_the_users_date(chat, mode):
    fake = FakeClaude()
    chat("What is due tomorrow?", {"mode": mode}, claude=fake, today="2026-12-31")
    assert "Thursday, December 31, 2026" in fake.calls[0]["system"]


def test_every_call_uses_the_shared_settings_and_a_schema(monkeypatch):
    fake = FakeClaude()
    monkeypatch.setattr(agent, "_client", fake)
    monkeypatch.setattr(agent_search, "_client", fake)
    candidates = [{"id": "a", "subject": "a", "score": 0.5}, {"id": "b", "subject": "b", "score": 0.4}]

    async def scenario():
        await agent_search.understand_query_async("What is due tomorrow?", today=date(2026, 12, 31))
        await agent_search.rerank_async("due", candidates)
        async for _ in agent.stream_call("system", "user"):
            pass

    asyncio.run(scenario())
    assert "Thursday, December 31, 2026" in fake.calls[0]["system"]

    label_calls = []
    messages = SimpleNamespace(parse=lambda **call: label_calls.append(call))
    monkeypatch.setattr(labels, "_client", SimpleNamespace(messages=messages))
    labels.assign_labels_bulk([{"subject": "Zebra", "snippet": "crossing"}])

    understand, rerank, reply, label = [*fake.calls, *label_calls]
    for call in (understand, rerank, reply, label):
        assert claude.SETTINGS.items() <= call.items() and "temperature" not in call
    assert understand["output_format"] is agent_search.Intent
    assert "output_format" in rerank and "output_format" in label and "output_format" not in reply


def test_labels_go_to_the_emails_they_are_for(monkeypatch):
    def label(answer: list[list[str]]) -> list[list[str]]:
        parse = lambda **_: SimpleNamespace(stop_reason="end_turn", parsed_output=SimpleNamespace(labels=answer))  # noqa: E731
        monkeypatch.setattr(labels, "_client", SimpleNamespace(messages=SimpleNamespace(parse=parse)))
        emails = [{"subject": s, "snippet": "-"} for s in ("Zebra", "Your invoice", "Giraffe")]  # a rule knows invoices
        labels.assign_labels_bulk(emails)
        return [e["smartLabels"] for e in emails]

    assert label([["school"], ["work", "zoo"]]) == [["school"], ["finance"], ["work"]]
    assert label([["school"]]) == [[], ["finance"], []]  # one is missing, so nobody knows whose this is


@contextlib.contextmanager
def api(monkeypatch, *answers):
    """The real Anthropic library, talking to a local server that plays these (status, body) answers."""
    answers, requests = list(answers), []

    class Anthropic(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, body = answers.pop(0)
            events = isinstance(body, list)
            self.send_response(status)
            self.send_header("Content-Type", "text/event-stream" if events else "application/json")
            self.end_headers()
            lines = [f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in body] if events else [json.dumps(body)]
            self.wfile.write("".join(lines).encode())

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), Anthropic) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        client = anthropic.AsyncAnthropic(api_key="test", base_url=f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setattr(agent_search, "_client", client)
        monkeypatch.setattr(agent, "_client", client)
        yield requests
        server.shutdown()
    assert not answers


def message(text: str | None, stop_reason: str = "end_turn") -> dict:
    # Claude thinks first, so the text isn't the first block.
    content = [{"type": "thinking", "thinking": "", "signature": "s"}] + ([{"type": "text", "text": text}] if text else [])
    return {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": content,
            "stop_reason": stop_reason, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}


INTENT = {**agent_search._fallback("x"), "mode": "summarize", "uses_prior_context": True, "context_ref": "second"}
BUSY = (529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})


def test_a_busy_claude_is_asked_again(monkeypatch):
    """Without a retry, one 529 while reading "summarize the second one" turns it into a new search."""
    with api(monkeypatch, BUSY, (200, message(json.dumps(INTENT)))):
        understood = asyncio.run(agent_search.understand_query_async("Summarize the second one"))
    assert understood == INTENT


@pytest.mark.parametrize("answer", [
    message(None), message("Sure! Here it is:"), message('{"mode": "answer"}'), message(json.dumps({**INTENT, "mode": "delete"})),
    message(json.dumps(INTENT), "refusal"), message(json.dumps(INTENT), "max_tokens"),
], ids=["empty", "not-json", "fields-missing", "unknown-mode", "declined", "cut-off"])
def test_an_unusable_answer_from_claude_falls_back_to_a_plain_search(monkeypatch, answer):
    with api(monkeypatch, (200, answer)):
        understood = asyncio.run(agent_search.understand_query_async("When is my interview?"))
    assert understood == agent_search._fallback("When is my interview?")


def test_claude_gets_a_conversation_it_accepts(monkeypatch):
    """The page sends its own greeting first, and a reply that failed is empty. Claude refuses both."""
    greeting = {"role": "assistant", "content": "Hi! I'm your Sherlock assistant."}
    asked = [{"role": "user", "content": "Where is my order?"}, {"role": "assistant", "content": "It shipped."}]
    with api(monkeypatch, (200, message(json.dumps(INTENT)))) as requests:
        asyncio.run(agent_search.understand_query_async(
            "When?", history=[greeting, *asked, {"role": "assistant", "content": " "}]))
        assert agent_search._fallback("LO-58213") == asyncio.run(
            agent_search.understand_query_async("LO-58213", history=[greeting]))  # makes no call
    assert requests[0]["messages"] == [*asked, {"role": "user", "content": "When?"}]


def streamed(*pieces: str, stop_reason: str = "end_turn") -> list[dict]:
    start = {**message(None), "content": [], "stop_reason": None}
    return [{"type": "message_start", "message": start},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            *({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": p}} for p in pieces),
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None}, "usage": {"output_tokens": 1}},
            {"type": "message_stop"}]


def test_replies_stream_and_a_declined_one_is_an_error(monkeypatch):
    async def reply():
        return [piece async for piece in agent.stream_call("system", "user")]

    with api(monkeypatch, (200, streamed("On ", "Tuesday."))):
        assert asyncio.run(reply()) == ["On ", "Tuesday."]
    with api(monkeypatch, (200, streamed("On ", stop_reason="refusal"))), pytest.raises(RuntimeError, match="refusal"):
        asyncio.run(reply())


def understand(monkeypatch, text: str, **options) -> tuple[dict, list]:
    fake = FakeClaude()
    monkeypatch.setattr(agent_search, "_client", fake)
    return asyncio.run(agent_search.understand_query_async(text, **options)), fake.calls


def test_a_message_that_is_only_a_number_is_searched_without_asking_claude(monkeypatch):
    for number in ("LO-58213", "#58213", "1Z999AA10123456784"):
        intent, calls = understand(monkeypatch, number)
        assert not calls and intent["mode"] == "find" and intent["search_query"] == number
    for other in ("thanks", "2025", "Is LO-58213 late?"):
        assert len(understand(monkeypatch, other)[1]) == 1, other
    # After "which order do you mean?", a number is an answer to that.
    history = [{"role": "user", "content": "Where is my order?"}, {"role": "assistant", "content": "Which one?"}]
    assert len(understand(monkeypatch, "LO-58213", history=history)[1]) == 1


def test_a_long_email_is_summarized_whole():
    _, prompt, _ = agent.summarize_prompt([{"body": BODIES["digest-01"]}], "Summarize this email")
    assert BODIES["digest-01"] in prompt


def test_short_emails_leave_their_share_of_the_summary_to_long_ones():
    emails = [{"id": str(i), "body": "short note"} for i in range(4)] + [{"id": "long", "body": BODIES["digest-01"]}]
    _, prompt, _ = agent.summarize_prompt(emails, "Summarize these")
    assert BODIES["digest-01"] in prompt


def test_summaries_stay_inside_the_budget_and_keep_every_email():
    # Each email is a run of one letter, so counting letters measures how much of it was kept.
    emails = [{"id": c, "body": c * 30_000} for c in "vwxyz"]
    _, prompt, _ = agent.summarize_prompt(emails, "Summarize these")
    kept = [prompt.count(c * 1000) * 1000 for c in "vwxyz"]
    assert all(k >= 4000 for k in kept)
    assert len(prompt) <= agent.SUMMARY_CHARS + 1000  # headers and the request
