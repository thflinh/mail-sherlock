"""Shared evaluation harness: fixtures, a fake Gmail service, and the question runner.

Fixtures go through the real sync path (`sync_account`) and each question goes
through the real chat path (`chat_stream`). Only these are replaced:
- MongoDB, by an in-memory mongomock database;
- Gmail, by FakeGmail below;
- answer generation, which retrieval scoring does not need;
- offline only: Claude query understanding, by the question's `intent` merged onto the
  app's own no-key fallback. Claude rerank is skipped by the app itself when no key is set.

emails.json       synthetic messages: id, thread, account, age_days, from, subject, labels,
                  text or html (html = an HTML-only message), optional to, cc and attachments.
questions.jsonl   one question per line: id, split (dev|heldout, from when half of them were held back), category, question,
                  expect (found|empty|clarify|chitchat|unanswerable), relevant_ids, and optional
                  forbidden_ids, filters, intent, history, position, context_ids,
                  open_email_id, expected_facts (exact text quoted from a relevant email).
task_emails.json  more messages, for the task test only, so the search results above don't change.
                  Same fields, with `sent` (a fixed date) instead of age_days.
tasks.jsonl       what the user has to do, one conversation per line: thread, split, category,
                  tasks, waiting (things the user asked for in a sent email). The split "fresh" was
                  written after the first heldout run, whose mistakes changed the prompt.

reminders.json    small mailboxes in which two conversations are about the same thing, or only seem to be:
                  case, emails (each one its own conversation), items: what has to be open at the end,
                  with every email it comes from, due and time. `optional` as in tasks.jsonl.
endings.json      the same, for emails that say that something from another conversation is over, or only seem to:
                  split (dev|heldout|fresh, as in tasks.jsonl), and for an item that ends, `closed_by` or `asked_by` with the ID of that email.
                  The app asks if the email is from someone else.

Each task has quotes, as [email id, exact text]. It starts with the first one's email, and any of
them counts as its source. `due` lists the dates that count as right (null: no date is also right);
without `due` it has none. `time` is the clock time as written. It's over once the `ended_by` email
arrives, and after `maybe_ended_by` both answers are right. A new deadline is a new task. `optional`
tasks are right to show and right to leave out. `kind: "event"` is an appointment, not a task: booked,
agreed to, a personal invitation, or something that affects the user directly.

A question with `history` is a follow-up. Its first message runs for real, and the context the app
returns is sent back with the question, as the page does. `position` says which email in that list
the question names, so a ranking change moves the expected email with it. `context_ids` replaces
the first message for lists the app can't return anymore, such as one with an expired email.

Each row records pass/fail on the top TOP_K results, the search ranking to RANK_DEPTH with
ranking metrics, whether the expected facts reach the top chunks of the right email and the
prompt sent to Claude, and per-step latency.
"""

from __future__ import annotations

import base64
import contextlib
import html as html_lib
import importlib
import inspect
import json
import math
import os
import re
import subprocess
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from unittest import mock

import email_scope
import httplib2
import numpy as np
from googleapiclient.errors import HttpError
from mongomock.collection import BulkOperationBuilder
from mongomock_motor import AsyncMongoMockClient

# mongomock 4.3 predates the `sort` argument pymongo 4.11+ passes for bulk updates. The app
# never sets it, so accept and drop it; this does nothing once mongomock supports it.
if "sort" not in inspect.signature(BulkOperationBuilder.add_update).parameters:
    _add_update = BulkOperationBuilder.add_update

    def _add_update_without_sort(self, *args, sort=None, **kwargs):
        if sort is not None:
            raise NotImplementedError("mongomock cannot apply a sorted bulk update")
        return _add_update(self, *args, **kwargs)

    BulkOperationBuilder.add_update = _add_update_without_sort

EVALS_DIR = Path(__file__).parent
RESULTS = EVALS_DIR / "results"  # one file for each test. Git keeps the older ones
SESSION_ID = "eval-session"
WINDOW_DAYS = 30  # of the test mailbox, see mail_window
TOP_K = 5  # results the app shows; pass/fail is judged on these
RANK_DEPTH = 10  # ranking metrics look this deep
FACT_CHUNKS = 3  # the fact check looks at this many top chunks
ANSWER_MODES = {"answer", "extract"}
SEARCH_NOW = datetime(2026, 12, 26, 6, 40, tzinfo=UTC)  # for questions.jsonl. Fixed, because the ranking depends on how old mail is
TASK_NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)  # fixed, so "by Friday" is always the same day


def import_main(live: bool = False):
    """Import the app with production secrets blanked out.

    db.py calls load_dotenv(), which never overrides variables that are already set, so
    setting them to "" keeps backend/.env's database URI (and, offline, the Claude key) out.
    """
    os.environ["MONGODB_URI"] = ""
    os.environ["BACKEND_URL"] = "http://localhost:8000"  # https would make cookies Secure, which tests can't send
    if not live:
        os.environ["ANTHROPIC_API_KEY"] = ""
    return importlib.import_module("main")


def started() -> dict:
    """When this run started, and with which code. What isn't in the backend changes no score, and neither do saved results."""
    def git(*args: str) -> str | None:
        try:
            return subprocess.run(["git", *args], cwd=EVALS_DIR.parent, capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    changes = git("status", "--porcelain", "--", ".", ":!evals/results")
    return {"run_at": datetime.now(UTC).isoformat(timespec="seconds"), "git_commit": git("rev-parse", "--short", "HEAD"),
            "uncommitted_changes": None if changes is None else bool(changes)}


def save_result(out: Path, start: dict, args: dict, claude, **result) -> None:
    """Write the result of a run, and first where it comes from. `args` are those of the command, and `claude` its SavedAnswers."""
    head = {**start, "options": {k: v for k, v in args.items() if v and k != "max_cost" and not isinstance(v, Path)}}
    if claude:
        head |= {"claude": claude.settings, "cost_usd": {"all_answers": round(claude.price, 4), "this_run": round(claude.cost, 4)}}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({**head, **result}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out}")


def load_emails() -> list[dict]:
    return json.loads((EVALS_DIR / "emails.json").read_text(encoding="utf-8"))


def _load_lines(name: str | Path) -> list[dict]:
    lines = (EVALS_DIR / name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def load_questions() -> list[dict]:
    return _load_lines("questions.jsonl")


def _age_days(email: dict) -> float:
    return (TASK_NOW - datetime.fromisoformat(email["sent"])) / timedelta(days=1)


def load_task_emails() -> list[dict]:
    """The messages for the task test, with their age at TASK_NOW."""
    extra = json.loads((EVALS_DIR / "task_emails.json").read_text(encoding="utf-8"))
    return load_emails() + [{**e, "age_days": _age_days(e)} for e in extra]


def _load_mailboxes(name: str) -> list[dict]:
    cases, me = json.loads((EVALS_DIR / name).read_text(encoding="utf-8")), "alex.rivera@example.com"
    for c in cases:
        c["emails"] = [{**e, "thread": e["id"], "account": me, "labels": ["SENT" if me in e["from"] else "INBOX"], "age_days": _age_days(e)}
                       for e in c["emails"]]
    return cases


def load_reminders() -> list[dict]:
    return _load_mailboxes("reminders.json")


def load_endings() -> list[dict]:
    return _load_mailboxes("endings.json")


def load_tasks() -> list[dict]:
    return _load_lines("tasks.jsonl")


# ── Fake Gmail ────────────────────────────────────────────────────────────────


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def _snippet(fx: dict) -> str:
    """Approximate Gmail's snippet: the first ~200 characters of visible text."""
    text = fx.get("text")
    if text is None:
        text = re.sub(r"<(style|head)\b.*?</\1>", " ", fx["html"], flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(html_lib.unescape(text).split())[:200]


def to_gmail_message(fx: dict, now: datetime) -> dict:
    """Build a `messages.get(format="full")` response for one fixture."""
    sent_at = now - timedelta(days=fx["age_days"])
    headers = [
        {"name": "From", "value": fx["from"]},
        {"name": "To", "value": fx.get("to", fx["account"])},
        {"name": "Subject", "value": fx["subject"]},
        {"name": "Date", "value": format_datetime(sent_at)},
    ]
    if "cc" in fx:
        headers.append({"name": "Cc", "value": fx["cc"]})
    if "html" in fx:
        body_part = {"mimeType": "text/html", "body": {"data": _b64(fx["html"])}}
    else:
        body_part = {"mimeType": "text/plain", "body": {"data": _b64(fx["text"])}}

    attachments = fx.get("attachments") or []
    if attachments:
        parts = [body_part] + [
            {
                "mimeType": a["mimeType"],
                "filename": a["filename"],
                "body": {"attachmentId": f"{fx['id']}-att-{i}", "size": 20480},
            }
            for i, a in enumerate(attachments)
        ]
        payload = {"mimeType": "multipart/mixed", "headers": headers, "body": {"size": 0}, "parts": parts}
    else:
        payload = {**body_part, "headers": headers}

    return {
        "id": fx["id"],
        "threadId": fx["thread"],
        "labelIds": fx["labels"],
        "snippet": _snippet(fx),
        "internalDate": str(int(sent_at.timestamp() * 1000)),
        "payload": payload,
    }


class _Call:
    def __init__(self, value=None, error: Exception | None = None):
        self._value = value
        self._error = error

    def execute(self, num_retries=0):
        if self._error:
            raise self._error
        return self._value


def _not_found() -> HttpError:
    body = b'{"error": {"code": 404, "message": "Requested entity was not found."}}'
    return HttpError(httplib2.Response({"status": 404}), body)


class FakeGmail:
    """The users().messages().list/get calls the app makes.

    Supports an empty `q` and `newer_than:<N>d`; anything else raises. Tests change the mailbox
    between syncs through `_by_id`.
    """

    page_size = 500  # the most Gmail lists at once, whatever maxResults says

    def __init__(self, messages: list[dict]):
        self._by_id = {m["id"]: m for m in messages}

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, userId, maxResults=100, q="", pageToken=None, labelIds=()):
        maxResults = min(maxResults, self.page_size)
        # Gmail lists newest first and leaves out Spam/Trash unless includeSpamTrash is set.
        listed = [m for m in self._by_id.values()
                  if not {"SPAM", "TRASH"} & set(m["labelIds"]) and set(labelIds) <= set(m["labelIds"])]
        listed.sort(key=lambda m: int(m["internalDate"]), reverse=True)
        if q:
            match = re.fullmatch(r"newer_than:(\d+)d", q)
            if not match:
                raise NotImplementedError(f"FakeGmail does not support q={q!r}")
            cutoff = datetime.now(UTC) - timedelta(days=int(match.group(1)))
            listed = [m for m in listed if int(m["internalDate"]) >= cutoff.timestamp() * 1000]
        start = int(pageToken or 0)
        page = listed[start : start + maxResults]
        out = {"messages": [{"id": m["id"], "threadId": m["threadId"]} for m in page]}
        if start + maxResults < len(listed):
            out["nextPageToken"] = str(start + maxResults)
        return _Call(out)

    def get(self, userId, id, **_):
        message = self._by_id.get(id)
        if message is None:
            return _Call(error=_not_found())
        return _Call(message)


class FakeCredentials:
    valid = True
    expired = False
    refresh_token = None

    def __init__(self, account: str):
        self.account = account


@contextlib.contextmanager
def fake_google(main, fakes: dict[str, FakeGmail]):
    """Send the app's Gmail client and stored-credential parsing to the fakes."""

    async def credentials_from_row(row):
        return FakeCredentials(row["email"])

    def build(*_args, credentials, **_kwargs):
        return fakes[credentials.account]

    with (mock.patch.object(main, "build", build), mock.patch("gmail.build", build),
          mock.patch("gmail.credentials_from_row", credentials_from_row)):
        yield


@contextlib.contextmanager
def clock(now: datetime):
    """Let the app believe that it is `now`."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    with contextlib.ExitStack() as stack:
        for name in ("email_scope", "claude", "mail_agent"):
            stack.enter_context(mock.patch.object(importlib.import_module(name), "datetime", Clock))
        yield


@contextlib.contextmanager
def mail_window():
    """Let the app read the whole test mailbox. It was written when the app kept 30 days of mail, not 7."""
    with mock.patch.object(email_scope, "WINDOW", timedelta(days=WINDOW_DAYS)):
        yield


async def ingest(main, db, emails: list[dict], now: datetime) -> dict[str, FakeGmail]:
    """Run the fixtures through the same sync function the app uses.

    Returns the fake Gmail service per account, for tests that make further calls.
    """
    by_account: dict[str, list[dict]] = {}
    for fx in emails:
        by_account.setdefault(fx["account"], []).append(to_gmail_message(fx, now))
    fakes = {account: FakeGmail(msgs) for account, msgs in by_account.items()}

    # Rows with a token count as connected accounts. The token is a placeholder: fake_google
    # replaces credential parsing, so nothing reaches Google.
    await db["gmail_accounts"].insert_many(
        [{"email": a, "owner_session": SESSION_ID, "token_json": "{}"} for a in fakes]
    )

    # The app lists only mail from the window. Fixtures older than that stand in for mail that was
    # synced in time and has aged since, so list everything here. The pause between batches is for
    # Gmail's download limit, which FakeGmail doesn't have.
    with (fake_google(main, fakes), mock.patch.object(main, "SYNC_QUERY", ""),
          mock.patch.object(main, "BATCH_SECONDS", 0)):
        for account in fakes:
            await main.sync_account(db, account, SESSION_ID)
    return fakes


# ── Running and scoring questions ─────────────────────────────────────────────


def on_page(events: list[dict]) -> list[dict]:
    """The events of what stays on the page: a status line replaces the text before it."""
    last = max((i for i, e in enumerate(events) if e["type"] == "status"), default=-1)
    return events[last + 1:]


async def _skip_generation(*_args, **_kwargs):
    for _ in ():
        yield ""


def score(q: dict, mode: str | None, returned: list[str], used: str | None, ages: dict) -> dict:
    """Check one question's outcome. `used` is the email an answer/extract reply is built from."""
    shown = list(dict.fromkeys(returned + ([used] if used else [])))
    problems = []
    expect = q["expect"]
    hit = None
    if expect == "found":
        # An answer from several emails is built from all that it cites, and it returns only those.
        picked = [used] if mode in ANSWER_MODES and used else returned
        hit = bool(set(q["relevant_ids"]) & set(picked))
        if not hit:
            problems.append(f"missed {q['relevant_ids']}, got {picked[:3]}")
    elif expect == "empty" and shown:
        problems.append(f"expected no results, got {shown[:3]}")
    elif expect in ("clarify", "chitchat") and mode != expect:
        problems.append(f"expected {expect}, got mode={mode} using {used}")

    out_of_window = [i for i in shown if ages.get(i, 0) > WINDOW_DAYS]
    if out_of_window:
        problems.append(f"older than {WINDOW_DAYS} days: {out_of_window}")
    forbidden = [i for i in shown if i in set(q.get("forbidden_ids", []))]
    if forbidden:
        problems.append(f"forbidden: {forbidden}")

    return {
        "passed": not problems,
        "hit": hit,
        "detail": "; ".join(problems),
        "out_of_window": out_of_window,
        "forbidden_hits": forbidden,
    }


def ranking_metrics(ranking: list[str], relevant: list[str]) -> dict:
    """Binary-relevance metrics for a ranked list of email IDs, best first.

    recall@k: share of the relevant emails in the top k.
    mrr:      1 / rank of the first relevant email (0 if none in the top RANK_DEPTH).
    ndcg@10:  credit 1/log2(rank + 1) per relevant email, divided by the best possible.
    """
    relevant_set = set(relevant)
    top = ranking[:RANK_DEPTH]
    hit_ranks = [rank for rank, email_id in enumerate(top, start=1) if email_id in relevant_set]
    dcg = sum(1 / math.log2(rank + 1) for rank in hit_ranks)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(relevant_set), RANK_DEPTH) + 1))
    first = hit_ranks[0] if hit_ranks else None
    return {
        "first_rank": first,
        "recall@5": round(sum(r <= 5 for r in hit_ranks) / len(relevant_set), 3),
        "recall@10": round(len(hit_ranks) / len(relevant_set), 3),
        "mrr": round(1 / first, 3) if first else 0.0,
        "ndcg@10": round(dcg / ideal, 3),
    }


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def _raw_message(fakes: dict[str, FakeGmail], email_id: str) -> tuple[str, dict]:
    for account, gmail in fakes.items():
        if email_id in gmail._by_id:
            return account, gmail._by_id[email_id]
    raise KeyError(email_id)


def facts_in_top_chunks(main, q: dict, fakes: dict[str, FakeGmail]) -> list[bool] | None:
    """For each expected fact: does one of the top FACT_CHUNKS chunks of the relevant emails contain it?

    The right email is given, so this measures parsing, chunking and embedding apart from email
    ranking. Chunks are built from the body sync extracts (`_raw_message_to_doc`) with the chunker
    and encoder the app uses (`chunk_index.build_chunk_documents`), and ranked against the question.
    """
    facts = q.get("expected_facts")
    if q["expect"] != "found" or not facts:
        return None
    chunk_index = importlib.import_module("chunk_index")
    docs = []
    for email_id in q["relevant_ids"]:
        account, raw = _raw_message(fakes, email_id)
        docs.append({**main._raw_message_to_doc(raw, account), "owner_session": SESSION_ID})
    chunks = chunk_index.build_chunk_documents(docs)
    if not chunks:
        return [False] * len(facts)
    vectors = chunk_index.vectors_from_bytes([c["embedding"] for c in chunks])
    scores = chunk_index.cosine_similarity(chunk_index.encode([q["question"]])[0], vectors)
    top = [_normalize(chunks[i]["text"]) for i in np.argsort(scores)[::-1][:FACT_CHUNKS]]
    return [any(_normalize(fact) in text for text in top) for fact in facts]


def facts_in_prompt(q: dict, prompts: list[str]) -> list[bool] | None:
    """For each expected fact: did the text sent to Claude for the reply contain it?

    Unlike facts_in_top_chunks, this includes picking the right email and fitting its text into
    the prompt. A fact that isn't there can't be answered, whatever the model does.
    """
    facts = q.get("expected_facts")
    if q["expect"] != "found" or not facts:
        return None
    text = _normalize(" ".join(prompts))
    return [_normalize(fact) in text for fact in facts]


def score_reply(q: dict, not_found: str, events: list[dict]) -> dict:
    """Check a written reply: does it cite the right email, and do the quotes hold the expected facts?

    When no email has the answer, the reply has to say so. Whether the wording is right still
    needs a person to read it.
    """
    text = "".join(e["text"] for e in events if e["type"] == "token")
    citations = [e for e in events if e["type"] == "citation"]
    cited = list(dict.fromkeys(c["id"] for c in citations))
    quotes = _normalize(" ".join(c["quote"] for c in citations))
    out = {"text": text, "cited": cited, "quotes": [c["quote"] for c in citations],
           "said_not_found": text.startswith(not_found)}
    if q["expect"] == "found":
        out["cited_right_email"] = bool(set(cited) & set(q["relevant_ids"]))
        out["facts_quoted"] = [_normalize(fact) in quotes for fact in q.get("expected_facts") or []]
    return out


def _timed(fn, timings: dict, step: str):
    """Wrap an async function so its run time (ms) is added to timings[step]."""

    async def wrapper(*args, **kwargs):
        start = time.perf_counter()
        try:
            return await fn(*args, **kwargs)
        finally:
            timings[step] = timings.get(step, 0.0) + (time.perf_counter() - start) * 1000

    return wrapper


async def run_question(main, db, q: dict, ages: dict, fakes: dict[str, FakeGmail], *,
                       live: bool, replies: bool = False) -> dict:
    chat, search = importlib.import_module("chat"), importlib.import_module("search")
    filters = chat.FilterOptions(**q["filters"]) if q.get("filters") else None

    async def send(messages: list[dict], **request) -> list[dict]:
        req = chat.ChatRequest(messages=messages, top_k=TOP_K, filters=filters, **request)
        return on_page([json.loads(chunk.removeprefix("data: ")) async for chunk in chat.chat_stream(db, req, SESSION_ID)])

    fallback = importlib.import_module("agent_search")._fallback

    async def simulated_understanding(query_text, history=None, today=None, **_):
        return {**fallback(query_text), **(q.get("intent", {}) if query_text == q["question"] else {})}

    timings: dict[str, float] = {}
    searched: list[list[str]] = []
    semantic_search = search.semantic_search

    async def search_to_rank_depth(db, query_text, session_id, top_k=TOP_K, *args, **kwargs):
        # Rerank orders every candidate before cutting to top_k, so the first top_k of a
        # RANK_DEPTH search are exactly what the app would have returned.
        result = await semantic_search(db, query_text, session_id, max(top_k, RANK_DEPTH), *args, **kwargs)
        results = result.get("results") or []
        searched.append([r["id"] for r in results])
        return {**result, "results": results[:top_k]}

    prompts: list[str] = []
    write_reply = chat.stream_call
    generate = _skip_generation

    def record_prompt(system, user, max_tokens):
        prompts.append(user)
        return generate(system, user, max_tokens)

    history = q.get("history", [])
    with contextlib.ExitStack() as stack:
        stack.enter_context(fake_google(main, fakes))  # answer modes fetch bodies from Gmail
        stack.enter_context(mock.patch.object(chat, "stream_call", record_prompt))
        if not live:
            stack.enter_context(mock.patch.object(chat, "understand_query_async", simulated_understanding))
        for module, name, step in ((chat, "understand_query_async", "understand"), (search, "rerank_async", "rerank")):
            stack.enter_context(mock.patch.object(module, name, _timed(getattr(module, name), timings, step)))
        stack.enter_context(mock.patch.object(search, "semantic_search", _timed(search_to_rank_depth, timings, "search")))
        earlier, context = q.get("earlier", ([], None))  # other topics in the same chat, see run_everyday_eval.py
        if q.get("context_ids"):
            context = {"result_ids": q["context_ids"],
                       "search_key": chat._conversation_search_key(TOP_K, filters.model_dump() if filters else None)}
        elif history:
            context = next(e for e in await send(history[:1]) if e["type"] == "meta")["context"]
            if q.get("position"):
                named = context["result_ids"][q["position"] - 1]
                facts = q.get("expected_facts") if named in q["relevant_ids"] else None
                q = {**q, "relevant_ids": [named], "expected_facts": facts}
            for recorded in (timings, searched, prompts):  # measure the question alone
                recorded.clear()
        if replies:
            generate = write_reply  # only for the question itself, not the turns before it
        started = time.perf_counter()
        events = await send([*earlier, *history, {"role": "user", "content": q["question"]}],
                            active_email_id=q.get("open_email_id"), context=context)
        timings["total"] = (time.perf_counter() - started) * 1000

    # A follow-up answered from earlier results runs no search, so it has no ranking to score.
    ranking = searched[-1] if searched else None
    row = {
        "id": q["id"], "split": q["split"], "category": q["category"], "expect": q["expect"],
        "ranking": ranking,
        "metrics": ranking_metrics(ranking, q["relevant_ids"]) if ranking is not None and q["expect"] == "found" else None,
        "facts_found": facts_in_top_chunks(main, q, fakes),
        "facts_in_prompt": facts_in_prompt(q, prompts),
        "latency_ms": {step: round(ms, 1) for step, ms in timings.items()},
    }
    meta = next((e for e in events if e.get("type") == "meta"), None)
    if meta is None:
        error = next((e.get("detail") for e in events if e.get("type") == "error"), "no meta event")
        return {**row, "mode": None, "returned": [], "used": None, "passed": False, "hit": None,
                "detail": f"error: {error}", "out_of_window": [], "forbidden_hits": [], "error": error}

    mode = meta.get("mode")
    returned = [r["id"] for r in meta.get("results") or []]
    used = (meta.get("context") or {}).get("active_email_id") if mode in ANSWER_MODES else None
    if replies:
        row["text"] = "".join(e["text"] for e in events if e["type"] == "token")
    if replies and mode in ANSWER_MODES:
        row["reply"] = score_reply(q, chat.NOT_FOUND, events)
    return {**row, "mode": mode, "returned": returned, "used": used, **score(q, mode, returned, used, ages)}


async def run_all(main, *, live: bool, replies: bool = False) -> list[dict]:
    emails = load_emails()
    ages = {e["id"]: e["age_days"] for e in emails}
    db = AsyncMongoMockClient()["sherlock_eval"]
    rows = []
    # Sorting new mail into labels would ask Claude too, and no question is about labels.
    with clock(SEARCH_NOW), mail_window(), mock.patch.object(importlib.import_module("labels"), "_client", None):
        fakes = await ingest(main, db, emails, SEARCH_NOW)
        for q in load_questions():
            rows.append(await run_question(main, db, q, ages, fakes, live=live, replies=replies))
    return rows
