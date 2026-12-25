"""Claude multi-mode email agent for mail-sherlock.

Modes: find, answer, summarize, extract, chitchat
Each mode has a dedicated prompt strategy.
"""

from __future__ import annotations

import logging
from typing import AsyncGenerator

from claude import SETTINGS
from claude import client as _client
from passage_select import body_for_llm

logger = logging.getLogger(__name__)

SUMMARY_CHARS = 24_000  # email text in one summary prompt, shared by its emails


def _format_candidates(emails: list[dict]) -> str:
    lines = []
    for i, e in enumerate(emails):
        lines.append(
            f"[{i+1}] From: {e.get('sender','')} | Date: {e.get('date','')} "
            f"| Subject: {e.get('subject','')} | Preview: {e.get('snippet','')[:200]}"
        )
    return "\n".join(lines)


# ── Mode 1: find ──────────────────────────────────────────────────────────────

_FIND_SYSTEM = """You are Sherlock, a personal email assistant. The user wants to find emails.
You have been given a list of candidate emails that were retrieved by semantic search.
Write a short natural-language intro (1-2 sentences): mention the most relevant result briefly, then invite the user to click one to explore it.
Example ending: "Click any result to read it and I'll help you dig in."
Do not add bullet points or headers. Just the intro sentence(s)."""


# ── Mode 2: answer ────────────────────────────────────────────────────────────

_ANSWER_SYSTEM = """You are Sherlock, a personal email assistant. The user has a question about a specific email.
Read the email carefully and answer the question directly and concisely.
Cite the relevant part of the email when possible (e.g., "Section 4 says...").
If the answer is not in the email, say so clearly — do not guess."""


# ── Mode 3: summarize ─────────────────────────────────────────────────────────

_SUMMARIZE_SYSTEM = """You are Sherlock, a personal email assistant. Summarize the following email(s) clearly and concisely.
Focus on: key information, any actions required, decisions made, deadlines mentioned.
Write in plain English. Be brief but complete.
If there are multiple emails, synthesize them into a coherent summary — don't just list each one."""


# ── Mode 4: extract ───────────────────────────────────────────────────────────

_EXTRACT_SYSTEM = """You are a data extraction assistant. Find the value in the email that answers the question.
Return the value as plainly as possible — just the value, no preamble.
If not found, say exactly: "Not mentioned in this email." """


# ── Mode 5: chitchat ──────────────────────────────────────────────────────────

_CHITCHAT_SYSTEM = """You are Sherlock, a friendly personal email assistant.
Respond conversationally. Keep it brief (1-3 sentences).
If the user seems to want to search for something, gently prompt them.
Never pretend to have searched when you haven't."""


# ── Streaming support ─────────────────────────────────────────────────────────

async def stream_call(system: str, user: str, max_tokens: int = 1024) -> AsyncGenerator[str, None]:
    """Async generator: stream Claude's reply. Raises if there is no complete reply.

    Retries once, but only while nothing has been sent: a retry after that would answer twice.
    """
    if not _client:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    for last_try in (False, True):
        sent = False
        try:
            async with _client.messages.stream(
                **SETTINGS, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}]
            ) as stream:
                async for text in stream.text_stream:
                    sent = True
                    yield text
                stopped = (await stream.get_final_message()).stop_reason
            if sent and stopped != "refusal":
                return
            raise RuntimeError(f"Claude sent no complete reply: {stopped}")
        except Exception as exc:
            if sent or last_try:
                raise
            logger.warning("Claude stream failed (%s) — retrying.", exc)


def find_prompt(query: str, candidates: list[dict]) -> tuple[str, str, int]:
    candidate_text = _format_candidates(candidates)
    user = (
        f'User query: "{query}"\n\n'
        f"Candidate emails:\n{candidate_text}\n\n"
        f"Write 1-2 sentences summarizing what you found. Be specific and conversational."
    )
    return _FIND_SYSTEM, user, 1024


def answer_prompt(question: str, email: dict) -> tuple[str, str, int]:
    body = (email.get("body") or email.get("snippet") or "")[:8000]
    user = (
        f"Email from: {email.get('sender','')}\n"
        f"Subject: {email.get('subject','')}\n"
        f"Date: {email.get('date','')}\n"
        f"Body:\n{body}\n\n"
        f"Question: {question}"
    )
    return _ANSWER_SYSTEM, user, 2048


def summarize_prompt(emails: list[dict], user_request: str) -> tuple[str, str, int]:
    ordered = sorted(emails, key=lambda x: x.get("date", ""))
    raws = [e.get("body") or e.get("snippet") or "" for e in ordered]
    # Shortest first, so whatever a short email doesn't use goes to the longer ones.
    bodies = [""] * len(raws)
    chars_left = SUMMARY_CHARS
    for done, i in enumerate(sorted(range(len(raws)), key=lambda i: len(raws[i]))):
        share = chars_left // (len(raws) - done)
        # The window leaves room for the end of the email, which body_for_llm adds.
        bodies[i], _ = body_for_llm(raws[i], user_request, max_chars=share, primary_window=share - 700)
        chars_left -= len(bodies[i])
    blocks = []
    for i, (e, body) in enumerate(zip(ordered, bodies)):
        blocks.append(
            f"--- Email {i+1} ---\n"
            f"From: {e.get('sender','')}\n"
            f"Subject: {e.get('subject','')}\n"
            f"Date: {e.get('date','')}\n"
            f"Body: {body}"
        )
    user = "\n\n".join(blocks) + f"\n\nUser's request: {user_request}"
    return _SUMMARIZE_SYSTEM, user, 4096


def extract_prompt(question: str, email: dict) -> tuple[str, str, int]:
    body = (email.get("body") or email.get("snippet") or "")[:8000]
    user = (
        f"Question: {question}\n\n"
        f"Email:\n"
        f"Subject: {email.get('subject','')}\n"
        f"From: {email.get('sender','')}\n"
        f"Date: {email.get('date','')}\n"
        f"Body:\n{body}"
    )
    return _EXTRACT_SYSTEM, user, 1024


def chitchat_prompt(message: str) -> tuple[str, str, int]:
    return _CHITCHAT_SYSTEM, message, 1024
