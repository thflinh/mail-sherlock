"""Chat replies: failures are shown, follow-ups use the right email, and Gemini gets what it needs."""

import asyncio
import json
import threading
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import agent
import agent_search
import gemini
import google.genai as genai
import labels
import pytest
from evals import harness
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
EMAILS = harness.load_emails()
BODIES = {e["id"]: e.get("text") or e["html"] for e in EMAILS}
FAIL = RuntimeError("503 from Gemini")


class FakeGemini:
    """Stands in for the Gemini client and records each call.

    Each streamed reply plays the next script: pieces of text, or an exception to raise at that
    point. There is no blocking `client.models`, so code on the event loop can't use it unnoticed.
    """

    def __init__(self, *scripts, answer="[]"):
        self.scripts, self.answer, self.calls = list(scripts), answer, []
        self.aio = SimpleNamespace(models=self)

    async def generate_content_stream(self, **call):
        self.calls.append(call)
        script = self.scripts.pop(0) if self.scripts else ["Fine."]

        async def chunks():
            for piece in script:
                if isinstance(piece, Exception):
                    raise piece
                yield SimpleNamespace(text=piece)

        return chunks()

    async def generate_content(self, **call):
        self.calls.append(call)
        return SimpleNamespace(text=self.answer)


@pytest.fixture
def chat(monkeypatch):
    """Send one message through the real chat path on the synthetic mailbox; returns the events."""
    db = AsyncMongoMockClient()["test"]
    asyncio.run(harness.ingest(main, db, EMAILS, datetime.now(UTC)))
    monkeypatch.setattr(main, "get_db", lambda: db)

    def send(question, intent=None, gemini=None, **request):
        async def understand(text, history=None, today=None):
            assert today == req.today
            return {**agent_search._fallback(text), **(intent or {})}

        monkeypatch.setattr(main, "understand_query_async", understand)
        monkeypatch.setattr(agent, "_client", gemini or FakeGemini())
        req = main.ChatRequest(messages=[{"role": "user", "content": question}], **request)

        async def events():
            return [json.loads(e.removeprefix("data: ")) async for e in main._chat_stream(req, harness.SESSION_ID)]

        return asyncio.run(events())

    return send


def text(events: list[dict]) -> str:
    return "".join(e["text"] for e in events if e["type"] == "token")


def meta(events: list[dict]) -> dict:
    return next(e for e in events if e["type"] == "meta")


# ── Failures ──────────────────────────────────────────────────────────────────


def test_a_reply_that_fails_before_it_starts_is_retried_once(chat):
    events = chat("Find my refund", gemini=FakeGemini([FAIL], ["Here is ", "your refund."]))
    assert text(events) == "Here is your refund."
    assert events[-1]["type"] == "done"


@pytest.mark.parametrize("script", [[FAIL], []], ids=["raises", "sends-nothing"])
def test_no_reply_from_gemini_is_an_error_not_a_blank_message(chat, script):
    fake = FakeGemini(script, script)
    events = chat("Find my refund", gemini=fake)
    assert len(fake.calls) == 2
    assert text(events) == ""
    assert meta(events)["results"]  # the emails were found, so the page can still list them
    assert events[-1]["type"] == "error" and events[-1]["detail"]


def test_a_reply_that_fails_halfway_is_not_answered_twice(chat):
    fake = FakeGemini(["The interview is on ", FAIL], ["The interview is on Tuesday."])
    events = chat("When is my interview?", {"mode": "answer"}, gemini=fake)
    assert text(events) == "The interview is on "
    assert events[-1]["type"] == "error"


def test_chitchat_shows_an_error_too(chat):
    events = chat("Hello", {"mode": "chitchat"}, gemini=FakeGemini([FAIL], [FAIL]))
    assert events[-1]["type"] == "error"


def test_a_failed_search_ends_in_an_error_without_internal_details(chat, monkeypatch):
    def broken(_texts):
        raise RuntimeError("mongodb+srv://user:password@cluster")

    monkeypatch.setattr(main, "encode", broken)
    events = chat("Find my refund")
    assert [e["type"] for e in events] == ["thinking", "error"]
    assert "mongodb" not in events[-1]["detail"]


def test_a_missing_clarifying_question_is_not_sent_as_null(chat):
    events = chat("that one", {"needs_clarification": True, "clarifying_question": None})
    assert text(events) and meta(events)["clarification"]


# ── Follow-ups ────────────────────────────────────────────────────────────────

LIST = ["news-01", "acme-05", "acme-04"]


def shown(ids=LIST, active=None) -> dict:
    """The context the page echoes back after a reply that listed `ids`."""
    return {"result_ids": ids, "active_email_id": active, "mode": "find",
            "search_key": main._conversation_search_key(5, None)}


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


def test_a_follow_up_to_an_answer_stays_on_that_email(chat):
    intent = {"mode": "extract", "uses_prior_context": True, "context_ref": "active"}
    reply = meta(chat("And when is that?", intent, context=shown(active="acme-04")))
    assert reply["context"]["active_email_id"] == "acme-04"


def test_summarize_them_covers_every_email_shown(chat):
    intent = {"mode": "summarize", "uses_prior_context": True, "context_ref": "all"}
    fake = FakeGemini()
    reply = meta(chat("Summarize them", intent, gemini=fake, context=shown(), active_email_id="acme-04"))
    assert [r["id"] for r in reply["results"]] == LIST
    assert fake.calls[0]["contents"].count("--- Email") == 3
    assert reply["context"]["active_email_id"] is None


def test_ordinals_count_in_the_list_the_user_last_saw(chat):
    """Answers don't show a list, so they must not replace the one "the second one" counts in."""
    asked = meta(chat("When is my dental appointment?", {"mode": "answer"}, context=shown()))
    assert asked["context"]["active_email_id"] == "dental-01"
    assert asked["context"]["result_ids"] == LIST
    alone = meta(chat("When is my dental appointment?", {"mode": "answer"}))
    assert alone["context"]["result_ids"] == ["dental-01"]


def test_the_email_named_is_the_one_the_answer_came_from(chat):
    """The open email is used even when search doesn't return it, and the reply has to say so."""
    fake = FakeGemini()
    reply = meta(chat("What does the refund say?", {"mode": "answer", "search_query": "refund order"},
                      gemini=fake, active_email_id="parking-01"))
    assert "Parking permit renewal reminder" in fake.calls[0]["contents"]
    assert reply["context"]["active_email_id"] == "parking-01"
    assert reply["results"][0]["id"] == "parking-01"


# ── What Gemini receives ──────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["find", "answer", "summarize", "extract", "chitchat"])
def test_every_reply_knows_the_users_date(chat, mode):
    fake = FakeGemini()
    chat("What is due tomorrow?", {"mode": mode}, gemini=fake, today="2026-12-31")
    assert "Thursday, December 31, 2026" in fake.calls[0]["config"]["system_instruction"]


def test_one_model_and_json_output_everywhere(monkeypatch):
    fake = FakeGemini()
    monkeypatch.setattr(agent, "_client", fake)
    monkeypatch.setattr(agent_search, "_client", fake)
    candidates = [{"id": "a", "subject": "a", "score": 0.5}, {"id": "b", "subject": "b", "score": 0.4}]

    async def scenario():
        await agent_search.understand_query_async("What is due tomorrow?", today=date(2026, 12, 31))
        await agent_search.rerank_async("due", candidates)
        async for _ in agent.stream_call("system", "user"):
            pass

    asyncio.run(scenario())
    assert "Thursday, December 31, 2026" in fake.calls[0]["config"]["system_instruction"]

    label_calls = []
    sync_models = SimpleNamespace(generate_content=lambda **call: label_calls.append(call) or SimpleNamespace(text="[[]]"))
    monkeypatch.setattr(labels, "_client", SimpleNamespace(models=sync_models))
    labels.assign_labels_bulk([{"subject": "Zebra", "snippet": "crossing"}])

    understand, rerank, reply, label = [*fake.calls, *label_calls]
    assert {c["model"] for c in (understand, rerank, reply, label)} == {gemini.MODEL}
    for call in (understand, rerank, label):
        assert call["config"]["response_mime_type"] == "application/json"
    assert not any("temperature" in c["config"] for c in (understand, rerank, reply, label))


def test_a_busy_gemini_is_asked_again(monkeypatch):
    """Without a retry, one 503 while reading "summarize the second one" turns it into a new search."""
    intent = '{"mode": "summarize", "uses_prior_context": true, "context_ref": "second"}'
    answers = [(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}}),
               (200, {"candidates": [{"content": {"parts": [{"text": intent}]}}]})]

    class Google(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            status, body = answers.pop(0)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), Google) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        options = gemini.HTTP_OPTIONS.model_copy(update={"base_url": f"http://127.0.0.1:{server.server_port}"})
        monkeypatch.setattr(agent_search, "_client", genai.Client(api_key="test", http_options=options))
        understood = asyncio.run(agent_search.understand_query_async("Summarize the second one"))
        server.shutdown()
    assert understood["context_ref"] == "second" and not answers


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
