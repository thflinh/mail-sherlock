"""Answers a chat message: works out what the user wants, finds the emails, and streams the reply."""

import functools
import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr
from typing import Literal, Optional

from pydantic import BaseModel, Field

import cases
import gmail
import mail_agent
import search
import watches
from agent import (
    NOT_FOUND,
    answer_prompt,
    chitchat_prompt,
    extract_prompt,
    find_prompt,
    stream_call,
    summarize_prompt,
)
from agent_search import expected_email, understand_query_async
from citations import fill_gaps, matching_quote, read_marks
from claude import conversation, today_line, written_by
from email_scope import WINDOW
from evidence import EVIDENCE_EMAILS, fit_evidence, with_dates
from mail_tools import LISTED

logger = logging.getLogger(__name__)

# What the page says while a look-up runs, and after it.
_STEPS = {
    "list_emails": ("Looking through your mail", "Looked through your mail"),
    "search_emails": ("Searching your mail", "Searched your mail"),
    "read_emails": ("Reading emails", "Read emails"),
    "read_conversation": ("Reading a conversation", "Read a conversation"),
    "get_tasks": ("Checking your tasks", "Checked your tasks"),
    "get_cases": ("Checking your applications", "Checked your applications"),
    "write_draft": ("Writing the reply", "Wrote the reply"),
    "propose_event": ("Preparing the event", "Prepared the event"),
    "propose_done": ("Preparing it for you", "Prepared it for you"),
    "get_watches": ("Checking what I'm watching for", "Checked what I'm watching for"),
    "propose_watch": ("Preparing it for you", "Prepared it for you"),
    "propose_stop": ("Preparing it for you", "Prepared it for you"),
}
_DAY_LIMIT_NOTE = (f"You've asked {mail_agent.QUESTIONS_PER_DAY} questions today that take several look-ups, and that's the limit. "
                   "You can ask them again tomorrow. Questions about a single email still work.")
_STILL_ARRIVING = " I'm still getting your older mail, so try again in a few minutes."


class Prepared(BaseModel):
    """A draft or a proposal under an earlier reply, as the page got it, with what became of the proposal."""

    kind: Literal["draft", "event", "done", "watch", "stop"]
    state: Literal["waiting", "approved", "over"] = "waiting"  # over: it can't be approved anymore
    to: str = ""
    subject: str = ""
    text: str = ""
    what: str = ""
    title: str = ""
    date: str = ""
    time: Optional[str] = None


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    prepared: list[Prepared] = Field(default_factory=list)


class FilterOptions(BaseModel):
    has_attachment: bool = False
    unread_only: bool = False
    last_30_days: bool = False
    account_email: Optional[str] = None


class ConversationContext(BaseModel):
    """Client-owned snapshot of which search results a follow-up refers to."""

    result_ids: list[str] = Field(default_factory=list)  # the list the user last saw
    active_email_id: Optional[str] = None  # the one email the last reply was about, if there was one
    mode: str = "find"
    search_key: Optional[str] = None


class ChatRequest(BaseModel):
    """Multi-turn chat with mode-routing through the Claude agent."""

    messages: list[ChatMessage]
    top_k: int = 5
    filters: Optional[FilterOptions] = None
    active_email_id: Optional[str] = None
    context: Optional[ConversationContext] = None
    today: Optional[date] = None  # in the user's time zone
    utc_offset: int = Field(0, ge=-14 * 60, le=14 * 60)  # minutes, of the user's clock


def _conversation_search_key(top_k: int, filters: dict | None) -> str:
    f = filters or {}
    payload = json.dumps(
        {"top_k": top_k, "filters": {k: f[k] for k in sorted(f.keys())}},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


# Refs that name a position in the last result list, as opposed to "the open one" or no ref.
_ORDINAL_REFS = {"first": 0, "second": 1, "third": 2, "last": -1}
_VALID_CONTEXT_REFS = frozenset({*_ORDINAL_REFS, "all", "active"})


def _normalize_context_ref(raw) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if not s or s == "null":
        return None
    if s in _VALID_CONTEXT_REFS:
        return s
    return None


def _resolve_ordinal(ids: list[str], ref: str) -> Optional[str]:
    """None past the end of the list: there is no answer, so the caller asks which email is meant."""
    position = _ORDINAL_REFS[ref]
    return ids[position] if len(ids) > max(position, 0) else None


def _context_matches_request(ctx: ConversationContext, top_k: int, filters: dict | None) -> bool:
    if not ctx.search_key:
        return False
    return ctx.search_key == _conversation_search_key(top_k, filters)


def _build_chat_context_dict(
    mode: str,
    result_ids: list[str],
    active_email_id: Optional[str],
    top_k: int,
    filters: dict | None,
) -> dict:
    """What the page sends back with the next message (see ConversationContext)."""
    return {
        "result_ids": result_ids,
        "active_email_id": active_email_id,
        "mode": mode,
        "search_key": _conversation_search_key(top_k, filters),
    }


# One search and its best 5 emails can't answer these kinds of questions (see Intent), so the agent does.
# When Claude isn't sure, too: there a simple question costs a little more, but here a hard one gets a wrong answer.
_AGENT_KINDS = {"list", "count", "newest", "summary", "to_do", "several", "unsure"}


def is_action(intent: dict) -> bool:
    """The user asks for a change or a text, not for an answer. Only then does the agent get the tools for it."""
    return intent["kind"] == "action"


def needs_agent(intent: dict) -> bool:
    """The router: Claude says what kind of question it is, and this decides who answers it."""
    if is_action(intent):  # also if it looks like small talk ("yes, do it") or isn't clear: the agent knows what is open
        return True
    return intent["kind"] in _AGENT_KINDS and intent["mode"] != "chitchat" and not intent["needs_clarification"]


def _on_page(p: Prepared) -> str:
    """What Claude has to know about an earlier draft or proposal: it doesn't see the page."""
    if p.kind == "draft":
        return (f"(On the page: the reply you wrote with write_draft to {p.to} about \"{p.subject}\". You haven't sent it, and you can't.)"
                f"\n<draft>\n{p.text}\n</draft>")
    if p.kind == "event":
        now = {"waiting": 'The user hasn\'t clicked "Add to calendar" yet', "approved": "It is in the calendar now",
               "over": "Its day has passed"}[p.state]
        return f"(On the page: a proposal to add this to the calendar: {p.title}, {p.date} {p.time or ''}".rstrip() + f". {now}.)"
    if p.kind == "watch":
        now = {"waiting": "The user hasn't clicked its button yet, so nothing is being watched for", "approved": "It is running",
               "over": "It has ended"}[p.state]
        return f"(On the page: a proposal to tell the user when this arrives: {p.what}. {now}.)"
    if p.kind == "stop":
        now = "It is still running" if p.state == "waiting" else "It is no longer running"
        return f"(On the page: the watch for this, with a button to stop it: {p.what}. {now}.)"
    now = {"waiting": 'The user hasn\'t clicked "Mark as done" yet', "approved": "The user clicked it, and it is done",
           "over": "It is no longer open"}[p.state]
    return f"(On the page: a proposal to mark this as done: {p.what}. {now}.)"


def _turn(m: ChatMessage) -> dict:
    return {"role": m.role, "content": "\n\n".join([m.content, *map(_on_page, m.prepared)])}


async def _offer(db, session_id: str, question: str, since: datetime) -> dict | None:
    """What goes under an answer that found nothing, if the user seems to wait for an email: the button that starts a watch,
    or the one that is already running. It is the only thing Sherlock offers without being asked, and it's from the app and not
    from the agent."""
    running = await watches.running(db, session_id)
    expected = watches.described(await expected_email(question, [w["what"] for w in running]))
    for n, watch in enumerate(running, 1):
        if expected.casefold() in (f"w{n}", watch["what"].casefold()):
            return watches.stop_item(watch)
    return watches.start_item(expected, False, since) if expected and not re.fullmatch(r"W\d+", expected, re.IGNORECASE) else None


def _latest_user_message(messages: list[ChatMessage]) -> str:
    """Return the most recent user message — this is the active search intent."""
    for m in reversed(messages):
        if m.role == "user" and m.content.strip():
            return m.content.strip()
    return ""


# message_timestamp and stored_at are internal; chat SSE uses plain json.dumps, which cannot encode datetimes.
_STRIP_FIELDS = {"embedding", "emb_subject", "emb_body", "owner_session", "_id", "message_timestamp", *search.BODY_FIELDS, *search.WATCH_FIELDS, *search.CASE_FIELDS}


def _results_for_client(docs: list[dict]) -> list[dict]:
    return [{k: v for k, v in d.items() if k not in _STRIP_FIELDS} for d in docs[:5]]


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


def _step(tool: str, words: str | None = None, emails: list | None = None) -> str:
    """The status event for one look-up."""
    now, done = _STEPS.get(tool, _STEPS["list_emails"])
    if words:
        now, done = f"Searching for “{words}”", f"Searched for “{words}”"
    elif isinstance(emails, list):  # Claude can call a tool in a wrong way
        count = f"{len(emails)} email{'' if len(emails) == 1 else 's'}"
        now, done = f"Reading {count}", f"Read {count}"
    return _sse({"type": "status", "text": now, "done": done})


async def chat_stream(db, req: ChatRequest, session_id: str, mail_since: datetime | None = None):
    """SSE generator: meta event → token events → done event, or an error event at any point.

    During a long sync, only the mail since `mail_since` is all there.
    """
    try:
        async for event in _chat_events(db, req, session_id, mail_since):
            yield event
    except Exception:
        # The response has already started, so this can't become an HTTP error.
        logger.exception("chat reply failed")
        yield _sse({"type": "error",
                    "detail": "Sorry, something went wrong and I couldn't finish this reply. Please try again."})


async def _agent_events(db, req: ChatRequest, session_id: str, intent: dict, accounts: list[str],
                        messages: list[dict], shown_ids: list[str], offer, follows_cases: bool, mail_since: datetime | None):
    """The agent's reply. Its emails are known only at the end, so here the meta event comes after the text."""
    about = {"intent": intent, "clarification": None, "gmailAuthEmail": accounts[0] if accounts else None, "accounts": accounts}
    if accounts and not await mail_agent.count_question(db, accounts[0]):
        yield _sse({"type": "meta", "mode": "answer", "results": [], **about,
                    "context": _build_chat_context_dict("answer", shown_ids, None, req.top_k, None)})
        yield _sse({"type": "token", "text": _DAY_LIMIT_NOTE})
        yield _sse({"type": "done"})
        return
    mode, ids, total = "answer", [], None  # ids: the emails it cites, or the list the user asked for
    behind: list[str] = []  # the emails that what it prepared is about
    used: list[str] = []  # and the other ones a draft has something from
    open_id = (req.active_email_id or "").strip() or None
    action = is_action(intent)
    discussed = req.context.active_email_id if action and shown_ids else None
    in_cases = False  # an answer from there can have no email, and new emails about them are told anyway
    async for event in mail_agent.answer(db, session_id, messages, req.utc_offset, shown_ids, open_id, action, discussed, follows_cases, mail_since):
        if event["type"] == "tools":
            ids = []
            in_cases = in_cases or any(call["name"] == "get_cases" for call in event["calls"])
            for call in event["calls"]:
                yield _step(call["name"], call["input"].get("words"), call["input"].get("numbers"))
        elif event["type"] == "list":
            mode, ids, total = "find", event["ids"], event["count"]
        else:
            if event["type"] == "citation" and event["id"] not in ids:
                ids.append(event["id"])
            if event["type"] == "prepared" and event["item"].get("stored"):
                behind.append(event["item"]["email_id"])
                used += [e["id"] for e in event["item"].get("emails", [])]
            yield _sse(event)
    if not action and not ids and not in_cases and (item := await offer()):
        yield _sse({"type": "prepared", "item": item})
    # The page numbers the emails under an answer too, so "the second one" counts in these from now on.
    # After proposals, it is the email of the second one, also if two come from the same email.
    listed = behind or ids
    context = _build_chat_context_dict(mode, listed, listed[0] if len(set(listed)) == 1 else None, req.top_k, None)
    if action and not listed and shown_ids:  # it only asked something, or pointed to a button
        context = req.context.model_dump()
    on_page = ids if mode == "find" else list(dict.fromkeys([*ids, *behind, *used]))  # a list shows every email it gets
    yield _sse({"type": "meta", "mode": mode, "total": total, **about, "context": context,
                "results": await search.fetch_emails_by_ids_ordered(db, session_id, on_page, accounts)})
    yield _sse({"type": "done"})


async def _chat_events(db, req: ChatRequest, session_id: str, mail_since: datetime | None):
    query_text = _latest_user_message(req.messages)
    if not query_text:
        yield _sse({"type": "error", "detail": "Add at least one user message with text."})
        return

    # Acknowledge immediately — keeps nginx alive and gives the browser instant feedback
    # while understand_query + semantic_search run (can take a few seconds).
    yield _sse({"type": "thinking"})

    asked_at = datetime.now(timezone.utc)
    still_arriving = _STILL_ARRIVING if mail_since else ""
    history = [_turn(m) for m in req.messages[:-1]]
    filters = req.filters.model_dump() if req.filters else None
    prior_ok = req.context is not None and _context_matches_request(req.context, req.top_k, filters)

    connected_accounts = await gmail.list_connected_emails(db, session_id=session_id)
    gmail_auth_email = connected_accounts[0] if connected_accounts else None
    if not connected_accounts and not search.ALLOW_SEED:
        # Checked before any Claude call, so visitors without Gmail can't use up the quota.
        yield _sse({"type": "meta", "mode": "clarify", "results": [], "intent": None,
                    "clarification": None, "gmailAuthEmail": None,
                    "accounts": [], "context": None})
        yield _sse({"type": "token", "text": "Connect your Gmail account first, then I can search your emails."})
        yield _sse({"type": "done"})
        return
    companies = await cases.companies(db, session_id)
    intent = await understand_query_async(query_text, history=history, today=req.today, companies=companies)
    question = intent.get("question") or query_text  # makes sense without the conversation
    offer = functools.partial(_offer, db, session_id, question, asked_at)  # it asks Claude, so only if nothing was found

    action = is_action(intent)

    if intent.get("needs_clarification") and not action:
        ctx_out = req.context.model_dump() if prior_ok else None
        clarify_q = intent.get("clarifying_question") or "Could you give me more details?"
        yield _sse({"type": "meta", "mode": "clarify", "results": [], "intent": intent,
                    "clarification": clarify_q, "gmailAuthEmail": gmail_auth_email,
                    "accounts": connected_accounts, "context": ctx_out})
        yield _sse({"type": "token", "text": clarify_q})
        yield _sse({"type": "done"})
        return

    mode = intent.get("mode") or "find"
    uses_prior = bool(intent.get("uses_prior_context"))
    context_ref = _normalize_context_ref(intent.get("context_ref"))
    candidates: list[dict] = []
    preloaded_email: Optional[dict] = None

    # If the user has an email open, treat ambiguous "chitchat" as a question about that email.
    # e.g. "what is 10 concepts" while reading an email should use answer mode, not chitchat.
    if mode == "chitchat" and (req.active_email_id or "").strip():
        mode = "answer"
        uses_prior = True

    if mode == "chitchat" and not action:
        ctx_out = req.context.model_dump() if prior_ok else None
        yield _sse({"type": "meta", "mode": "chitchat", "results": [], "intent": intent,
                    "clarification": None, "gmailAuthEmail": gmail_auth_email,
                    "accounts": connected_accounts, "context": ctx_out})
        system, user_p, max_tok = chitchat_prompt(query_text)
        async for chunk in stream_call(f"{system}\n{today_line(req.today)}", user_p, max_tok):
            yield _sse({"type": "token", "text": chunk})
        yield _sse({"type": "done"})
        return

    # On the quick path only find shows a list, so other replies keep the one ordinals already count in.
    shown_ids = req.context.result_ids[:LISTED] if prior_ok else []
    summarize_shown = False

    # The quick path answers a follow-up from the open email or the ones shown last, and reads up to 5.
    # The agent can read more, or look up again what "You have 8 unread emails" was about.
    open_id = (req.active_email_id or "").strip()
    can_follow_up = 1 <= len(shown_ids) <= EVIDENCE_EMAILS if context_ref == "all" else shown_ids or open_id
    for_agent = needs_agent(intent) or (uses_prior and not can_follow_up)
    if action or (for_agent and not filters):  # the agent doesn't know the request's filters
        messages = [*conversation(history), {"role": "user", "content": query_text}]
        async for event in _agent_events(db, req, session_id, intent, connected_accounts, messages, shown_ids, offer, companies is not None, mail_since):
            yield event
        return

    # Follow-up: which of the emails already discussed does the user mean?
    if uses_prior and prior_ok and mode in ("answer", "extract", "summarize"):
        tid: Optional[str] = None
        if context_ref in _ORDINAL_REFS:
            # "The second one" names a result explicitly, so it beats the email open in the reader.
            tid = _resolve_ordinal(shown_ids, context_ref)
        elif mode == "summarize" and context_ref == "all":
            found = [await search.fetch_email_doc(db, session_id, i, connected_accounts) for i in dict.fromkeys(shown_ids)]
            candidates = [e for e in found if e]
            summarize_shown = bool(candidates)
        else:
            discussed = req.context.active_email_id
            tid = (req.active_email_id or "").strip() or (discussed if mode == "summarize" else None)
            if not tid:
                # After an answer, "is it coming today?" can need another email about the same order.
                # After a list, "the onsite one" describes one of the emails in it.
                yield _step("search_emails")
                sr = await search.semantic_search(db, query_text, session_id, req.top_k, filters=filters, intent=intent,
                                                  within=None if discussed else shown_ids, discussed=discussed)
                candidates = list(sr.get("results") or [])
                tid = candidates[0]["id"] if candidates else None
        if tid:
            preloaded_email = await search.fetch_email_doc(db, session_id, tid, connected_accounts)
        if context_ref in _ORDINAL_REFS and not preloaded_email:
            # Never answer from a different email than the one the user pointed at.
            n = len(shown_ids)
            clarify_q = (
                f"I only showed {n} email{'' if n == 1 else 's'} last time. Which one do you mean?"
                if tid is None
                else f"I can't open that email anymore. Sherlock only covers the last {WINDOW.days} days of your connected accounts."
            )
            yield _sse({"type": "meta", "mode": "clarify", "results": [], "intent": intent,
                        "clarification": clarify_q, "gmailAuthEmail": gmail_auth_email,
                        "accounts": connected_accounts, "context": req.context.model_dump()})
            yield _sse({"type": "token", "text": clarify_q})
            yield _sse({"type": "done"})
            return

    # Everything else is a new search.
    if not preloaded_email and not summarize_shown:
        yield _step("search_emails")
        sr = await search.semantic_search(db, query_text, session_id, req.top_k,
                                          history=history, filters=filters, intent=intent)
        candidates = list(sr.get("results") or [])
        gmail_auth_email = sr.get("gmailAuthEmail", gmail_auth_email)
        connected_accounts = list(sr.get("accounts") or connected_accounts)

    # Build prompt per mode
    system: str = ""
    user_p: str = ""
    fitted: list[dict] = []
    max_tok: int = 512
    ctx_dict: dict = {}
    results_for_meta: list[dict] = candidates
    user_time = timezone(timedelta(minutes=req.utc_offset))

    if mode in ("answer", "extract"):
        # The email pointed at or open goes first, then the search results, best first.
        first = preloaded_email["id"] if preloaded_email else open_id
        ids = [i for i in dict.fromkeys([first, *(c["id"] for c in candidates)]) if i]
        evidence = []
        for email_id in ids[:EVIDENCE_EMAILS]:
            doc = await search.fetch_email_doc(db, session_id, email_id, connected_accounts)
            if not doc:
                continue  # it left the 7 days, or its account was disconnected, since the search
            if doc.get("body") is None:  # synced before bodies were stored
                doc["body"] = await gmail.fetch_body(db, session_id, email_id, doc.get("accountEmail", ""))
            evidence.append(doc)
        if not evidence:
            ctx_dict = _build_chat_context_dict(mode, shown_ids, None, req.top_k, filters)
            yield _sse({"type": "meta", "mode": mode, "results": [], "intent": intent,
                        "clarification": None, "gmailAuthEmail": gmail_auth_email,
                        "accounts": connected_accounts, "context": ctx_dict})
            yield _sse({"type": "token", "text": "I couldn't find a relevant email to answer that question from." + still_arriving})
            if item := await offer():
                yield _sse({"type": "prepared", "item": item})
            yield _sse({"type": "done"})
            return
        yield _step("read_emails", emails=evidence)
        fitted = await fit_evidence(db, question, evidence)
        logger.info("rag_context mode=%s emails=%s stored_chars=%s sent_chars=%s", mode, len(fitted),
                    sum(len(e.get("body") or "") for e in evidence), sum(len(e["body"]) for e in fitted))
        write_prompt = answer_prompt if mode == "answer" else extract_prompt
        system, user_p, max_tok = write_prompt(question, [with_dates(e, user_time) for e in fitted], open_id)
        # The best email goes first: the page builds its suggestions from it.
        results_for_meta = evidence
        best_id = evidence[0]["id"]
        ctx_dict = _build_chat_context_dict(mode, shown_ids or [best_id], best_id, req.top_k, filters)

    elif mode == "summarize":
        one = preloaded_email
        if not one and not summarize_shown and (req.active_email_id or "").strip():
            one = await search.fetch_email_doc(db, session_id, req.active_email_id.strip(), connected_accounts)
        emails_to_summarize = [one] if one else candidates[:5]
        yield _step("read_emails", emails=emails_to_summarize)
        enriched = []
        for e in emails_to_summarize:
            if not e.get("body"):
                stored = await search.fetch_email_doc(db, session_id, e["id"], connected_accounts)
                # Mail synced before bodies were stored still needs Gmail until the next sync.
                fetched = (stored or {}).get("body") or await gmail.fetch_body(
                    db, session_id, e["id"], e.get("accountEmail", ""))
                enriched.append({**e, "body": fetched} if fetched else e)
            else:
                enriched.append(e)
        emails_to_summarize = enriched
        max_raw = max((len(e.get("body") or "") for e in emails_to_summarize), default=0)
        logger.info("rag_context mode=summarize email_count=%s max_raw_body_len=%s",
                    len(emails_to_summarize), max_raw)
        system, user_p, max_tok = summarize_prompt([with_dates(e, user_time) for e in emails_to_summarize], question)
        results_for_meta = emails_to_summarize
        ids = [e["id"] for e in emails_to_summarize]
        ctx_dict = _build_chat_context_dict("summarize", shown_ids or ids, ids[0] if len(ids) == 1 else None,
                                            req.top_k, filters)

    else:  # find (default)
        if not candidates:
            ctx_dict = _build_chat_context_dict("find", [], None, req.top_k, filters)
            yield _sse({"type": "meta", "mode": "find", "results": [], "intent": intent,
                        "clarification": None, "gmailAuthEmail": gmail_auth_email,
                        "accounts": connected_accounts, "context": ctx_dict})
            yield _sse({"type": "token", "text": "I couldn't find any emails matching that description. Try rephrasing or adding more details." + still_arriving})
            if item := await offer():
                yield _sse({"type": "prepared", "item": item})
            yield _sse({"type": "done"})
            return
        ctx_dict = _build_chat_context_dict("find", [c["id"] for c in candidates], None, req.top_k, filters)
        system, user_p, max_tok = find_prompt(question, [with_dates(c, user_time) for c in candidates])

    # Send meta (results + context) before text starts streaming
    yield _sse({"type": "meta", "mode": mode, "results": _results_for_client(results_for_meta),
                "intent": intent, "clarification": None, "gmailAuthEmail": gmail_auth_email,
                "accounts": connected_accounts, "context": ctx_dict})

    said = ""
    cited: list[str] = []  # the emails cited, in the order the reply first uses them
    reply = stream_call(f"{system}\n{today_line(req.today)}", user_p, max_tok)
    names = [(parseaddr(written_by(e))[0] or written_by(e), e.get("subject") or "") for e in fitted]
    async for piece in fill_gaps(read_marks(reply), names) if fitted else reply:
        if isinstance(piece, str):
            said += piece
            yield _sse({"type": "token", "text": piece})
            continue
        number, claim = piece
        if not 1 <= number <= len(fitted):
            continue
        email_id = fitted[number - 1]["id"]
        if email_id not in cited:
            cited.append(email_id)
        # The quote is copied from the email, not written by Claude, so the user can check the claim against it.
        yield _sse({"type": "citation", "n": cited.index(email_id) + 1, "id": email_id,
                    "quote": matching_quote(claim, fitted[number - 1]["body"])})

    if cited:
        # Follow-ups continue from the email the answer came from, not the best search result.
        ctx_dict = _build_chat_context_dict(mode, shown_ids or cited[:1], cited[0], req.top_k, filters)
    elif mode in ("answer", "extract") and said and not said.startswith(NOT_FOUND):
        yield _sse({"type": "token", "text": "\n\nI couldn't link this answer to an email, so check it before you rely on it."})
    # It can cite an email and still say that what the user asked for isn't there: "I couldn't find that. The last email from them [1] ..."
    not_there = said.startswith("I couldn't find")
    if mode in ("answer", "extract") and not_there and still_arriving:
        yield _sse({"type": "token", "text": still_arriving})
    if mode in ("answer", "extract") and (not cited or not_there) and (item := await offer()):
        yield _sse({"type": "prepared", "item": item})
    yield _sse({"type": "done", "context": ctx_dict})
