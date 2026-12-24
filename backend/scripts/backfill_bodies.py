"""One-time backfill: store the parsed full body for emails synced before bodies were kept.

Sync used to keep only the first 2,000 characters and then drop the body before saving, and
it skips IDs it already has, so older records would never get one. For each connected account
this finds stored emails inside the 30-day window without a `content_hash`, fetches each from
Gmail once, and saves the parsed body, its sections, the hash, attachment names, a body
embedding computed from the parsed text, and the body's chunks. Emails that have a body but no
chunks get them from the stored body, without Gmail. Mail outside the window is left alone:
nothing can read it. Safe to re-run; it only touches emails still missing a body or chunks.

Run from backend/ (uses MONGODB_URI and the account tokens stored in the database):
    python -m scripts.backfill_bodies --dry-run
    python -m scripts.backfill_bodies
"""

from __future__ import annotations

import argparse
import asyncio

import main as app
from chunk_index import rebuild_chunks_for_emails
from db import close_db, connect_db, get_db
from email_scope import eligible_filter
from embeddings import add_embeddings_inplace
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.errors import HttpError

BODY_FIELDS = ("body", "body_sections", "content_hash", "attachment_names")


async def _backfill_account(db, row: dict, *, dry_run: bool) -> dict:
    account = row["email"].strip()
    report = {"account": account, "to_fetch": 0, "to_chunk": 0, "backfilled": 0, "not_found": 0, "failed": 0,
              "error": None}

    # {field: None} matches both a missing field and an explicit null.
    scope = {**eligible_filter(row["session_id"], [account]), "accountEmail": account}
    query = {**scope, "content_hash": None}
    ids = [d["id"] for d in await db["emails"].find(query, {"id": 1, "_id": 0}).to_list(length=None)]
    # Chunks without a timestamp count as missing: the app deletes them when it starts.
    chunked = await db["email_chunks"].distinct(
        "email_id", {"ingest_key": row["session_id"], "message_timestamp": {"$ne": None}})
    unchunked = await db["emails"].find(
        {**scope, "body": {"$nin": [None, ""]}, "id": {"$nin": chunked}}, {"_id": 0, "emb_subject": 0, "emb_body": 0}
    ).to_list(length=None)
    report.update(to_fetch=len(ids), to_chunk=len(unchunked))
    if dry_run:
        return report
    await rebuild_chunks_for_emails(db, unchunked)
    if not ids:
        return report

    creds = await app._credentials_from_row(row)
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(GoogleRequest())
        except (RefreshError, TransportError) as exc:
            report["error"] = f"token refresh failed ({exc}); reconnect the account"
            return report
        await app._persist_refreshed_credentials(db, account, creds)

    svc = app.build("gmail", "v1", credentials=creds)
    docs = []
    for email_id in ids:
        try:
            raw = svc.users().messages().get(userId="me", id=email_id, format="full").execute()
        except HttpError as exc:
            report["not_found" if exc.resp.status == 404 else "failed"] += 1
            continue
        docs.append(app._raw_message_to_doc(raw, account))

    add_embeddings_inplace(docs)  # emb_body was computed from the old, unparsed text
    for doc in docs:
        update = {key: doc[key] for key in (*BODY_FIELDS, "emb_body")}
        await db["emails"].update_one({"id": doc["id"], "owner_session": row["session_id"]}, {"$set": update})
        report["backfilled"] += 1
    await rebuild_chunks_for_emails(db, [{**doc, "owner_session": row["session_id"]} for doc in docs])
    return report


async def backfill(db, *, dry_run: bool) -> dict:
    doc = await db["settings"].find_one({"_id": app.ACCOUNTS_DOC_ID}) or {}
    rows = [
        r for r in doc.get("accounts") or []
        if isinstance(r, dict) and r.get("token_json") and r.get("session_id") and (r.get("email") or "").strip()
    ]
    return {"accounts": [await _backfill_account(db, r, dry_run=dry_run) for r in rows]}


def _print_report(result: dict, dry_run: bool) -> None:
    for r in result["accounts"]:
        if r["error"]:
            print(f"{r['account']}: {r['error']}")
            continue
        done = "" if dry_run else f"; backfilled {r['backfilled']}; {r['not_found']} not found; {r['failed']} failed"
        built = "" if dry_run else ", now built"
        print(f"{r['account']}: {r['to_fetch']} emails in the window without a stored body{done}; "
              f"{r['to_chunk']} with a body but no chunks{built}")


async def _run(dry_run: bool) -> dict:
    await connect_db()
    try:
        return await backfill(get_db(), dry_run=dry_run)
    finally:
        await close_db()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="count only; fetch and write nothing")
    args = parser.parse_args()
    _print_report(asyncio.run(_run(args.dry_run)), args.dry_run)


if __name__ == "__main__":
    main()
