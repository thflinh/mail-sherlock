from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal, Optional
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
import concurrent.futures
import functools
import logging
import time
from datetime import date as datetime_date
from datetime import datetime, timedelta, timezone
from pymongo import ReturnDocument, UpdateOne
from pymongo.errors import DuplicateKeyError, PyMongoError

from db import connect_db, close_db, get_db
from email_parser import parse_message
from email_scope import CHAT_KEPT, MAIL_TTL, WINDOW
from embeddings import warmup
import gmail
import gmail_draft
import google_calendar
import search
import style
import watches
import case_draft
import case_mail
import cases
from chat import ChatRequest, chat_stream
from daily import write_message
from mail_agent import count_question
from reader import read_email
from labels import assign_labels_bulk
from chunk_index import INDEX_VERSION, ensure_chunk_indexes, rebuild_chunks_for_emails
from tasks import (
    LOOK_BACK, answer_no, check_new_mail, count_unchecked, emails_with_tasks, ensure_task_indexes, forget_email, list_closed, list_done, list_open,
    mark_stored, move_back, set_status,
)
from watch_mail import compare_new_mail

logger = logging.getLogger(__name__)

CREDENTIALS_FILE = Path(__file__).parent / "credentials.json"  # local dev fallback

LANDING_FILE = Path(__file__).parent / "static" / "index.html"
OAUTH_SUCCESS_FILE = Path(__file__).parent / "static" / "oauth_success.html"
OAUTH_ERROR_FILE = Path(__file__).parent / "static" / "oauth_error.html"

# A user is a Google account: its document in `gmail_accounts` holds the owner ID that all their data
# is stored under (`owner_session`, `ingest_key`, and the _id in `chat_history`). The cookie holds a
# random token, and `sessions` says which owner it belongs to and until when. In the backend,
# `session_id` always means the owner ID, never the token.
OWNER_SESSION_COOKIE = os.getenv("OWNER_SESSION_COOKIE", "ms_owner_session")
SESSION_COOKIE_MAX_AGE = int(os.getenv("SESSION_COOKIE_MAX_AGE", str(60 * 60 * 24 * 30)))
LOGIN_STATE_COOKIE = "ms_login_state"
LOGIN_TIME_LIMIT = timedelta(minutes=10)
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
# Sync lists only mail the app can read. Anything older would be deleted soon after it was stored
# (MAIL_TTL), and every sync would download, embed, and label it again.
SYNC_QUERY = f"newer_than:{WINDOW.days}d"
# Gmail allows each user 6,000 quota units a minute, and a full message costs 60: 100 a minute. Download
# 80 a minute, because opening an email in the app also downloads it. Each batch is saved before the
# next one starts, so the newest mail is searchable within seconds.
SYNC_BATCH = 40
BATCH_SECONDS = 30
CHAT_SHOWN = 200  # messages. Older ones stay stored until they are 14 days old
SYNC_MAX_AGE = 20 * 60  # seconds. The daily message waits for a new sync if the last one is older


Clock = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
TimeZone = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_+/-]{1,64}$")]  # like America/New_York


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


async def _connect_gmail_account(db, email: str, creds: Credentials) -> str:
    """Save the connection and return its owner ID, which is new the first time this address signs in."""
    token = json.dumps({**json.loads(creds.to_json()), "scopes": creds.granted_scopes})

    async def save() -> dict:
        return await db["gmail_accounts"].find_one_and_update(
            {"email": email},
            {"$set": {"token_json": token}, "$setOnInsert": {"owner_session": _random_id()}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

    try:
        account = await save()
    except DuplicateKeyError:
        # The first sign-in in another browser created the account at the same moment. Now it exists.
        account = await save()
    return account["owner_session"]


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
    await cases.delete_all(db, session_id)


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
    # Watches look only at mail that came after them, so each email keeps the time when the app first had it.
    first = {"$setOnInsert": {"stored_at": datetime.now(timezone.utc)}}
    ops = [UpdateOne({"id": e["id"], "owner_session": session_id}, {"$set": e, **first}, upsert=True) for e in emails]
    await db["emails"].bulk_write(ops, ordered=False)
    await rebuild_chunks_for_emails(db, emails)
    # Last, so the next sync indexes these again if anything above fails or the server stops.
    await db["emails"].update_many(
        {"owner_session": session_id, "id": {"$in": [e["id"] for e in emails]}},
        {"$set": {"index_version": INDEX_VERSION}},
    )


@dataclass
class _Arriving:
    """How far a sync of more than one batch has come. The newest mail comes first."""

    since: datetime  # all mail from then on is stored, and older mail is still on its way
    early_check: asyncio.Task | None = None  # finds what the last 3 days ask of the user, before the rest is stored

    def is_checked(self) -> bool:
        return self.early_check is not None and self.early_check.done()


_arriving: dict[str, _Arriving] = {}  # by owner ID, until all mail is stored


async def _check_early(db, account: dict, not_yet: set[str]) -> None:
    try:
        await check_new_mail(db, account, not_yet=not_yet)
    except Exception as exc:  # the check after the sync reads the same mail again
        logger.warning("Early task finding failed for %s: %r", account["email"], exc)


async def _sync_window(db, account: dict) -> int:
    """Make the stored mail of one account match the last 7 days of Gmail.

    Returns how many new emails could not be downloaded. The next sync tries them again.
    """
    email, session_id = account["email"], account["owner_session"]
    messages = await gmail.open_mailbox(db, account)

    def list_page(params: dict) -> dict:
        return messages().list(userId="me", q=SYNC_QUERY, maxResults=500, **params).execute(num_retries=gmail.RETRIES)

    def download(email_id: str) -> dict:
        raw = messages().get(userId="me", id=email_id, format="full").execute(num_retries=gmail.RETRIES)
        return {**_raw_message_to_doc(raw, email), "owner_session": session_id}

    def is_deleted(email_id: str) -> bool:
        try:
            raw = messages().get(userId="me", id=email_id, format="minimal").execute(num_retries=gmail.RETRIES)
        except GmailHttpError as exc:
            return exc.resp.status == 404
        return bool({"TRASH", "SPAM"} & set(raw.get("labelIds", [])))

    loop = asyncio.get_running_loop()
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:

        async def list_ids(**params) -> dict[str, str]:
            """Every matching ID, newest first, with its conversation. A failure on any page raises: nothing may be deleted then."""
            ids: dict[str, str] = {}
            while True:
                page = await loop.run_in_executor(pool, list_page, params)
                ids.update((m["id"], m["threadId"]) for m in page.get("messages", []))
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
        # A task can outlive the 7 days its email is listed, so ask Gmail whether the email still exists.
        for email_id in await emails_with_tasks(db, session_id):
            if email_id not in listed and await loop.run_in_executor(pool, is_deleted, email_id):
                await forget_email(db, session_id, email_id)
        # A case can outlive it by months, so older emails are looked up only once a day.
        if in_cases := await cases.emails_in_cases(db, session_id):
            today = datetime.now(timezone.utc).date().isoformat()
            for email_id in in_cases:
                is_due = email_id in stored or account.get("case_emails_checked") != today
                if email_id not in listed and is_due and await loop.run_in_executor(pool, is_deleted, email_id):
                    await cases.forget_email(db, session_id, email_id)
            await db["gmail_accounts"].update_one({"_id": account["_id"]}, {"$set": {"case_emails_checked": today}})

        # Mail stored before bodies were kept has nothing to index, so it counts as new.
        has_body = {i: d for i, d in stored.items() if i in listed and d.get("content_hash")}
        new = [i for i in listed if i not in has_body]
        outdated = [i for i, d in has_body.items() if d.get("index_version") != INDEX_VERSION]
        saved = failed = 0
        if len(new) > SYNC_BATCH:
            _arriving[session_id] = _Arriving(since=datetime.now(timezone.utc))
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
            if rest := new[start + SYNC_BATCH :]:
                arriving = _arriving[session_id]
                arriving.since = min([arriving.since, *(e["message_timestamp"] for e in emails if e["message_timestamp"])])
                await asyncio.sleep(next_batch_at - loop.time())
                account = await db["gmail_accounts"].find_one({"_id": account["_id"]})
                if not account:
                    return failed  # the user deleted their data, so sync_account cleans up
                recent_is_in = arriving.since < datetime.now(timezone.utc) - LOOK_BACK
                if recent_is_in and account.get("tasks_on") and not arriving.early_check:
                    arriving.early_check = asyncio.create_task(_check_early(db, account, {listed[i] for i in rest}))

    for start in range(0, len(outdated), SYNC_BATCH):
        ids = outdated[start : start + SYNC_BATCH]
        docs = await db["emails"].find({**mine, "id": {"$in": ids}}, {"_id": 0, "stored_at": 0}).to_list(length=None)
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
        try:
            failed = await _sync_window(db, account)
        finally:
            arriving = _arriving.pop(session_id, None)
            if arriving and arriving.early_check:
                await arriving.early_check  # the check below would ask Claude about the same mail
        result = {"last_sync_at": int(time.time()), "sync_failed": failed, "sync_problem": None}
        account = await db["gmail_accounts"].find_one(mine)  # the user can turn this on or off during the sync
        if account:
            try:
                await compare_new_mail(db, account, functools.partial(_add_to_chat, db, session_id))
            except Exception as exc:  # the next sync compares the same mail again
                logger.warning("Watches failed for %s: %r", email, exc)
        try:
            if account and account.get("tasks_on"):
                await check_new_mail(db, account)
        finally:  # a problem in task finding doesn't stop cases, which come last because they change what it found
            if account:
                try:
                    await case_mail.follow_new_mail(db, account, functools.partial(_add_to_chat, db, session_id))
                except Exception as exc:  # the next sync reads the same mail again
                    logger.warning("Cases failed for %s: %r", email, exc)
    except Exception as exc:
        logger.warning("Sync failed for %s: %r", email, exc)
        result = {"sync_problem": _sync_problem(exc)}
    if not (await db["gmail_accounts"].update_one(mine, {"$set": result})).matched_count:
        await _delete_mail(db, session_id)  # the user deleted their data during this sync
        await db["chat_messages"].delete_many({"owner_session": session_id})  # a message about a watch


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


async def _ensure_chat_indexes(db) -> None:
    try:
        await db["chat_messages"].create_index("expires_at", expireAfterSeconds=0)
        await db["chat_messages"].create_index([("owner_session", 1), ("saved_at", -1)])
    except PyMongoError as exc:
        logger.warning("chat index setup failed: %s", exc)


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
    await _ensure_chat_indexes(db)
    await _start_mail_retention(db)
    await _ensure_email_index(db)
    await ensure_task_indexes(db)
    await watches.ensure_watch_indexes(db)
    await cases.ensure_case_indexes(db)
    await case_mail.ensure_case_run_indexes(db)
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
    arriving = _arriving.get(session_id)
    rows = await gmail.get_account_rows(db, session_id=session_id)
    accounts = [r["email"] for r in rows]
    account = rows[0] if rows else {}
    try:
        query = {"owner_session": session_id} if session_id else {"owner_session": {"$exists": False}}
        email_count = await db["emails"].count_documents(query)
        name = await gmail.user_name(db, session_id, accounts) if accounts else ""
    except PyMongoError:
        email_count, name = 0, ""
    return {
        "gmailAuthEmail": account.get("email"),
        "name": name,
        "accounts": accounts,
        "emailCount": email_count,
        "syncing": syncing,
        "mailSince": arriving and arriving.since.isoformat(),
        "tasksReady": bool(arriving and arriving.is_checked()),
        "lastSyncedAt": account.get("last_sync_at"),
        "syncFailed": account.get("sync_failed", 0),
        "syncProblem": None if syncing else account.get("sync_problem"),
        "tasksOn": account.get("tasks_on", False),
        "dailyMessage": account.get("daily_message", DAILY_SETTING),
        "styleNote": account.get("style_note", ""),
        "watching": bool(await watches.running(db, session_id)) if account else False,
        "watchNews": account.get("watch_news"),
        "casesOn": account.get("cases_on", False),
        "googleCalendar": google_calendar.state(account),
        "caseQuestions": await case_mail.count_questions(db, session_id) if account.get("cases_on") else 0,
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
    rows = await gmail.get_account_rows(db, session_id=session_id)
    # The account goes first: a sync that is still running sees that and deletes what it stored.
    await db["gmail_accounts"].delete_many({"owner_session": session_id})
    for row in rows:
        await asyncio.get_running_loop().run_in_executor(None, _revoke_google_access, row)
    await _delete_mail(db, session_id)
    await db["events"].delete_many({"owner_session": session_id})
    await db["watches"].delete_many({"owner_session": session_id})
    await db["chat_messages"].delete_many({"owner_session": session_id})
    await db["chat_history"].delete_one({"_id": session_id})  # chats from before there was only one
    await db["settings"].delete_one({"_id": f"active_account:{session_id}"})
    await db["session_accounts"].delete_one({"_id": session_id})
    # Sessions go last, so the user can try again if anything above fails.
    await db["sessions"].delete_many({"owner_session": session_id})
    response.delete_cookie(OWNER_SESSION_COOKIE)
    return {"ok": True}


@app.get("/auth/login")
async def auth_login(request: Request, drafts: bool = False, calendar: bool = False):
    """Redirects the user to Google's OAuth consent screen. With `drafts` it also asks to save drafts in Gmail, and with `calendar`
    to use their Google Calendar."""
    try:
        config = _load_credentials_config()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    rows = await gmail.get_account_rows(get_db(), session_id=await _resolve_session_optional(request))
    more_access = drafts or calendar
    # Someone who turned the calendar on, and has to sign in again because the access ended, doesn't have to turn it on again.
    calendar = calendar or google_calendar.state(rows[0] if rows else {}) != "off"
    flow = Flow.from_client_config(
        config,
        scopes=[*gmail.SCOPES, *([gmail.DRAFTS_SCOPE] if drafts else []), *([gmail.CALENDAR_SCOPE] if calendar else [])],
        redirect_uri=BACKEND_URL + "/auth/callback",
    )
    # select_account: the Google account picked here decides whose data opens, so ask, unless it is only about more access.
    auth_url, state = flow.authorization_url(
        **({"prompt": "consent", "login_hint": rows[0]["email"]} if more_access and rows else {"prompt": "select_account consent"}),
        access_type="offline",
        include_granted_scopes="true",  # a later sign-in keeps the access to drafts and the calendar
    )
    # Persist code_verifier so PKCE token exchange works after flow reconstruction.
    code_verifier = getattr(flow, "code_verifier", None)
    expires_at = datetime.now(timezone.utc) + LOGIN_TIME_LIMIT
    await get_db()["oauth_flows"].insert_one({
        "_id": state,
        "client_config": config,
        "redirect_uri": flow.redirect_uri,
        "code_verifier": code_verifier,
        "calendar": calendar,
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
    if not code and await _resolve_session_optional(request):
        return RedirectResponse("/#/dashboard")  # they pressed Cancel, and are still signed in
    if not code or not state:
        return _oauth_error_html(
            "Google didn't give us access to your Gmail. If you pressed Cancel, nothing was saved. "
            "Without read access, Sherlock can't answer questions about your mail.",
        )
    saved = await get_db()["oauth_flows"].find_one_and_delete({"_id": state})
    if not saved:
        return _oauth_error_html(
            "This sign-in took longer than 10 minutes, or it was already used. Please start again.",
        )
    flow = Flow.from_client_config(
        saved["client_config"],
        scopes=None,  # Google can give more or less than the app asked for, and the library would refuse that
        redirect_uri=saved["redirect_uri"],
    )
    if saved.get("code_verifier"):
        flow.code_verifier = saved["code_verifier"]
    if request.cookies.get(LOGIN_STATE_COOKIE) != state:
        return _oauth_error_html(
            "This sign-in was started in a different browser. Please start again in this one.",
            status_code=401,
        )
    try:
        flow.fetch_token(code=code)
    except Exception as e:
        logger.error("Google sign-in failed: %s", e)
        return _oauth_error_html("Google didn't finish the sign-in. Please try again.")
    try:
        creds = flow.credentials
        if not set(gmail.SCOPES) <= set(creds.granted_scopes):
            return _oauth_error_html("Without read access, Sherlock can't answer questions about your mail. Please try again and allow it.")
        service = build("gmail", "v1", credentials=creds)
        profile = service.users().getProfile(userId="me").execute()
        addr = (profile.get("emailAddress") or "").strip()
        if not addr:
            return _oauth_error_html("Google didn't tell us your Gmail address. Please try again.", status_code=500)
        session_id = await _connect_gmail_account(get_db(), addr, creds)
        if saved.get("calendar") and gmail.CALENDAR_SCOPE in creds.granted_scopes:
            await get_db()["gmail_accounts"].update_one({"email": addr}, {"$set": {"google_calendar": "on"}})
    except Exception as e:
        logger.error("Failed to save OAuth token: %s", e)
        return _oauth_error_html("Google said yes, but we couldn't save the connection. Please try again.", status_code=500)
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


class EventCreate(BaseModel):
    title: str
    date: str
    time: Optional[str] = None
    description: Optional[str] = None
    source_email_id: Optional[str] = None
    proposal_id: Optional[str] = None  # if it comes from a proposal in the chat
    task_id: Optional[str] = None  # if it comes from the Today view
    time_zone: Optional[TimeZone] = None  # for the copy in Google Calendar


async def _in_google(db, session_id: str, change) -> dict:
    """Do the same in the user's Google Calendar, with `change(account)`. The app's own calendar has it already, so a problem is
    only something to tell the user."""
    rows = await gmail.get_account_rows(db, session_id=session_id)
    account = rows[0] if rows else {}
    if google_calendar.state(account) != "on":
        return {"googleProblem": google_calendar.state(account)}
    try:
        await change(account)
    except Exception as exc:
        return {"googleProblem": await google_calendar.problem(db, account, exc)}
    return {}


@app.post("/events")
async def create_event(event: EventCreate, request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    # A proposal has one event for each user, also if it's approved on two devices at once: the ID is always the same.
    # So does a task, until its date changes.
    origin = event.proposal_id or (event.task_id and f"{event.task_id} {event.source_email_id} {event.date} {event.time}")
    event_id = uuid.uuid5(uuid.NAMESPACE_OID, f"{session_id} {origin}") if origin else uuid.uuid4()
    doc = {
        "_id": str(event_id),
        "owner_session": session_id,
        "title": event.title.strip(),
        "date": event.date,
        "time": event.time,
        "description": event.description,
        "source": "manual" if not event.source_email_id else "from_email",
        "source_email_id": event.source_email_id,
        "proposal_id": event.proposal_id,
        "created_at": datetime.utcnow().isoformat(),
    }
    try:
        await db["events"].insert_one(doc)
    except DuplicateKeyError:
        doc = await db["events"].find_one({"_id": doc["_id"]}) or doc

    async def copy(account: dict) -> None:
        doc["google_id"] = await google_calendar.add(db, account, doc, event.time_zone)
        await db["events"].update_one({"_id": doc["_id"]}, {"$set": {"google_id": doc["google_id"]}})

    rows = await gmail.get_account_rows(db, session_id=session_id)
    wanted = event.time_zone and not doc.get("google_id") and rows and google_calendar.state(rows[0]) == "on"
    google = await _in_google(db, session_id, copy) if wanted else {}
    out = dict(doc)
    out["id"] = out.pop("_id")
    out.pop("owner_session", None)
    return {"ok": True, "event": out, **google}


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
            "proposal_id": 1,
            "google_id": 1,
            "done": 1,
            "created_at": 1,
        },
    ).to_list(length=1000)
    events = []
    for e in rows:
        e["id"] = e.pop("_id")
        events.append(e)
    events.sort(key=lambda e: ((e.get("date") or ""), (e.get("time") or ""), (e.get("title") or "")))
    return {"events": events}


class EventDone(BaseModel):
    done: bool


@app.put("/events/{event_id}/done")
async def complete_event(event_id: str, change: EventDone, request: Request):
    """Tick an event, or undo that. It stays in the calendar."""
    session_id = await _resolve_session(request)
    result = await get_db()["events"].update_one({"_id": event_id, "owner_session": session_id}, {"$set": {"done": change.done}})
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="This event no longer exists.")
    return {"ok": True}


@app.delete("/events/{event_id}")
async def delete_event(event_id: str, request: Request):
    session_id = await _resolve_session(request)
    db = get_db()
    event = await db["events"].find_one_and_delete({"_id": event_id, "owner_session": session_id}) or {}
    google = await _in_google(db, session_id, lambda account: google_calendar.delete(db, account, event["google_id"])) if event.get("google_id") else {}
    return {"ok": True, **google}


class EventChange(BaseModel):
    date: datetime_date
    time: Optional[Clock] = None
    time_zone: Optional[TimeZone] = None  # for the copy in Google Calendar, which refuses a time without one


@app.patch("/events/{event_id}")
async def move_event(event_id: str, change: EventChange, request: Request):
    """Give an event another day and time. Only the user's click gets here, like the button of a case whose interview has moved."""
    session_id = await _resolve_session(request)
    db, day = get_db(), change.date.isoformat()
    event = await db["events"].find_one_and_update({"_id": event_id, "owner_session": session_id}, {"$set": {"date": day, "time": change.time}})
    if not event:
        raise HTTPException(status_code=404, detail="This event no longer exists.")
    google = await _in_google(db, session_id, lambda account: google_calendar.move(
        db, account, event["google_id"], day, change.time, change.time_zone)) if event.get("google_id") else {}
    if google:  # the one in Google has the old date, and the page asks the user to change it there
        await db["events"].update_one({"_id": event_id}, {"$unset": {"google_id": ""}})
    return {"ok": True, **google}


class CalendarSetting(BaseModel):
    on: bool


@app.put("/google-calendar")
async def set_google_calendar(setting: CalendarSetting, request: Request):
    """Turn Google Calendar on or off. The page sends the user to Google if the permission is missing."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await gmail.get_account_rows(db, session_id=session_id)
    account = rows[0] if rows else {}
    if setting.on and (not google_calendar.is_allowed(account) or google_calendar.state(account) == "lost"):
        return {"problem": "permission"}
    await db["gmail_accounts"].update_one({"owner_session": session_id}, {"$set": {"google_calendar": "on" if setting.on else "off"}})
    return {"problem": None}


@app.get("/google-calendar")
async def get_same_time(start: AwareDatetime, request: Request):
    """What the user's Google Calendar has in the hour of an appointment. Nothing of it is saved."""
    session_id = await _resolve_session(request)
    db, events = get_db(), []

    async def look(account: dict) -> None:
        events.extend(await google_calendar.at_the_same_time(db, account, start))

    return {"events": events, **await _in_google(db, session_id, look)}


class TaskSetting(BaseModel):
    on: bool


class TaskChange(BaseModel):
    status: Literal["open", "done", "removed"]


@app.get("/tasks")
async def get_tasks(request: Request):
    """What the Today tab shows, and the state of the others for the chat. It only reads what tasks.py saved."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await gmail.get_account_rows(db, session_id=session_id)
    account = rows[0] if rows else {}
    tasks = await list_open(db, account) if account else []
    done = await list_done(db, account) if account else []
    if account:
        reasons = [t["email"] for t in done] + [t[k] and t[k]["email"] for t in tasks for k in ("moved", "question")]
        await mark_stored(db, account, [e for t in tasks for e in t["emails"]] + [e for e in reasons if e])
    if account.get("cases_on"):
        of_tasks = await cases.of_tasks(db, session_id)
        tasks = [{**t, "case": of_tasks.get(t["id"])} for t in tasks]
    return {
        "on": account.get("tasks_on", False),
        "unchecked": await count_unchecked(db, account) if account else 0,
        "tasks": tasks,
        "done": done,
        "closed": await list_closed(db, account) if account else [],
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
    if not await set_status(get_db(), session_id, task_id, change.status):
        raise HTTPException(status_code=404, detail="This task no longer exists.")
    return {"ok": True}


@app.post("/tasks/{task_id}/move-back")
async def undo_move(task_id: str, request: Request):
    """Give a task its old date back, after Sherlock moved it."""
    session_id = await _resolve_session(request)
    if not await move_back(get_db(), session_id, task_id):
        raise HTTPException(status_code=404, detail="There is nothing to undo.")
    return {"ok": True}


class NotOver(BaseModel):
    email_id: str


@app.post("/tasks/{task_id}/not-over")
async def keep_task_open(task_id: str, answer: NotOver, request: Request):
    """The user's "No" to the question on a task. A "Yes" is the same as the tick."""
    session_id = await _resolve_session(request)
    if not await answer_no(get_db(), session_id, task_id, answer.email_id):
        raise HTTPException(status_code=404, detail="This question is gone.")
    return {"ok": True}


@app.post("/ask")
async def ask(req: QueryRequest, request: Request):
    session_id = await _resolve_session(request)
    return await search.semantic_search(get_db(), req.query, session_id, top_k=req.top_k)


@app.post("/chat")
async def chat(req: ChatRequest, request: Request):
    session_id = await _resolve_session(request)
    arriving = _arriving.get(session_id)
    return StreamingResponse(
        chat_stream(get_db(), req, session_id, arriving and arriving.since),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/email/{email_id}")
async def get_email(email_id: str, request: Request):
    """Fetch full email content for the in-app reading panel."""
    session_id = await _resolve_session(request)
    db = get_db()
    accounts = await gmail.list_connected_emails(db, session_id=session_id)
    # An expired email gets the same 404 as a missing one and is never fetched from Gmail.
    meta = await search.fetch_email_doc(db, session_id, email_id, accounts)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Email {email_id} not found.")
    return read_email(meta, await gmail.fetch_payload(db, session_id, email_id, meta.get("accountEmail", "")))


@app.get("/accounts")
async def get_accounts(request: Request, response: Response):
    """Return all connected accounts with status, email count, and last-synced time."""
    session_id = await _resolve_session_optional(request)
    db = get_db()
    rows = await gmail.get_account_rows(db, session_id=session_id)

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
    rows = await gmail.get_account_rows(db, session_id=session_id)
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


class HistoryMessage(BaseModel):
    """A message of the chat. Its other fields, like the emails it shows, belong to the page and come back as they are."""

    model_config = ConfigDict(extra="allow")
    id: str
    role: Literal["user", "ai"]
    content: str


class HistoryMessages(BaseModel):
    messages: list[HistoryMessage]


async def _add_to_chat(db, session_id: str, messages: list[dict]) -> None:
    now = datetime.now(timezone.utc)
    for message in messages:
        await db["chat_messages"].update_one(
            {"owner_session": session_id, "id": message["id"]},
            {"$setOnInsert": {"message": message, "saved_at": now, "expires_at": now + CHAT_KEPT}},
            upsert=True,
        )


@app.get("/chat/history")
async def get_chat_history(request: Request):
    """The user's one chat, with the newest message last."""
    session_id = await _resolve_session(request)
    mine = {"owner_session": session_id, "expires_at": {"$gt": datetime.now(timezone.utc)}}
    newest = get_db()["chat_messages"].find(mine).sort([("saved_at", -1), ("_id", -1)]).limit(CHAT_SHOWN)
    return {"messages": [m["message"] for m in reversed(await newest.to_list(length=None))]}


@app.post("/chat/history")
async def add_to_chat_history(request: Request, body: HistoryMessages):
    """Add messages to the chat, whatever other browsers have added. One that is already there stays as it is."""
    session_id = await _resolve_session(request)
    await _add_to_chat(get_db(), session_id, [m.model_dump() for m in body.messages])
    return {"ok": True}


@app.delete("/chat/history")
async def clear_chat_history(request: Request):
    session_id = await _resolve_session(request)
    await get_db()["chat_messages"].delete_many({"owner_session": session_id})
    return {"ok": True}


class DailyRequest(BaseModel):
    utc_offset: int = Field(ge=-14 * 60, le=14 * 60)  # minutes, of the user's clock


class DailySetting(BaseModel):
    on: bool
    days: Literal["all", "weekdays"]


DAILY_SETTING = {"on": True, "days": "all"}  # until the user changes it


@app.put("/chat/daily/setting")
async def set_daily_message(setting: DailySetting, request: Request):
    """Turn the daily message on or off, and choose its days."""
    session_id = await _resolve_session(request)
    await get_db()["gmail_accounts"].update_one({"owner_session": session_id}, {"$set": {"daily_message": setting.model_dump()}})
    return {"ok": True}


@app.post("/chat/daily")
async def get_daily_message(req: DailyRequest, request: Request):
    """The daily message, if it is time for one. The page asks, and this decides."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await gmail.get_account_rows(db, session_id=session_id)
    account = rows[0] if rows else {}
    now = datetime.now(timezone(timedelta(minutes=req.utc_offset)))
    today = now.date().isoformat()
    nothing = {"wait": False, "message": None}
    setting = account.get("daily_message", DAILY_SETTING)
    free_day = setting["days"] == "weekdays" and now.weekday() >= 5
    if not account.get("tasks_on") or not setting["on"] or free_day or account.get("daily_message_day", "") >= today:
        return nothing
    # After a failed sync, another one would probably only make the user wait longer, so the message says it can be incomplete.
    outdated = now.timestamp() - (account.get("last_sync_at") or 0) > SYNC_MAX_AGE and not account.get("sync_problem")
    arriving = _arriving.get(session_id)
    if (outdated or session_id in _syncs) and not (arriving and arriving.is_checked()):
        start_sync(db, account["email"], session_id)
        return {"wait": True, "message": None}
    message = await write_message(db, account, now)
    # Checked and saved in one step, so of two devices that ask at the same moment, only one adds its message.
    moved = await db["gmail_accounts"].update_one(
        {"_id": account["_id"], "daily_message_day": {"$not": {"$gte": today}}}, {"$set": {"daily_message_day": today, "daily_message_at": now}})
    if not moved.matched_count:
        return nothing
    await _add_to_chat(db, session_id, [message])
    return {"wait": False, "message": message}


class WatchCreate(BaseModel):
    """The proposal from the chat, as the user approved it."""

    proposal_id: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    what: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=watches.WHAT_CHARS)]
    every: bool = False
    since: AwareDatetime


class WatchChange(BaseModel):
    running: bool


@app.get("/watches")
async def get_watches(request: Request):
    """What the user is waiting for. The chat needs the ended ones too, because its buttons show how things are now."""
    session_id = await _resolve_session(request)
    db = get_db()
    return {"watches": await watches.list_all(db, session_id, await gmail.list_connected_emails(db, session_id=session_id))}


@app.post("/watches")
async def start_watch(watch: WatchCreate, request: Request):
    session_id = await _resolve_session(request)
    started = await watches.start(get_db(), session_id, watch.proposal_id, watches.described(watch.what), watch.every, watch.since)
    return {"problem": None if started else "limit"}


@app.patch("/watches/{watch_id}")
async def change_watch(watch_id: str, change: WatchChange, request: Request):
    """Stop a watch, or let one that has ended go on."""
    session_id = await _resolve_session(request)
    db = get_db()
    watch = await db["watches"].find_one({"_id": watch_id, "owner_session": session_id})
    if not watch:
        raise HTTPException(status_code=404, detail="This watch no longer exists.")
    if change.running:
        return {"problem": None if await watches.go_on(db, session_id, watch) else "limit"}
    await watches.end(db, watch, "stopped")
    return {"problem": None}


class CaseSetting(BaseModel):
    on: bool


CaseName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=cases.NAME_CHARS)]


class CaseCreate(BaseModel):
    company: Annotated[CaseName, StringConstraints(min_length=1)]
    role: CaseName = ""


class CaseChange(BaseModel):
    stage: Optional[Literal["completed", "no_answer", "open"]] = None
    keep_open: bool = False


class CaseAnswer(BaseModel):
    answer: str  # the ID of a case, "new", or "none"


async def _own_case(session_id: str, case_id: str) -> dict:
    case = await cases.find(get_db(), session_id, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="This case no longer exists.")
    return case


@app.get("/cases")
async def get_cases(request: Request):
    """The user's job applications, and what Sherlock isn't sure about. It only reads what was saved."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await gmail.get_account_rows(db, session_id=session_id)
    is_on = bool(rows and rows[0].get("cases_on"))
    return {
        "on": is_on,
        "unchecked": await case_mail.count_unchecked(db, rows[0]) if is_on else 0,
        "questions": await case_mail.list_questions(db, session_id),
        "cases": await cases.list_all(db, session_id, datetime.now(timezone.utc)),
    }


@app.put("/cases/setting")
async def set_cases(setting: CaseSetting, request: Request):
    """Turn cases on or off. The next sync reads the mail; the saved cases stay when it's off."""
    session_id = await _resolve_session(request)
    since = {"cases_since": datetime.now(timezone.utc)} if setting.on else {}  # older mail causes no messages in the chat
    await get_db()["gmail_accounts"].update_one(
        {"owner_session": session_id, "cases_on": {"$ne": setting.on}}, {"$set": {"cases_on": setting.on, **since}})
    return {"ok": True}


@app.post("/cases")
async def add_case(case: CaseCreate, request: Request):
    """For an application without a confirmation."""
    session_id = await _resolve_session(request)
    return {"id": await cases.create(get_db(), session_id, case.company, case.role, datetime.now(timezone.utc))}


@app.post("/cases/questions/{question_id}")
async def answer_case_question(question_id: str, req: CaseAnswer, request: Request):
    """The user's click on one of the buttons. A question that was answered before, or is too old, changes nothing."""
    session_id = await _resolve_session(request)
    db = get_db()
    if req.answer not in ("new", "none"):
        await _own_case(session_id, req.answer)
    rows = await gmail.get_account_rows(db, session_id=session_id)
    if rows:
        await case_mail.answer_question(db, rows[0], question_id, req.answer)
    return {"ok": True}


@app.patch("/cases/{case_id}")
async def change_case(case_id: str, change: CaseChange, request: Request):
    session_id = await _resolve_session(request)
    await cases.change(get_db(), session_id, await _own_case(session_id, case_id), datetime.now(timezone.utc), **change.model_dump())
    return {"ok": True}


@app.delete("/cases/{case_id}")
async def delete_case(case_id: str, request: Request):
    """Its emails stay marked as read, so they don't open it again."""
    session_id = await _resolve_session(request)
    await get_db()["cases"].delete_one({"_id": case_id, "owner_session": session_id})
    return {"ok": True}


@app.post("/cases/{case_id}/draft")
async def write_case_draft(case_id: str, request: Request):
    """Write an email that asks how the application is going. It saves and sends nothing."""
    session_id = await _resolve_session(request)
    db = get_db()
    case = await _own_case(session_id, case_id)
    rows = await gmail.get_account_rows(db, session_id=session_id)
    person = cases.person_of(case)
    if not rows or not person:
        return {"draft": None, "problem": "nobody" if rows else "reconnect"}
    if not await count_question(db, rows[0]["email"]):
        return {"draft": None, "problem": "limit"}
    text = await case_draft.write(db, rows[0], case, datetime.now(timezone.utc))
    if not text:
        return {"draft": None, "problem": "claude"}
    draft = {"id": str(uuid.uuid4()), "email_id": person["email_id"], "to": person["sender"], "text": text, "account": rows[0]["email"]}
    return {"draft": draft, "problem": None}


class StyleNote(BaseModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=style.NOTE_CHARS)]


@app.put("/style")
async def save_style_note(req: StyleNote, request: Request):
    """Save how the user writes, for drafts. An empty note deletes the saved one."""
    session_id = await _resolve_session(request)
    await style.save_note(get_db(), session_id, req.note)
    return {"ok": True}


@app.post("/style/learn")
async def learn_style_note(request: Request):
    """Write a note about how the user writes, from emails they sent. It saves nothing: the user reads the note first."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await gmail.get_account_rows(db, session_id=session_id)
    if not rows:
        return {"note": None, "problem": "reconnect"}
    if not await count_question(db, rows[0]["email"]):
        return {"note": None, "problem": "limit"}
    try:
        emails = await style.sent_emails(db, rows[0])
    except Exception as exc:
        logger.warning("Style note: could not read the sent mail of %s: %r", rows[0]["email"], exc)
        return {"note": None, "problem": "reconnect" if _sync_problem(exc) == "reconnect" else "gmail"}
    if len(emails) < style.FEWEST:
        return {"note": None, "problem": "few"}
    note = await style.learn(emails)
    return {"note": note, "problem": None if note else "claude"}


class GmailDraft(BaseModel):
    id: str  # of the draft in the chat
    account: str  # the Gmail address that has the email
    email_id: str
    text: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]


@app.post("/drafts")
async def save_gmail_draft(req: GmailDraft, request: Request):
    """Save a reply from the chat as a draft in the user's Gmail. The address comes from the email, not from the page."""
    session_id = await _resolve_session(request)
    db = get_db()
    account = next((r for r in await gmail.get_account_rows(db, session_id=session_id) if r["email"] == req.account), None)
    if not account:
        return {"problem": "reconnect"}
    if not gmail_draft.is_allowed(account):
        return {"problem": "permission"}
    try:
        await gmail_draft.save(db, account, req.email_id, req.text)
    except Exception as exc:
        logger.warning("Could not save a draft in the Gmail of %s: %r", account["email"], exc)
        if isinstance(exc, GmailHttpError) and exc.resp.status == 404:
            return {"problem": "gone"}
        return {"problem": "reconnect" if _sync_problem(exc) == "reconnect" else "gmail"}
    await db["chat_messages"].update_one(
        {"owner_session": session_id, "message.prepared.id": req.id}, {"$set": {"message.prepared.$.in_gmail": True}})
    return {"problem": None}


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


@app.post("/emails/sync")
async def sync_emails(request: Request):
    """Start syncing this user's Gmail. /status says when it is done and how it went."""
    session_id = await _resolve_session(request)
    db = get_db()
    rows = await gmail.get_account_rows(db, session_id=session_id)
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
    if not search.ALLOW_SEED:
        raise HTTPException(status_code=403, detail="Seeding is off. Set ALLOW_SEED=1 to allow it.")
    db = get_db()
    session_id = await _resolve_session_optional(request)
    if not session_id:
        session_id = _random_id()
        await _start_session(db, response, session_id)
    path = Path(__file__).parent / "emails.json"
    emails = json.loads(path.read_text())
    # The mock dates are 13 days of 2024. Move them so the newest is today, and halve the days between them,
    # so they stay inside the 7-day window.
    newest = max(datetime.fromisoformat(e["date"]) for e in emails)
    now = datetime.now(timezone.utc)
    for e in emails:
        e["owner_session"] = session_id
        sent = now - (newest - datetime.fromisoformat(e["date"])) / 2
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
