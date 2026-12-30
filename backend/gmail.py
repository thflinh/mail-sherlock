"""The user's connected Gmail: which accounts, the saved Google access, and the text of one email."""

import asyncio
import base64
import json
import logging
import re
import threading
from email.utils import getaddresses
from typing import Callable, Optional

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
DRAFTS_SCOPE = "https://www.googleapis.com/auth/gmail.compose"  # only asked for when the user wants a draft in Gmail
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"  # only asked for when the user turns on Google Calendar
RETRIES = 5  # for rate limits, server errors, and lost connections, waiting longer each time


async def get_account_rows(db, session_id: Optional[str] = None) -> list[dict]:
    if not session_id:
        return []
    return await db["gmail_accounts"].find({"owner_session": session_id}).sort("_id", 1).to_list(length=None)


async def list_connected_emails(db, session_id: Optional[str] = None) -> list[str]:
    rows = await get_account_rows(db, session_id=session_id)
    out = []
    for r in rows:
        e = (r.get("email") or "").strip()
        if e and e not in out:
            out.append(e)
    return out


async def user_name(db, session_id: str, accounts: list[str]) -> str:
    """The name on mail the user sent from one of these accounts, or ""."""
    by_user = [re.compile(re.escape(a), re.IGNORECASE) for a in accounts]
    sent = await db["emails"].find_one({"owner_session": session_id, "sender": {"$in": by_user}}, {"sender": 1})
    return getaddresses([sent["sender"]])[0][0] if sent else ""


async def credentials_from_row(row: dict) -> Optional[Credentials]:
    tj = row.get("token_json")
    if not tj:
        return None
    return Credentials.from_authorized_user_info(json.loads(tj))  # with the permissions it was saved with


async def persist_refreshed_credentials(db, email: str, creds: Credentials) -> None:
    await db["gmail_accounts"].update_one({"email": email.strip()}, {"$set": {"token_json": creds.to_json()}})


async def fresh_credentials(db, account: dict) -> Credentials:
    """Raises a RefreshError if the app has no access to this account anymore."""
    creds = await credentials_from_row(account)
    if not creds:
        raise RefreshError(f"No saved Google access for {account['email']}")
    if not creds.valid:
        await asyncio.to_thread(creds.refresh, GoogleRequest())
        await persist_refreshed_credentials(db, account["email"], creds)
    return creds


async def open_mailbox(db, account: dict) -> Callable:
    """A function that returns Gmail's `messages()` for this account, for use in worker threads. Raises like fresh_credentials."""
    creds = await fresh_credentials(db, account)
    # Gmail's client can't be shared between threads, so each worker thread builds one and reuses it.
    thread = threading.local()

    def messages():
        if not hasattr(thread, "gmail"):
            thread.gmail = build("gmail", "v1", credentials=creds)
        return thread.gmail.users().messages()

    return messages


def _extract_body(payload: dict) -> str:
    """Safely extract plain-text body from a Gmail message payload (handles nested parts)."""
    parts = payload.get("parts") or []
    for part in parts:
        mime = part.get("mimeType", "")
        if mime == "text/plain":
            data = part.get("body", {}).get("data")
            if data:
                return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
        # recurse into multipart/* containers
        if mime.startswith("multipart/"):
            nested = _extract_body(part)
            if nested:
                return nested
    # top-level body fallback (non-multipart messages)
    data = payload.get("body", {}).get("data")
    if data:
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
    return ""


async def fetch_payload(db, session_id: str, email_id: str, account_email: str) -> dict:
    """The headers and parts of one email from Gmail, or {} if Gmail can't be reached."""
    rows = await get_account_rows(db, session_id=session_id)
    row = next(
        (r for r in rows if (r.get("email") or "").strip() == account_email),
        rows[0] if rows else None,
    )
    if not row:
        return {}
    creds = await credentials_from_row(row)
    if not creds:
        return {}
    if creds.expired and creds.refresh_token:
        try:
            await asyncio.to_thread(creds.refresh, GoogleRequest())
            await persist_refreshed_credentials(db, account_email, creds)
        except Exception:
            return {}

    def _do_fetch():
        svc = build("gmail", "v1", credentials=creds)
        raw = svc.users().messages().get(userId="me", id=email_id, format="full").execute()
        return raw.get("payload", {})

    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(None, _do_fetch)
    except Exception as exc:
        logger.warning("Could not fetch email %s: %s", email_id, exc)
        return {}


async def fetch_body(db, session_id: str, email_id: str, account_email: str) -> str:
    """The plain text of one email from Gmail, for AI features, or ""."""
    return _extract_body(await fetch_payload(db, session_id, email_id, account_email))
