"""Finds the user's stored emails, by meaning or by ID."""

import asyncio
import logging
import os
from datetime import timedelta
from typing import Optional

from fastapi import HTTPException
from pymongo.errors import PyMongoError

import gmail
from agent_search import rerank_async, understand_query_async
from chunk_index import INDEX_VERSION
from email_scope import eligible_filter
from embeddings import encode
from retrieval import rank_emails

logger = logging.getLogger(__name__)

# Local development only: turns on /emails/seed and lets search run without a connected Gmail.
ALLOW_SEED = os.getenv("ALLOW_SEED") == "1"


# Stored parsing output. Prompts read it from the database; result lists sent to the browser
# never carry it (the reader panel fetches its own copy).
BODY_FIELDS = ("body", "body_sections", "content_hash", "attachment_names", "index_version", "passage")
_TASK_FIELDS = ("to", "cc", "isPromo", "tasks_checked", "task_failures")  # only tasks.py reads these
WATCH_FIELDS = ("stored_at", "compared_with", "watch_failures")  # and only watch_mail.py these
CASE_FIELDS = ("cases_checked", "case_failures")  # and only case_mail.py these


def _strip_email_for_api(doc: dict, score: float = 0.0) -> dict:
    row = {
        k: v
        for k, v in doc.items()
        if k not in ("embedding", "emb_subject", "emb_body", "owner_session", "_id", "message_timestamp", *BODY_FIELDS, *_TASK_FIELDS, *WATCH_FIELDS, *CASE_FIELDS)
    }
    row["score"] = score
    return row


async def fetch_email_doc(db, session_id: str, email_id: str, accounts: list[str]) -> Optional[dict]:
    """One email this session may read now (see eligible_filter), or None.

    Every lookup of one email goes through here: an ID the browser sends back, the open email, and the
    reader. `owner_session` stays on the document for internal use; API output strips it.
    """
    doc = await db["emails"].find_one(
        {"id": email_id, **eligible_filter(session_id, accounts)},
        {"_id": 0, "embedding": 0, "emb_subject": 0, "emb_body": 0},
    )
    return doc


async def fetch_emails_by_ids_ordered(
    db, session_id: str, ids: list[str], accounts: list[str], *, score: float = 0.0
) -> list[dict]:
    query = {**eligible_filter(session_id, accounts), "id": {"$in": ids}}
    found = {e["id"]: e for e in await db["emails"].find(query, {"body": 0, "body_sections": 0}).to_list(length=None)}
    return [_strip_email_for_api(found[i], score=score) for i in ids if i in found]


# Claude date hints narrow the 7-day window; eligible_filter clamps longer ranges to it.
_DATE_HINTS = {"last_week": timedelta(days=7), "last_month": timedelta(days=30), "last_year": timedelta(days=365)}
# Added to a normalized relevance score (top result = 1.0): sender matches rank first unless
# a non-match is much more relevant. A tuning value, not a measured one.
_SENDER_BOOST = 0.5
# A follow-up stays on the email being discussed if that scores at least this share of the best match.
# On the test mail, look-alikes of the right email came to 0.94 or more, and an email that didn't
# have the answer to 0.88 or less.
_STAY_SHARE = 0.92


def _is_from(email: dict, sender: str) -> bool:
    """Whether the email is from the person or company the user named. "me" is the user."""
    if sender == "me":
        sender = email.get("accountEmail") or "me"
    # Addresses have no spaces: "Bluefin Labs" writes from bluefinlabs.example.
    return "".join(sender.lower().split()) in "".join((email.get("sender") or "").lower().split())


async def semantic_search(
    db,
    query_text: str,
    session_id: str,
    top_k: int = 5,
    history: list[dict] | None = None,
    filters: dict | None = None,
    intent: dict | None = None,
    within: list[str] | None = None,
    discussed: str | None = None,
    rerank: bool = True,
) -> dict:
    """`within` limits the search to these email IDs. `discussed` is the email a follow-up is about:
    it comes first unless another one is clearly a better match. Without `rerank`, Claude isn't asked to
    order the results."""
    connected_accounts = await gmail.list_connected_emails(db, session_id=session_id)
    gmail_auth_email = connected_accounts[0] if connected_accounts else None
    q = query_text.strip()
    # /ask has no check of its own: without Gmail there is nothing to search, so skip Claude.
    if not q or not (connected_accounts or ALLOW_SEED):
        return {"results": [], "gmailAuthEmail": gmail_auth_email, "accounts": connected_accounts}

    try:
        if intent is None:
            intent = await understand_query_async(q, history=history)

        # If Claude needs clarification, return the question without running a search
        if intent.get("needs_clarification"):
            return {
                "results": [],
                "gmailAuthEmail": gmail_auth_email,
                "accounts": connected_accounts,
                "intent": intent,
                "clarification": intent.get("clarifying_question"),
            }

        search_q = intent.get("search_query") or q
        sender_hint = intent.get("sender") or ""

        # Scope, filter chips, and an explicit date range are hard filters: no match, no results.
        # A sender Claude inferred only boosts ranking (below), because the guess can be wrong.
        chips = filters or {}
        scope = eligible_filter(
            session_id,
            connected_accounts,
            account_email=(chips.get("account_email") or "").strip() or None,
            unread_only=bool(chips.get("unread_only")),
            has_attachment=bool(chips.get("has_attachment")),
            newer_than=_DATE_HINTS.get(intent.get("date_hint")),
        )
        if within is not None:
            scope["id"] = {"$in": within}
        try:
            # Search reads chunks instead of bodies. Answer paths load the body of the email they use.
            # emb_subject and emb_body are on mail stored before search used chunks.
            candidates = await db["emails"].find(
                scope, {"_id": 0, "owner_session": 0, "body": 0, "body_sections": 0, "emb_subject": 0, "emb_body": 0}
            ).to_list(length=None)
            # Chunks have no scope of their own, so take only those of the emails above. Vectors from
            # an older model can't be compared with the query's, so mail not indexed again yet has none.
            indexed = [e["id"] for e in candidates if e.get("index_version") == INDEX_VERSION]
            chunks = await db["email_chunks"].find(
                {"ingest_key": session_id, "email_id": {"$in": indexed}},
                {"_id": 0, "email_id": 1, "text": 1, "embedding": 1},
            ).to_list(length=None)
        except PyMongoError as e:
            raise HTTPException(
                status_code=503,
                detail=f"MongoDB unavailable (check MONGODB_URI, network, TLS): {e}",
            ) from e

        if not candidates:
            return {
                "results": [],
                "gmailAuthEmail": gmail_auth_email,
                "accounts": connected_accounts,
                "intent": intent,
            }

        ranked = await asyncio.to_thread(rank_emails, search_q, encode([search_q])[0], candidates, chunks)
        for email, (score, passage) in zip(candidates, ranked):
            if sender_hint and _is_from(email, sender_hint):
                score += _SENDER_BOOST
            email["score"], email["passage"] = round(score, 4), passage
        # The reranker orders the best 15 by reading each one's best chunk. The best 30 cost twice as much
        # and rarely help: with 200 test emails they had the right one in 3 more of 417 searches, with 300 in 6.
        pre_results = sorted(candidates, key=lambda e: e["score"], reverse=True)[:15]

        same = next((e for e in pre_results if e["id"] == discussed), None)
        if same and same["score"] >= _STAY_SHARE * pre_results[0]["score"]:
            results = [same, *(e for e in pre_results if e is not same)][:top_k]
        elif not rerank:
            results = pre_results[:top_k]
        else:
            # The question, not the search words: only it says who wrote the email ("what did I tell Maya?").
            results = await rerank_async(intent.get("question") or q, pre_results, top_k)
        if logger.isEnabledFor(logging.DEBUG) and results:
            tops = [round(float(x.get("score", 0)), 4) for x in results[:5]]
            logger.debug("semantic_search pre_k=%s top_scores=%s", len(pre_results), tops)
        return {
            "results": results,
            "gmailAuthEmail": gmail_auth_email,
            "accounts": connected_accounts,
            "intent": intent,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Search failed: {e}") from e
