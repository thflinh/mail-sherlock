from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from contextlib import asynccontextmanager
from typing import Literal, Optional
import html
import json
import os
import uuid
from pathlib import Path
from urllib.parse import urlencode
import secrets
from google_auth_oauthlib.flow import Flow
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError as GmailHttpError
import asyncio
import base64
import concurrent.futures
import hashlib
import logging
import time
import threading
from datetime import date, datetime, timedelta, timezone
from pymongo import ReturnDocument, UpdateOne
from pymongo.errors import DuplicateKeyError, PyMongoError

from db import connect_db, close_db, get_db
from email_parser import parse_message
from citations import matching_quote, read_marks
from email_scope import MAIL_TTL, WINDOW, eligible_filter
from embeddings import encode, warmup
from agent_search import understand_query_async, rerank_async
from agent import (
    NOT_FOUND,
    stream_call as agent_stream_call,
    find_prompt,
    answer_prompt,
    summarize_prompt,
    extract_prompt,
    chitchat_prompt,
)
from claude import today_line
from reader import get_email_for_reader
from labels import assign_labels_bulk
from chunk_index import INDEX_VERSION, ensure_chunk_indexes, rebuild_chunks_for_emails
from evidence import EVIDENCE_EMAILS, fit_evidence
from retrieval import rank_emails
from tasks import check_new_mail, count_unchecked, ensure_task_indexes, list_open

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDENTIALS_FILE = Path(__file__).parent / "credentials.json"  # local dev fallback

LANDING_FILE = Path(__file__).parent / "static" / "index.html"
OAUTH_SUCCESS_FILE = Path(__file__).parent / "static" / "oauth_success.html"
OAUTH_ERROR_FILE = Path(__file__).parent / "static" / "oauth_error.html"

# A user is a Google account: its document in `gmail_accounts` holds the owner ID that all their data
# is stored under (`owner_session`, `ingest_key`, and the _id in `chat_history`). The cookie holds a
# random token, and `sessions` says which owner it belongs to and until when. In this file,
# `session_id` always means the owner ID, never the token.
OWNER_SESSION_COOKIE = os.getenv("OWNER_SESSION_COOKIE", "ms_owner_session")
SESSION_COOKIE_MAX_AGE = int(os.getenv("SESSION_COOKIE_MAX_AGE", str(60 * 60 * 24 * 30)))
LOGIN_STATE_COOKIE = "ms_login_state"
LOGIN_TIME_LIMIT = timedelta(minutes=10)
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
# Local development only: turns on /emails/seed and lets search run without a connected Gmail.
ALLOW_SEED = os.getenv("ALLOW_SEED") == "1"
# Sync lists only mail the app can read. Anything older would be deleted soon after it was stored
# (MAIL_TTL), and every sync would download, embed, and label it again.
SYNC_QUERY = f"newer_than:{WINDOW.days}d"
# Gmail allows each user 6,000 quota units a minute, and a full message costs 60: 100 a minute. Download
# 80 a minute, because opening an email in the app also downloads it. Each batch is saved before the
# next one starts, so the newest mail is searchable within seconds.
SYNC_BATCH = 40
BATCH_SECONDS = 30
GMAIL_RETRIES = 5  # for rate limits, server errors, and lost connections, waiting longer each time


def _random_id() -> str:
    return secrets.token_urlsafe(32)


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    # `secure` follows the public address: behind nginx, every request arrives here as plain http.
    response.set_cookie(
        key=name,
        value=value,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        path="/",
        secure=BACKEND_URL.startswith("https://"),
    )


async def _start_session(db, response: Response, session_id: str) -> None:
    """Sign this browser in as the owner `session_id`."""
    token = _random_id()
    await db["sessions"].insert_one({
        "_id": token,
        "owner_session": session_id,
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=SESSION_COOKIE_MAX_AGE),
    })
    _set_cookie(response, OWNER_SESSION_COOKIE, token, SESSION_COOKIE_MAX_AGE)


async def _resolve_session_optional(request: Request) -> Optional[str]:
    """The signed-in user's owner ID, or None."""
    token = request.cookies.get(OWNER_SESSION_COOKIE)
    if not token:
        return None
    session = await get_db()["sessions"].find_one({"_id": token, "expires_at": {"$gt": datetime.now(timezone.utc)}})
    return session["owner_session"] if session else None


async def _resolve_session(request: Request) -> str:
    """The signed-in user's owner ID. The page goes back to the landing page on any 401."""
    session_id = await _resolve_session_optional(request)
    if not session_id:
        raise HTTPException(status_code=401, detail="Sign in with Google first.")
    return session_id


def _load_credentials_config() -> dict:
    """Load Google OAuth client config from env var, falling back to local file."""
    raw = os.getenv("GOOGLE_CREDENTIALS_JSON", "").strip()
    if raw:
        return json.loads(raw)
    if CREDENTIALS_FILE.exists():
        return json.loads(CREDENTIALS_FILE.read_text())
    raise RuntimeError(
        "Google OAuth credentials not found. "
        "Set GOOGLE_CREDENTIALS_JSON env var or place credentials.json in the backend folder."
    )


async def _get_gmail_account_rows(db, session_id: Optional[str] = None) -> list[dict]:
    if not session_id:
        return []
    return await db["gmail_accounts"].find({"owner_session": session_id}).sort("_id", 1).to_list(length=None)


async def _list_connected_emails(db, session_id: Optional[str] = None) -> list[str]:
    rows = await _get_gmail_account_rows(db, session_id=session_id)
    out = []
    for r in rows:
        e = (r.get("email") or "").strip()
        if e and e not in out:
            out.append(e)
    return out


async def _connect_gmail_account(db, email: str, creds: Credentials) -> str:
    """Save the connection and return its owner ID, which is new the first time this address signs in."""

    async def save() -> dict:
        return await db["gmail_accounts"].find_one_and_update(
            {"email": email},
            {"$set": {"token_json": creds.to_json()}, "$setOnInsert": {"owner_session": _random_id()}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

    try:
        account = await save()
    except DuplicateKeyError:
        # The first sign-in in another browser created the account at the same moment. Now it exists.
        account = await save()
    return account["owner_session"]


async def _credentials_from_row(row: dict) -> Optional[Credentials]:
    tj = row.get("token_json")
    if not tj:
        return None
    return Credentials.from_authorized_user_info(json.loads(tj), SCOPES)


async def _persist_refreshed_credentials(db, email: str, creds: Credentials) -> None:
    await db["gmail_accounts"].update_one({"email": email.strip()}, {"$set": {"token_json": creds.to_json()}})


def _revoke_google_access(row: dict) -> None:
    """Take the app off the user's Google permissions. Our copy of the token is deleted either way."""
    token = json.loads(row["token_json"])
    try:
        response = GoogleRequest()(
            url="https://oauth2.googleapis.com/revoke",
            method="POST",
            headers={"content-type": "application/x-www-form-urlencoded"},
            body=urlencode({"token": token.get("refresh_token") or token.get("token") or ""}),
            timeout=10,
        )
        if response.status != 200:
            logger.warning("Google did not revoke access: %s", response.status)
    except TransportError as exc:
        logger.warning("Could not reach Google to revoke access: %s", exc)


async def _delete_mail(db, session_id: str) -> None:
    await db["email_chunks"].delete_many({"ingest_key": session_id})
    await db["emails"].delete_many({"owner_session": session_id})
    await db["tasks"].delete_many({"owner_session": session_id})


async def _fetch_body_from_gmail(
    db, session_id: str, email_id: str, account_email: str
) -> str:
    """Fetch a single email's plain-text body from Gmail on demand for AI features."""
    rows = await _get_gmail_account_rows(db, session_id=session_id)
    row = next(
        (r for r in rows if (r.get("email") or "").strip() == account_email),
        rows[0] if rows else None,
    )
    if not row:
        return ""
    creds = await _credentials_from_row(row)
    if not creds:
        return ""
    if creds.expired and creds.refresh_token:
        try:
            await asyncio.to_thread(creds.refresh, GoogleRequest())
            await _persist_refreshed_credentials(db, account_email, creds)
        except Exception:
            return ""

    def _do_fetch():
        svc = build("gmail", "v1", credentials=creds)
        raw = svc.users().messages().get(userId="me", id=email_id, format="full").execute()
        return _extract_body(raw.get("payload", {}))

    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(None, _do_fetch)
    except Exception as exc:
        logger.warning("_fetch_body_from_gmail failed for %s: %s", email_id, exc)
        return ""


def _oauth_error_html(message: str, status_code: int = 400) -> HTMLResponse:
    try:
        body = OAUTH_ERROR_FILE.read_text(encoding="utf-8")
        body = body.replace("###ERROR_MESSAGE###", html.escape(message))
    except Exception:
        # Fallback inline page if the file is missing
        safe = html.escape(message)
        body = (
            f"<!DOCTYPE html><html><head><meta charset='UTF-8'>"
            f"<title>Sign-in error</title></head>"
            f"<body style='font-family:system-ui;background:#0f0f10;color:#e5e5e5;"
            f"display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
            f"<div style='text-align:center;max-width:420px'>"
            f"<h1>Sign-in failed</h1><p style='color:#dc2626'>{safe}</p>"
            f"<p><a href='/auth/login' style='color:#9b72cf'>Try again →</a></p>"
            f"</div></body></html>"
        )
    return HTMLResponse(content=body, status_code=status_code)


def _has_attachment(payload: dict) -> bool:
    """Return True if the Gmail message payload contains at least one file attachment."""
    for part in payload.get("parts") or []:
        if part.get("filename") and part.get("body", {}).get("size", 0) > 0:
            return True
        if part.get("mimeType", "").startswith("multipart/") and _has_attachment(part):
            return True
    return False


def _gmail_message_timestamp(raw: dict) -> Optional[datetime]:
    """Gmail's internalDate (ms since epoch) as a UTC datetime; None if missing or invalid."""
    try:
        return datetime.fromtimestamp(int(raw["internalDate"]) / 1000, tz=timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        logger.warning("Gmail message %s has no usable internalDate", raw.get("id"))
        return None


def _raw_message_to_doc(raw: dict, account_email: str) -> dict:
    payload = raw.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    label_ids = raw.get("labelIds", [])
    return {
        "id": raw.get("id", ""),
        "threadId": raw.get("threadId", ""),
        "subject": headers.get("subject", "(no subject)"),
        "sender": headers.get("from", ""),
        "to": headers.get("to", ""),
        "cc": headers.get("cc", ""),
        "date": headers.get("date", ""),
        "message_timestamp": _gmail_message_timestamp(raw),
        "snippet": raw.get("snippet", ""),
        **parse_message(payload),  # full body, body_sections, content_hash, attachment_names
        "isUnread": "UNREAD" in label_ids,
        "isPromo": bool({"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL"} & set(label_ids)),
        "hasAttachment": _has_attachment(payload),
        "accountEmail": account_email,
    }


def _sync_problem(exc: Exception) -> str:
    """What the page shows when a sync stops. "reconnect" means only signing in again helps."""
    if isinstance(exc, RefreshError) and not exc.retryable:
        return "reconnect"
    if isinstance(exc, GmailHttpError):
        return f"Gmail API error: {exc.reason}"
    if isinstance(exc, (RefreshError, TransportError)):
        return "Google could not be reached."
    return "Something went wrong."


async def _store_emails(db, session_id: str, emails: list[dict]) -> None:
    """Save emails and their chunks."""
    if not emails:
        return
    ops = [UpdateOne({"id": e["id"], "owner_session": session_id}, {"$set": e}, upsert=True) for e in emails]
    await db["emails"].bulk_write(ops, ordered=False)
    await rebuild_chunks_for_emails(db, emails)
    # Last, so the next sync indexes these again if anything above fails or the server stops.
    await db["emails"].update_many(
        {"owner_session": session_id, "id": {"$in": [e["id"] for e in emails]}},
        {"$set": {"index_version": INDEX_VERSION}},
    )


async def _sync_window(db, account: dict) -> int:
    """Make the stored mail of one account match the last 14 days of Gmail.

    Returns how many new emails could not be downloaded. The next sync tries them again.
    """
    email, session_id = account["email"], account["owner_session"]
    creds = await _credentials_from_row(account)
    if not creds:
        raise RefreshError(f"No saved Google access for {email}")
    if not creds.valid:
        await asyncio.to_thread(creds.refresh, GoogleRequest())
        await _persist_refreshed_credentials(db, email, creds)

    # Gmail's client can't be shared between threads, so each worker thread builds one and reuses it.
    thread = threading.local()

    def messages():
        if not hasattr(thread, "gmail"):
            thread.gmail = build("gmail", "v1", credentials=creds)
        return thread.gmail.users().messages()

    def list_page(params: dict) -> dict:
        return messages().list(userId="me", q=SYNC_QUERY, maxResults=500, **params).execute(num_retries=GMAIL_RETRIES)

    def download(email_id: str) -> dict:
        raw = messages().get(userId="me", id=email_id, format="full").execute(num_retries=GMAIL_RETRIES)
        return {**_raw_message_to_doc(raw, email), "owner_session": session_id}

    def is_deleted(email_id: str) -> bool:
        try:
            raw = messages().get(userId="me", id=email_id, format="minimal").execute(num_retries=GMAIL_RETRIES)
        except GmailHttpError as exc:
            return exc.resp.status == 404
        return bool({"TRASH", "SPAM"} & set(raw.get("labelIds", [])))

    loop = asyncio.get_running_loop()
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:

        async def list_ids(**params) -> dict[str, None]:
            """Every matching ID, newest first. A failure on any page raises: nothing may be deleted then."""
            ids: dict[str, None] = {}
            while True:
                page = await loop.run_in_executor(pool, list_page, params)
                ids.update((m["id"], None) for m in page.get("messages", []))
                if not page.get("nextPageToken"):
                    return ids
                params["pageToken"] = page["nextPageToken"]

        mine = {"owner_session": session_id, "accountEmail": email}
        fields = {"_id": 0, "id": 1, "isUnread": 1, "content_hash": 1, "index_version": 1}
        stored = {d["id"]: d for d in await db["emails"].find(mine, fields).to_list(length=None)}
        listed = await list_ids()
        unread = await list_ids(labelIds=["UNREAD"])

        # Deleted, trashed, or marked as spam in Gmail, or no longer in the window.
        gone = [i for i in stored if i not in listed]
        await db["email_chunks"].delete_many({"ingest_key": session_id, "email_id": {"$in": gone}})
        await db["emails"].delete_many({**mine, "id": {"$in": gone}})
        for is_unread in (True, False):
            changed = [i for i, d in stored.items() if (i in unread) == is_unread and d.get("isUnread") != is_unread]
            await db["emails"].update_many({**mine, "id": {"$in": changed}}, {"$set": {"isUnread": is_unread}})
        # A task can outlive the 14 days its email is listed, so ask Gmail whether the email still exists.
        for email_id in await db["tasks"].distinct("email_id", {"owner_session": session_id}):
            if email_id not in listed and await loop.run_in_executor(pool, is_deleted, email_id):
                await db["tasks"].delete_many({"owner_session": session_id, "email_id": email_id})

        # Mail stored before bodies were kept has nothing to index, so it counts as new.
        has_body = {i: d for i, d in stored.items() if i in listed and d.get("content_hash")}
        new = [i for i in listed if i not in has_body]
        outdated = [i for i, d in has_body.items() if d.get("index_version") != INDEX_VERSION]
        saved = failed = 0
        for start in range(0, len(new), SYNC_BATCH):
            next_batch_at = loop.time() + BATCH_SECONDS
            batch = new[start : start + SYNC_BATCH]
            results = await asyncio.gather(
                *(loop.run_in_executor(pool, download, i) for i in batch), return_exceptions=True)
            emails, errors = [], []
            for email_id, result in zip(batch, results):
                if isinstance(result, RefreshError):
                    raise result
                if isinstance(result, GmailHttpError) and result.resp.status == 404:
                    continue  # deleted since it was listed
                if isinstance(result, Exception):
                    logger.warning("Sync: could not download %s of %s: %r", email_id, email, result)
                    errors.append(result)
                else:
                    emails.append(result)
            if len(errors) == SYNC_BATCH:
                raise errors[0]  # not a few bad messages: Gmail stopped answering
            await asyncio.to_thread(assign_labels_bulk, emails)
            await _store_emails(db, session_id, emails)
            saved += len(emails)
            failed += len(errors)
            if start + SYNC_BATCH < len(new):
                await asyncio.sleep(next_batch_at - loop.time())
                if not await db["gmail_accounts"].find_one({"_id": account["_id"]}, {"_id": 1}):
                    return failed  # the user deleted their data, so sync_account cleans up

    for start in range(0, len(outdated), SYNC_BATCH):
        ids = outdated[start : start + SYNC_BATCH]
        docs = await db["emails"].find({**mine, "id": {"$in": ids}}, {"_id": 0}).to_list(length=None)
        await _store_emails(db, session_id, docs)

    logger.info("Synced %s: %d new, %d failed, %d removed, %d indexed again",
                email, saved, failed, len(gone), len(outdated))
    return failed


async def sync_account(db, email: str, session_id: str) -> None:
    """Sync one account and save on it how that went, for /status. Call start_sync instead of this."""
    mine = {"email": email, "owner_session": session_id}
    account = await db["gmail_accounts"].find_one(mine)
    if not account:
        return
    try:
        failed = await _sync_window(db, account)
        result = {"last_sync_at": int(time.time()), "sync_failed": failed, "sync_problem": None}
        account = await db["gmail_accounts"].find_one(mine)  # the user can turn this on or off during the sync
        if account and account.get("tasks_on"):
            await check_new_mail(db, account)
    except Exception as exc:
        logger.warning("Sync failed for %s: %r", email, exc)
        result = {"sync_problem": _sync_problem(exc)}
    if not (await db["gmail_accounts"].update_one(mine, {"$set": result})).matched_count:
        await _delete_mail(db, session_id)  # the user deleted their data during this sync


# The running sync of each user, by owner ID. Two at once would download and index the same mail twice.
_syncs: dict[str, asyncio.Task] = {}


def start_sync(db, email: str, session_id: str) -> asyncio.Task:
    """Sync in the background, unless this user's sync is already running. A first sync can take minutes."""
    if session_id not in _syncs:
        _syncs[session_id] = asyncio.create_task(sync_account(db, email, session_id))
        _syncs[session_id].add_done_callback(lambda _: _syncs.pop(session_id))
    return _syncs[session_id]


async def _sync_signed_in_users(db) -> None:
    """One after the other. Users who signed out everywhere are skipped; signing in starts a sync."""
    signed_in = await db["sessions"].distinct("owner_session")
    accounts = await db["gmail_accounts"].find({"owner_session": {"$in": signed_in}}).to_list(length=None)
    for account in accounts:
        if account["owner_session"] not in _syncs:  # don't make the others wait for a long first sync
            await start_sync(db, account["email"], account["owner_session"])


async def _background_sync_loop():
    """Check for new emails every 10 minutes while the server is running."""
    await asyncio.sleep(60)  # wait 60 s after startup before first auto-sync
    while True:
        try:
            await _sync_signed_in_users(get_db())
        except Exception as exc:
            logger.warning("Background sync loop error: %s", exc)
        await asyncio.sleep(10 * 60)  # 10 minutes


async def _ensure_sign_in_indexes(db) -> None:
    try:
        # MongoDB deletes logins that were never finished, and sessions, once they expire
        await db["oauth_flows"].create_index("expires_at", expireAfterSeconds=0)
        await db["sessions"].create_index("expires_at", expireAfterSeconds=0)
        # One owner per Google address, even if its first two sign-ins happen at the same time
        await db["gmail_accounts"].create_index("email", unique=True)
        await db["gmail_accounts"].create_index("owner_session")
        if await db["settings"].find_one({"_id": "gmail_accounts"}):
            logger.warning("Accounts from before December 2026 found. Run once: python -m scripts.migrate_accounts")
    except PyMongoError as exc:
        logger.warning("sign-in index setup failed: %s", exc)


async def _start_mail_retention(db) -> None:
    """Have MongoDB delete stored mail and its chunks MAIL_TTL after the mail arrived.

    By then the app has already stopped reading it (see eligible_filter).
    """
    try:
        # After a sign-out, stored mail is all that links a session ID to a Gmail address. Save the
        # link before the mail goes, so the user's chats and events can still be matched to them.
        links = await db["emails"].aggregate([
            {"$match": {"owner_session": {"$ne": None}, "accountEmail": {"$ne": None}}},
            {"$group": {"_id": "$owner_session", "emails": {"$addToSet": "$accountEmail"}}},
        ]).to_list(length=None)
        for link in links:
            await db["session_accounts"].update_one(
                {"_id": link["_id"]}, {"$addToSet": {"emails": {"$each": link["emails"]}}}, upsert=True
            )
        for name in ("emails", "email_chunks"):
            # Records saved before this field existed never expire, so delete them here. The next
            # sync downloads the mail again and rebuilds the chunks.
            await db[name].delete_many({"message_timestamp": None})
            # MongoDB refuses to create an index that exists with another time limit, and keeps the old limit.
            seconds = int(MAIL_TTL.total_seconds())
            index = (await db[name].index_information()).get("message_timestamp_1")
            if index and index.get("expireAfterSeconds") != seconds:
                await db[name].drop_index("message_timestamp_1")
            await db[name].create_index("message_timestamp", expireAfterSeconds=seconds)
    except PyMongoError as exc:
        logger.warning("mail retention setup failed: %s", exc)


async def _ensure_email_index(db) -> None:
    """One copy of each email per owner, whatever happens."""
    keys = [("owner_session", 1), ("id", 1)]
    try:
        try:
            await db["emails"].create_index(keys, unique=True)
        except DuplicateKeyError:
            # Syncs that ran at the same time could store an email twice. Keep one copy of each.
            copies = await db["emails"].aggregate([
                {"$group": {"_id": {"owner_session": "$owner_session", "id": "$id"}, "copies": {"$push": "$_id"}}},
                {"$match": {"copies.1": {"$exists": True}}},
            ]).to_list(length=None)
            await db["emails"].delete_many({"_id": {"$in": [i for c in copies for i in c["copies"][1:]]}})
            await db["emails"].create_index(keys, unique=True)
    except PyMongoError as exc:
        logger.warning("emails index setup failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_db()
    db = get_db()
    await ensure_chunk_indexes(db)
    await _ensure_sign_in_indexes(db)
    await _start_mail_retention(db)
    await _ensure_email_index(db)
    await ensure_task_indexes(db)
    asyncio.get_event_loop().run_in_executor(None, warmup)  # warm up embedding model
    task = asyncio.create_task(_background_sync_loop())
    yield
    task.cancel()
    await close_db()


app = FastAPI(title="mail-sherlock", lifespan=lifespan)

_extra_origins = [
    x.strip()
    for x in os.getenv("CORS_ALLOW_ORIGINS", "").split(",")
    if x.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_STATIC_DIR = Path(__file__).parent / "static"
if (_STATIC_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(_STATIC_DIR / "assets")), name="assets")


@app.get("/ready")
def ready():
    return {"status": "ok"}


@app.get("/status")
async def app_status(request: Request, response: Response):
    """Returns auth state and email count so the frontend knows what setup step the user is on."""
    response.headers["Cache-Control"] = "no-store"
    session_id = await _resolve_session_optional(request)
    db = get_db()
    syncing = session_id in _syncs
    rows = await _get_gmail_account_rows(db, session_id=session_id)
    accounts = [r["email"] for r in rows]
    account = rows[0] if rows else {}
    try:
        query = {"owner_session": session_id} if session_id else {"owner_session": {"$exists": False}}
        email_count = await db["emails"].count_documents(query)
    except PyMongoError:
        email_count = 0
    return {
        "gmailAuthEmail": account.get("email"),
        "accounts": accounts,
        "emailCount": email_count,
        "syncing": syncing,
        "lastSyncedAt": account.get("last_sync_at"),
        "syncFailed": account.get("sync_failed", 0),
        "syncProblem": None if syncing else account.get("sync_problem"),
        "tasksOn": account.get("tasks_on", False),
    }


@app.get("/", response_class=HTMLResponse)
def landing_page():
    """Dark landing page: product intro + Gmail OAuth CTA."""
    if not LANDING_FILE.exists():
        return HTMLResponse(
            "<html><body>Landing page missing (backend/static/index.html).</body></html>",
            status_code=500,
        )
    return HTMLResponse(LANDING_FILE.read_text(encoding="utf-8"))


@app.post("/auth/logout")
async def auth_logout(request: Request, response: Response):
    """End this browser's session. Gmail stays connected and nothing is deleted (see delete_account)."""
    token = request.cookies.get(OWNER_SESSION_COOKIE)
    if not token:
        # Leave the cookie alone: a form on another site can post here without sending it, and
        # clearing it would sign the user out.
        return {"ok": True}
    await get_db()["sessions"].delete_one({"_id": token})
    response.delete_cookie(OWNER_SESSION_COOKIE)
    return {"ok": True}


@app.delete("/auth/account")
async def delete_account(request: Request, response: Response):
    """Disconnect Gmail, delete everything stored for this user, and sign them out in every browser."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await _get_gmail_account_rows(db, session_id=session_id)
    # The account goes first: a sync that is still running sees that and deletes what it stored.
    await db["gmail_accounts"].delete_many({"owner_session": session_id})
    for row in rows:
        await asyncio.get_running_loop().run_in_executor(None, _revoke_google_access, row)
    await _delete_mail(db, session_id)
    await db["events"].delete_many({"owner_session": session_id})
    await db["chat_history"].delete_one({"_id": session_id})
    await db["settings"].delete_one({"_id": f"active_account:{session_id}"})
    await db["session_accounts"].delete_one({"_id": session_id})
    # Sessions go last, so the user can try again if anything above fails.
    await db["sessions"].delete_many({"owner_session": session_id})
    response.delete_cookie(OWNER_SESSION_COOKIE)
    return {"ok": True}


@app.get("/auth/login")
async def auth_login():
    """Redirects the user to Google's OAuth consent screen."""
    try:
        config = _load_credentials_config()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    flow = Flow.from_client_config(
        config,
        scopes=SCOPES,
        redirect_uri=BACKEND_URL + "/auth/callback",
    )
    # select_account: the Google account picked here decides whose data opens, so always ask.
    auth_url, state = flow.authorization_url(
        prompt="select_account consent",
        access_type="offline",
    )
    # Persist code_verifier so PKCE token exchange works after flow reconstruction.
    code_verifier = getattr(flow, "code_verifier", None)
    expires_at = datetime.now(timezone.utc) + LOGIN_TIME_LIMIT
    await get_db()["oauth_flows"].insert_one({
        "_id": state,
        "client_config": config,
        "redirect_uri": flow.redirect_uri,
        "code_verifier": code_verifier,
        "expires_at": expires_at,
    })
    resp = RedirectResponse(auth_url)
    # /auth/callback accepts the login only from this browser. Otherwise someone could send a victim
    # their own callback link, and the victim would use the app inside the sender's account.
    _set_cookie(resp, LOGIN_STATE_COOKIE, state, int(LOGIN_TIME_LIMIT.total_seconds()))
    return resp


@app.get("/auth/callback")
async def auth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
):
    """Google redirects here with ?code=...&state=... after the user grants access."""
    if not code or not state:
        return _oauth_error_html(
            "This page only works when Google redirects here after you approve access. "
            'Open http://localhost:8000/ and click "Authorize Gmail", or go to /auth/login.',
        )
    saved = await get_db()["oauth_flows"].find_one_and_delete({"_id": state})
    if not saved:
        return _oauth_error_html(
            "The sign-in session expired or the server restarted mid-flow. "
            "Go to /auth/login and try again.",
        )
    flow = Flow.from_client_config(
        saved["client_config"],
        scopes=SCOPES,
        redirect_uri=saved["redirect_uri"],
    )
    if saved.get("code_verifier"):
        flow.code_verifier = saved["code_verifier"]
    if request.cookies.get(LOGIN_STATE_COOKIE) != state:
        return _oauth_error_html(
            "Session mismatch. This sign-in link belongs to a different browser session. "
            "Go to /auth/login and try again.",
            status_code=401,
        )
    try:
        flow.fetch_token(code=code)
    except Exception as e:
        return _oauth_error_html(f"Could not complete sign-in: {e}")
    try:
        creds = flow.credentials
        service = build("gmail", "v1", credentials=creds)
        profile = service.users().getProfile(userId="me").execute()
        addr = (profile.get("emailAddress") or "").strip()
        if not addr:
            return _oauth_error_html("Could not read your Gmail address from Google.", status_code=500)
        session_id = await _connect_gmail_account(get_db(), addr, creds)
    except Exception as e:
        logger.error("Failed to save OAuth token: %s", e)
        return _oauth_error_html(f"Authenticated but could not save credentials: {e}", status_code=500)
    try:
        body = OAUTH_SUCCESS_FILE.read_text(encoding="utf-8")
    except Exception:
        body = (
            "<!DOCTYPE html><html><head><meta charset='UTF-8'>"
            "<meta http-equiv='refresh' content='2;url=/#/dashboard'>"
            "<title>Connected</title></head>"
            "<body style='font-family:system-ui;background:#0f0f10;color:#e5e5e5;"
            "display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
            "<div style='text-align:center'><h1>Gmail connected!</h1>"
            "<p>Redirecting to dashboard…</p>"
            "<p><a href='/#/dashboard' style='color:#9b72cf'>Go to Dashboard →</a></p>"
            "</div></body></html>"
        )
    resp = HTMLResponse(content=body, status_code=200)
    # Always a new token, and the browser's previous session, maybe another user's, ends here.
    await get_db()["sessions"].delete_one({"_id": request.cookies.get(OWNER_SESSION_COOKIE)})
    await _start_session(get_db(), resp, session_id)
    start_sync(get_db(), addr, session_id)
    return resp


class QueryRequest(BaseModel):
    query: str
    top_k: int = 5


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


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


# Stored parsing output. Prompts read it from the database; result lists sent to the browser
# never carry it (the reader panel fetches its own copy).
_BODY_FIELDS = ("body", "body_sections", "content_hash", "attachment_names", "index_version", "passage")
_TASK_FIELDS = ("to", "cc", "isPromo", "tasks_checked", "task_failures")  # only tasks.py reads these


def _strip_email_for_api(doc: dict, score: float = 0.0) -> dict:
    row = {
        k: v
        for k, v in doc.items()
        if k not in ("embedding", "emb_subject", "emb_body", "owner_session", "_id", "message_timestamp", *_BODY_FIELDS, *_TASK_FIELDS)
    }
    row["score"] = score
    return row


async def _fetch_email_doc(db, session_id: str, email_id: str, accounts: list[str]) -> Optional[dict]:
    """One email this session may read now (see eligible_filter), or None.

    Every lookup by ID goes through here: IDs the browser sends back, the open email, and the
    reader. `owner_session` stays on the document for internal use; API output strips it.
    """
    doc = await db["emails"].find_one(
        {"id": email_id, **eligible_filter(session_id, accounts)},
        {"_id": 0, "embedding": 0, "emb_subject": 0, "emb_body": 0},
    )
    return doc


async def _fetch_emails_by_ids_ordered(
    db, session_id: str, ids: list[str], accounts: list[str], *, score: float = 0.0
) -> list[dict]:
    out: list[dict] = []
    for eid in ids:
        if not eid:
            continue
        doc = await _fetch_email_doc(db, session_id, str(eid), accounts)
        if doc:
            out.append(_strip_email_for_api(doc, score=score))
    return out


class EventCreate(BaseModel):
    title: str
    date: str
    time: Optional[str] = None
    description: Optional[str] = None
    source_email_id: Optional[str] = None


@app.post("/events")
async def create_event(event: EventCreate, request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    doc = {
        "_id": str(uuid.uuid4()),
        "owner_session": session_id,
        "title": event.title.strip(),
        "date": event.date,
        "time": event.time,
        "description": event.description,
        "source": "manual" if not event.source_email_id else "from_email",
        "source_email_id": event.source_email_id,
        "created_at": datetime.utcnow().isoformat(),
    }
    await db["events"].insert_one(doc)
    out = dict(doc)
    out["id"] = out.pop("_id")
    out.pop("owner_session", None)
    return {"ok": True, "event": out}


@app.get("/events")
async def get_events(request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await db["events"].find(
        {"owner_session": session_id},
        {
            "_id": 1,
            "title": 1,
            "date": 1,
            "time": 1,
            "description": 1,
            "source": 1,
            "source_email_id": 1,
            "created_at": 1,
        },
    ).to_list(length=1000)
    events = []
    for e in rows:
        e["id"] = e.pop("_id")
        events.append(e)
    events.sort(key=lambda e: ((e.get("date") or ""), (e.get("time") or ""), (e.get("title") or "")))
    return {"events": events}


@app.delete("/events/{event_id}")
async def delete_event(event_id: str, request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    await db["events"].delete_one({"_id": event_id, "owner_session": session_id})
    return {"ok": True}


class TaskSetting(BaseModel):
    on: bool


class TaskChange(BaseModel):
    status: Literal["open", "done", "removed"]


@app.get("/tasks")
async def get_tasks(request: Request):
    """What the Today tab shows. It only reads what tasks.py saved."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await _get_gmail_account_rows(db, session_id=session_id)
    account = rows[0] if rows else {}
    return {
        "on": account.get("tasks_on", False),
        "unchecked": await count_unchecked(db, account) if account else 0,
        "tasks": await list_open(db, account) if account else [],
    }


@app.put("/tasks/setting")
async def set_task_finding(setting: TaskSetting, request: Request):
    """Turn task finding on or off. The next sync checks the mail; tasks that were found stay when it's off."""
    session_id = await _resolve_session(request)
    await get_db()["gmail_accounts"].update_one({"owner_session": session_id}, {"$set": {"tasks_on": setting.on}})
    return {"ok": True}


@app.patch("/tasks/{task_id}")
async def change_task(task_id: str, change: TaskChange, request: Request):
    """Tick a task, remove it, or undo that. It isn't deleted, so tasks.py knows not to add it again."""
    session_id = await _resolve_session(request)
    result = await get_db()["tasks"].update_one(
        {"_id": task_id, "owner_session": session_id}, {"$set": {"status": change.status}})
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="This task no longer exists.")
    return {"ok": True}


def _latest_user_message(messages: list[ChatMessage]) -> str:
    """Return the most recent user message — this is the active search intent."""
    for m in reversed(messages):
        if m.role == "user" and m.content.strip():
            return m.content.strip()
    return ""


# Claude date hints narrow the 14-day window; eligible_filter clamps longer ranges to it.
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


async def _semantic_search(
    query_text: str,
    session_id: str,
    top_k: int = 5,
    history: list[dict] | None = None,
    filters: dict | None = None,
    intent: dict | None = None,
    within: list[str] | None = None,
    discussed: str | None = None,
) -> dict:
    """`within` limits the search to these email IDs. `discussed` is the email a follow-up is about:
    it comes first unless another one is clearly a better match."""
    db = get_db()
    connected_accounts = await _list_connected_emails(db, session_id=session_id)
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
        # The reranker orders the best 30 by reading each one's best chunk. Among 461 test emails, the
        # best 15 missed the right one for 4 of 122 questions, and the best 30 never did.
        pre_results = sorted(candidates, key=lambda e: e["score"], reverse=True)[:30]

        same = next((e for e in pre_results if e["id"] == discussed), None)
        if same and same["score"] >= _STAY_SHARE * pre_results[0]["score"]:
            results = [same, *(e for e in pre_results if e is not same)][:top_k]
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


@app.post("/ask")
async def ask(req: QueryRequest, request: Request):
    session_id = await _resolve_session(request)
    return await _semantic_search(req.query, session_id, top_k=req.top_k)


# message_timestamp is internal; chat SSE uses plain json.dumps, which cannot encode datetimes.
_STRIP_FIELDS = {"embedding", "emb_subject", "emb_body", "owner_session", "_id", "message_timestamp", *_BODY_FIELDS}


def _results_for_client(docs: list[dict]) -> list[dict]:
    return [{k: v for k, v in d.items() if k not in _STRIP_FIELDS} for d in docs[:5]]


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


async def _chat_stream(req: ChatRequest, session_id: str):
    """SSE generator: meta event → token events → done event, or an error event at any point."""
    try:
        async for event in _chat_events(req, session_id):
            yield event
    except Exception:
        # The response has already started, so this can't become an HTTP error.
        logger.exception("chat reply failed")
        yield _sse({"type": "error",
                    "detail": "Sorry, something went wrong and I couldn't finish this reply. Please try again."})


async def _chat_events(req: ChatRequest, session_id: str):
    query_text = _latest_user_message(req.messages)
    if not query_text:
        yield _sse({"type": "error", "detail": "Add at least one user message with text."})
        return

    # Acknowledge immediately — keeps nginx alive and gives the browser instant feedback
    # while understand_query + semantic_search run (can take a few seconds).
    yield _sse({"type": "thinking"})

    history = [{"role": m.role, "content": m.content} for m in req.messages[:-1]]
    filters = req.filters.model_dump() if req.filters else None
    prior_ok = req.context is not None and _context_matches_request(req.context, req.top_k, filters)

    db = get_db()
    connected_accounts = await _list_connected_emails(db, session_id=session_id)
    gmail_auth_email = connected_accounts[0] if connected_accounts else None
    if not connected_accounts and not ALLOW_SEED:
        # Checked before any Claude call, so visitors without Gmail can't use up the quota.
        yield _sse({"type": "meta", "mode": "clarify", "results": [], "intent": None,
                    "clarification": None, "gmailAuthEmail": None,
                    "accounts": [], "context": None})
        yield _sse({"type": "token", "text": "Connect your Gmail account first, then I can search your emails."})
        yield _sse({"type": "done"})
        return
    intent = await understand_query_async(query_text, history=history, today=req.today)
    question = intent.get("question") or query_text  # makes sense without the conversation

    if intent.get("needs_clarification"):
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

    if mode == "chitchat":
        ctx_out = req.context.model_dump() if prior_ok else None
        yield _sse({"type": "meta", "mode": "chitchat", "results": [], "intent": intent,
                    "clarification": None, "gmailAuthEmail": gmail_auth_email,
                    "accounts": connected_accounts, "context": ctx_out})
        system, user_p, max_tok = chitchat_prompt(query_text)
        async for chunk in agent_stream_call(f"{system}\n{today_line(req.today)}", user_p, max_tok):
            yield _sse({"type": "token", "text": chunk})
        yield _sse({"type": "done"})
        return

    # Only find shows a list, so other replies keep the one ordinals already count in.
    shown_ids = list(req.context.result_ids)[: req.top_k] if prior_ok else []
    summarize_shown = False

    # Follow-up: which of the emails already discussed does the user mean?
    if uses_prior and prior_ok and mode in ("answer", "extract", "summarize"):
        tid: Optional[str] = None
        if context_ref in _ORDINAL_REFS:
            # "The second one" names a result explicitly, so it beats the email open in the reader.
            tid = _resolve_ordinal(shown_ids, context_ref)
        elif mode == "summarize" and context_ref == "all":
            candidates = await _fetch_emails_by_ids_ordered(db, session_id, shown_ids, connected_accounts)
            summarize_shown = bool(candidates)
        else:
            discussed = req.context.active_email_id
            tid = (req.active_email_id or "").strip() or (discussed if mode == "summarize" else None)
            if not tid:
                # After an answer, "is it coming today?" can need another email about the same order.
                # After a list, "the onsite one" describes one of the emails in it.
                sr = await _semantic_search(query_text, session_id, req.top_k, filters=filters, intent=intent,
                                            within=None if discussed else shown_ids, discussed=discussed)
                candidates = list(sr.get("results") or [])
                tid = candidates[0]["id"] if candidates else None
        if tid:
            preloaded_email = await _fetch_email_doc(db, session_id, tid, connected_accounts)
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
        sr = await _semantic_search(query_text, session_id, req.top_k,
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

    if mode in ("answer", "extract"):
        # The email pointed at or open goes first, then the search results, best first.
        open_id = (req.active_email_id or "").strip()
        first = preloaded_email["id"] if preloaded_email else open_id
        ids = [i for i in dict.fromkeys([first, *(c["id"] for c in candidates)]) if i]
        evidence = []
        for email_id in ids[:EVIDENCE_EMAILS]:
            doc = await _fetch_email_doc(db, session_id, email_id, connected_accounts)
            if not doc:
                continue  # it left the 14 days, or its account was disconnected, since the search
            if doc.get("body") is None:  # synced before bodies were stored
                doc["body"] = await _fetch_body_from_gmail(db, session_id, email_id, doc.get("accountEmail", ""))
            evidence.append(doc)
        if not evidence:
            ctx_dict = _build_chat_context_dict(mode, shown_ids, None, req.top_k, filters)
            yield _sse({"type": "meta", "mode": mode, "results": [], "intent": intent,
                        "clarification": None, "gmailAuthEmail": gmail_auth_email,
                        "accounts": connected_accounts, "context": ctx_dict})
            yield _sse({"type": "token", "text": "I couldn't find a relevant email to answer that question from."})
            yield _sse({"type": "done"})
            return
        fitted = await fit_evidence(db, question, evidence)
        logger.info("rag_context mode=%s emails=%s stored_chars=%s sent_chars=%s", mode, len(fitted),
                    sum(len(e.get("body") or "") for e in evidence), sum(len(e["body"]) for e in fitted))
        write_prompt = answer_prompt if mode == "answer" else extract_prompt
        system, user_p, max_tok = write_prompt(question, fitted, open_id)
        # The best email goes first: the page builds its suggestions from it.
        results_for_meta = evidence
        best_id = evidence[0]["id"]
        ctx_dict = _build_chat_context_dict(mode, shown_ids or [best_id], best_id, req.top_k, filters)

    elif mode == "summarize":
        one = preloaded_email
        if not one and not summarize_shown and (req.active_email_id or "").strip():
            one = await _fetch_email_doc(db, session_id, req.active_email_id.strip(), connected_accounts)
        emails_to_summarize = [one] if one else candidates[:5]
        enriched = []
        for e in emails_to_summarize:
            if not e.get("body"):
                stored = await _fetch_email_doc(db, session_id, e["id"], connected_accounts)
                # Mail synced before bodies were stored still needs Gmail until the next sync.
                fetched = (stored or {}).get("body") or await _fetch_body_from_gmail(
                    db, session_id, e["id"], e.get("accountEmail", ""))
                enriched.append({**e, "body": fetched} if fetched else e)
            else:
                enriched.append(e)
        emails_to_summarize = enriched
        max_raw = max((len(e.get("body") or "") for e in emails_to_summarize), default=0)
        logger.info("rag_context mode=summarize email_count=%s max_raw_body_len=%s",
                    len(emails_to_summarize), max_raw)
        system, user_p, max_tok = summarize_prompt(emails_to_summarize, question)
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
            yield _sse({"type": "token", "text": "I couldn't find any emails matching that description. Try rephrasing or adding more details."})
            yield _sse({"type": "done"})
            return
        ctx_dict = _build_chat_context_dict("find", [c["id"] for c in candidates], None, req.top_k, filters)
        system, user_p, max_tok = find_prompt(question, candidates)

    # Send meta (results + context) before text starts streaming
    yield _sse({"type": "meta", "mode": mode, "results": _results_for_client(results_for_meta),
                "intent": intent, "clarification": None, "gmailAuthEmail": gmail_auth_email,
                "accounts": connected_accounts, "context": ctx_dict})

    said = ""
    cited: list[str] = []  # the emails cited, in the order the reply first uses them
    reply = agent_stream_call(f"{system}\n{today_line(req.today)}", user_p, max_tok)
    async for piece in read_marks(reply) if fitted else reply:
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
    yield _sse({"type": "done", "context": ctx_dict})


@app.post("/chat")
async def chat(req: ChatRequest, request: Request):
    session_id = await _resolve_session(request)
    return StreamingResponse(
        _chat_stream(req, session_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/email/{email_id}")
async def get_email(email_id: str, request: Request):
    """Fetch full email content for the in-app reading panel."""
    session_id = await _resolve_session(request)
    db = get_db()
    accounts = await _list_connected_emails(db, session_id=session_id)
    # The only caller of get_email_for_reader, so this check scopes the reader too. An expired
    # email gets the same 404 as a missing one and is never fetched from Gmail.
    meta = await _fetch_email_doc(db, session_id, email_id, accounts)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Email {email_id} not found.")
    body = await _fetch_body_from_gmail(db, session_id, email_id, meta.get("accountEmail", ""))
    doc = await get_email_for_reader(email_id, db, session_id=session_id, body_override=body)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Email {email_id} not found.")
    return doc


@app.get("/accounts")
async def get_accounts(request: Request, response: Response):
    """Return all connected accounts with status, email count, and last-synced time."""
    session_id = await _resolve_session_optional(request)
    db = get_db()
    rows = await _get_gmail_account_rows(db, session_id=session_id)

    # Determine the active account (explicitly set or first in list), scoped per session
    active_doc_id = f"active_account:{session_id}" if session_id else "active_account"
    active_doc = await db["settings"].find_one({"_id": active_doc_id})
    active_email = (active_doc.get("active") or "").strip() if active_doc else ""
    if not active_email and rows:
        active_email = (rows[0].get("email") or "").strip()

    accounts_out = []
    for row in rows:
        email = (row.get("email") or "").strip()
        if not email:
            continue
        try:
            email_count = await db["emails"].count_documents({"accountEmail": email, "owner_session": session_id})
        except PyMongoError:
            email_count = 0
        last_synced = row.get("last_sync_at")  # Unix timestamp or None
        status = "active" if email == active_email else "cached"
        accounts_out.append({
            "email": email,
            "status": status,
            "emailCount": email_count,
            "lastSynced": last_synced,
        })

    return {"active": active_email or None, "accounts": accounts_out}


@app.post("/accounts/switch")
async def switch_account(request: Request, response: Response, body: dict):
    """Switch the active account to a connected one."""
    email = (body.get("email") or "").strip()
    if not email:
        raise HTTPException(status_code=400, detail="email required")

    session_id = await _resolve_session_optional(request)
    db = get_db()
    rows = await _get_gmail_account_rows(db, session_id=session_id)
    connected = [(r.get("email") or "").strip() for r in rows]
    if email not in connected:
        raise HTTPException(status_code=404, detail=f"Account {email} not connected")

    active_doc_id = f"active_account:{session_id}" if session_id else "active_account"
    await db["settings"].update_one(
        {"_id": active_doc_id},
        {"$set": {"active": email}},
        upsert=True,
    )

    try:
        email_count = await db["emails"].count_documents({"accountEmail": email, "owner_session": session_id})
    except PyMongoError:
        email_count = 0

    return {"active": email, "emailCount": email_count, "status": "active"}


@app.get("/chat/history")
async def get_chat_history(request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    doc = await db["chat_history"].find_one({"_id": session_id})
    if not doc:
        return {"conv_id": None, "messages": [], "conversations": []}
    convs = doc.get("conversations") or []
    active_id = doc.get("active_conv_id")
    active_conv = next((c for c in convs if c["id"] == active_id), convs[-1] if convs else None)
    conv_list = [{"id": c["id"], "title": c.get("title", ""), "updated_at": c.get("updated_at", "")} for c in reversed(convs)]
    return {
        "conv_id": active_conv["id"] if active_conv else None,
        "messages": active_conv["messages"] if active_conv else [],
        "conversations": conv_list,
    }


@app.get("/chat/history/{conv_id}")
async def get_chat_history_by_id(conv_id: str, request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    doc = await db["chat_history"].find_one({"_id": session_id})
    convs = (doc or {}).get("conversations") or []
    conv = next((c for c in convs if c["id"] == conv_id), None)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"messages": conv["messages"]}


@app.post("/chat/history")
async def save_chat_history(request: Request, body: dict):
    session_id = await _resolve_session(request)
    conv_id = body.get("conv_id")
    messages = body.get("messages") or []
    db = get_db()
    now = datetime.utcnow().isoformat()
    first_user = next((m["content"] for m in messages if m.get("role") == "user"), "")
    title = first_user[:60] if first_user else ""
    if not conv_id:
        conv_id = str(uuid.uuid4())
        new_conv = {"id": conv_id, "title": title, "messages": messages, "updated_at": now}
        await db["chat_history"].update_one(
            {"_id": session_id},
            {
                "$push": {"conversations": {"$each": [new_conv], "$slice": -20}},
                "$set": {"active_conv_id": conv_id},
            },
            upsert=True,
        )
    else:
        doc = await db["chat_history"].find_one({"_id": session_id})
        convs = (doc or {}).get("conversations") or []
        existing = next((i for i, c in enumerate(convs) if c["id"] == conv_id), None)
        if existing is not None:
            kept_title = title or convs[existing].get("title", "")
            await db["chat_history"].update_one(
                {"_id": session_id, "conversations.id": conv_id},
                {"$set": {
                    "conversations.$.messages": messages,
                    "conversations.$.updated_at": now,
                    "conversations.$.title": kept_title,
                    "active_conv_id": conv_id,
                }},
            )
        else:
            new_conv = {"id": conv_id, "title": title, "messages": messages, "updated_at": now}
            await db["chat_history"].update_one(
                {"_id": session_id},
                {
                    "$push": {"conversations": {"$each": [new_conv], "$slice": -20}},
                    "$set": {"active_conv_id": conv_id},
                },
                upsert=True,
            )
    return {"ok": True, "conv_id": conv_id}


@app.delete("/chat/history/{conv_id}")
async def delete_conversation(conv_id: str, request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    await db["chat_history"].update_one(
        {"_id": session_id},
        {"$pull": {"conversations": {"id": conv_id}}},
    )
    return {"ok": True}


@app.delete("/chat/history")
async def clear_chat_history(request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    await db["chat_history"].delete_one({"_id": session_id})
    return {"ok": True}


@app.get("/health")
async def health():
    """Quick check that the API and MongoDB are usable."""
    db = get_db()
    try:
        await db.command("ping")
        return {"ok": True, "database": "up"}
    except PyMongoError as e:
        raise HTTPException(
            status_code=503,
            detail=f"Database down: {e}",
        ) from e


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


@app.post("/emails/sync")
async def sync_emails(request: Request):
    """Start syncing this user's Gmail. /status says when it is done and how it went."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await _get_gmail_account_rows(db, session_id=session_id)
    if not rows:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated. Visit /auth/login to connect your Gmail account.",
        )
    start_sync(db, rows[0]["email"], session_id)
    return {"ok": True}


@app.post("/emails/seed")
async def seed_emails(request: Request, response: Response):
    """Replace the caller's emails with mock ones. Local development only."""
    if not ALLOW_SEED:
        raise HTTPException(status_code=403, detail="Seeding is off. Set ALLOW_SEED=1 to allow it.")
    db = get_db()
    session_id = await _resolve_session_optional(request)
    if not session_id:
        session_id = _random_id()
        await _start_session(db, response, session_id)
    path = Path(__file__).parent / "emails.json"
    emails = json.loads(path.read_text())
    # The mock dates are from 2024. Move them so the newest is today, keeping their spacing,
    # so they stay inside the 14-day window.
    newest = max(datetime.fromisoformat(e["date"]) for e in emails)
    now = datetime.now(timezone.utc)
    for e in emails:
        e["owner_session"] = session_id
        sent = now - (newest - datetime.fromisoformat(e["date"]))
        e["message_timestamp"] = sent
        e["date"] = sent.strftime("%Y-%m-%d")
    await asyncio.to_thread(assign_labels_bulk, emails)
    try:
        await db["email_chunks"].delete_many({"ingest_key": session_id})
        await db["emails"].delete_many({"owner_session": session_id})
        await _store_emails(db, session_id, emails)
    except PyMongoError as e:
        raise HTTPException(
            status_code=503,
            detail=f"MongoDB unavailable (check MONGODB_URI, network, TLS): {e}",
        ) from e
    return {"inserted": len(emails)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True, proxy_headers=True, forwarded_allow_ips="*")
