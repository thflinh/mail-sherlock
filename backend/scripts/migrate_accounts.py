"""One-time migration: give every user's stored data to their Google account.

A user used to be a browser. The cookie itself was the owner ID, so every sign-out and every new
browser left chats, events, and mail behind, and all Gmail connections shared one document. Now each
Google address has one document in `gmail_accounts`, with the owner ID its data is stored under.

For every old browser ID, this moves:
- mail, to the address it was synced from;
- chats and events, to the address the browser was used with. If it was used with several, nothing
  says who wrote them, and moving them could show them to someone else, so they are deleted.
It also deletes everything that belongs to no Google address, the old shared document, leftover
Google tokens, and the email/password users. Safe to re-run. Users who already signed in again
keep their new data and get their old data added.

Run from backend/ (uses MONGODB_URI). Start with the dry run: what is deleted can't be restored.
    python -m scripts.migrate_accounts --dry-run
    python -m scripts.migrate_accounts
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict

import main as app
from db import close_db, connect_db, get_db
from pymongo import ReturnDocument

# Where each kind of data keeps its owner ID
OWNER_FIELDS = {"emails": "owner_session", "email_chunks": "ingest_key", "events": "owner_session", "chat_history": "_id"}
OLD_SETTINGS = {"_id": {"$regex": "^(gmail_accounts$|oauth$|oauth_token|active_account)"}}


async def _addresses_by_browser(db, connections: list[dict]) -> dict[str, set[str]]:
    """Every old browser ID, with the Google addresses it was used with."""
    addresses = defaultdict(set)
    for connection in connections:
        addresses[connection["session_id"]].add(connection["email"].strip())
    # Saved by the app before it deleted old mail, so it also covers users who signed out long ago.
    for link in await db["session_accounts"].find({}).to_list(length=None):
        addresses[link["_id"]].update(link["emails"])
    synced = await db["emails"].aggregate([
        {"$match": {"owner_session": {"$ne": None}, "accountEmail": {"$ne": None}}},
        {"$group": {"_id": "$owner_session", "emails": {"$addToSet": "$accountEmail"}}},
    ]).to_list(length=None)
    for link in synced:
        addresses[link["_id"]].update(link["emails"])
    return addresses


async def migrate(db, *, dry_run: bool) -> dict:
    if not dry_run:
        await app._ensure_sign_in_indexes(db)
    shared = await db["settings"].find_one({"_id": "gmail_accounts"}) or {}
    connections = [
        c for c in shared.get("accounts") or []
        if isinstance(c, dict) and c.get("token_json") and c.get("session_id") and (c.get("email") or "").strip()
    ]
    browsers = await _addresses_by_browser(db, connections)
    owners = {a["email"]: a["owner_session"] for a in await db["gmail_accounts"].find({}).to_list(length=None)}
    moved, deleted = Counter(), Counter()

    async def owner_of(address: str, connection: dict | None = None) -> str:
        """The address's owner ID, created if it has none yet."""
        account = await db["gmail_accounts"].find_one_and_update(
            {"email": address},
            {"$setOnInsert": {"owner_session": app._random_id(), **(connection or {})}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return account["owner_session"]

    # An address connected in several browsers keeps its newest connection.
    newest = {c["email"].strip(): {k: c.get(k) for k in ("token_json", "last_sync_at")} for c in connections}
    moved["connections"] = len(newest.keys() - owners.keys())
    if not dry_run:
        for address, connection in newest.items():
            await owner_of(address, connection)

    # Two browsers of one user hold copies of the same mail, so only the first copy moves.
    stored = {
        address: set(await db["emails"].distinct("id", {"owner_session": owner})) for address, owner in owners.items()
    }
    for browser, addresses in browsers.items():
        if browser in owners.values():
            continue  # already a Google account's ID
        for address in addresses:
            have = stored.setdefault(address, set())
            ids = [i for i in await db["emails"].distinct("id", {"owner_session": browser, "accountEmail": address})
                   if i not in have]
            have.update(ids)
            chunks = {"ingest_key": browser, "email_id": {"$in": ids}}
            moved["emails"] += len(ids)
            moved["email_chunks"] += await db["email_chunks"].count_documents(chunks)
            if ids and not dry_run:
                owner = await owner_of(address)
                await db["email_chunks"].update_many(chunks, {"$set": {"ingest_key": owner}})
                await db["emails"].update_many(
                    {"owner_session": browser, "id": {"$in": ids}}, {"$set": {"owner_session": owner}})
        if len(addresses) != 1:
            continue
        (address,) = addresses
        history = await db["chat_history"].find_one({"_id": browser})
        events = await db["events"].count_documents({"owner_session": browser})
        moved["events"] += events
        moved["chat_history"] += bool(history)
        if (history or events) and not dry_run:
            owner = await owner_of(address)
            await db["events"].update_many({"owner_session": browser}, {"$set": {"owner_session": owner}})
            if history:
                # Like the app, keep the 20 newest chats.
                chats = {"$each": history.get("conversations") or [], "$sort": {"updated_at": 1}, "$slice": -20}
                await db["chat_history"].update_one({"_id": owner}, {"$push": {"conversations": chats}}, upsert=True)
                await db["chat_history"].delete_one({"_id": browser})

    # What is left belongs to nobody. IDs are listed before accounts are read, so someone who signs
    # in right now is either not in the list or has an account.
    found = {name: await db[name].distinct(field) for name, field in OWNER_FIELDS.items()}
    current = set(await db["gmail_accounts"].distinct("owner_session"))
    for name, field in OWNER_FIELDS.items():
        # None also matches records saved without an owner.
        nobody = {field: {"$in": [None, *(i for i in found[name] if i not in current)]}}
        if dry_run:
            deleted[name] = await db[name].count_documents(nobody) - moved[name]
        else:
            deleted[name] = (await db[name].delete_many(nobody)).deleted_count
    deleted["users_auth"] = await db["users_auth"].count_documents({})
    if not dry_run:
        await db["settings"].delete_many(OLD_SETTINGS)
        for name in ("users_auth", "auth_sessions", "session_accounts"):
            await db[name].drop()
    return {"moved": +moved, "deleted": +deleted}


def _print_report(result: dict, dry_run: bool) -> None:
    names = {"connections": "Gmail connections", "chat_history": "chat histories", "email_chunks": "search chunks",
             "users_auth": "email/password users"}
    for action, counts in result.items():
        listed = ", ".join(f"{n} {names.get(name, name)}" for name, n in counts.items()) or "nothing"
        print(f"{'Would be ' if dry_run else ''}{action}: {listed}")


async def _run(dry_run: bool) -> dict:
    await connect_db()
    try:
        return await migrate(get_db(), dry_run=dry_run)
    finally:
        await close_db()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="count only; change nothing")
    args = parser.parse_args()
    _print_report(asyncio.run(_run(args.dry_run)), args.dry_run)


if __name__ == "__main__":
    main()
