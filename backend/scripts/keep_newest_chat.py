"""One-time move: make every user's newest chat the one chat that the app has now.

A user used to have up to 20 chats, all in one document in `chat_history`. Now each message is its
own record in `chat_messages`, and MongoDB deletes it 14 days after it was written.

For every user, this moves the messages of the newest chat, except those that are older than that,
and deletes everything else in `chat_history`. What was already written in the new chat stays.
Safe to re-run.

Run from backend/ (uses MONGODB_URI). Start with the dry run: what is deleted can't be restored.
    python -m scripts.keep_newest_chat --dry-run
    python -m scripts.keep_newest_chat
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import UTC, datetime

import main as app
from db import close_db, connect_db, get_db


def _utc(saved: str) -> datetime:
    """The page wrote times with a time zone, and the server in UTC without one."""
    time = datetime.fromisoformat(saved)
    return time if time.tzinfo else time.replace(tzinfo=UTC)


def _has_question(chat: dict) -> bool:
    return any(m["role"] == "user" for m in chat["messages"])


def _records(owner: str, chat: dict) -> list[dict]:
    """The chat's messages as `chat_messages` has them."""
    messages = chat["messages"]
    first = next(i for i, m in enumerate(messages) if m["role"] == "user")  # older chats start with a greeting
    records = []
    written = _utc(chat["updated_at"])
    for i in range(len(messages) - 1, first - 1, -1):
        message = {k: v for k, v in messages[i].items() if k != "time"}
        # Before December 26, 2026, messages had no day. They count as written with the next one that has it,
        # or when the chat was last saved.
        if "at" in message:
            written = min(written, _utc(message["at"]))
        message = {"at": written.isoformat(), **message, "id": f"{chat['id']}-{i}",
                   "role": "user" if message["role"] == "user" else "ai"}
        records.append({"owner_session": owner, "id": message["id"], "message": message,
                        "saved_at": written, "expires_at": written + app.CHAT_KEPT})
    return records[::-1]


async def keep_newest(db, *, dry_run: bool) -> dict:
    if await db["settings"].find_one({"_id": "gmail_accounts"}):
        raise SystemExit("Run scripts.migrate_accounts first: it finds out whose the old chats are.")
    if not dry_run:
        await app._ensure_chat_indexes(db)
    moved, deleted = Counter(), Counter()
    now = datetime.now(UTC)
    for history in await db["chat_history"].find({}).to_list(length=None):
        chats = history.get("conversations") or []
        newest = max(filter(_has_question, chats), key=lambda c: c["updated_at"], default=None)
        records = [r for r in _records(history["_id"], newest) if r["expires_at"] > now] if newest else []
        moved["chats"] += bool(records)
        moved["messages"] += len(records)
        deleted["chats"] += len(chats) - bool(records)
        deleted["messages"] += sum(len(c["messages"]) for c in chats) - len(records)
        if dry_run:
            continue
        for record in records:
            await db["chat_messages"].update_one(
                {"owner_session": record["owner_session"], "id": record["id"]}, {"$setOnInsert": record}, upsert=True)
        await db["chat_history"].delete_one({"_id": history["_id"]})
    return {"moved": +moved, "deleted": +deleted}


def _print_report(result: dict, dry_run: bool) -> None:
    for action, counts in result.items():
        listed = ", ".join(f"{n} {name}" for name, n in counts.items()) or "nothing"
        print(f"{'Would be ' if dry_run else ''}{action}: {listed}")


async def _run(dry_run: bool) -> dict:
    await connect_db()
    try:
        return await keep_newest(get_db(), dry_run=dry_run)
    finally:
        await close_db()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="count only; change nothing")
    args = parser.parse_args()
    _print_report(asyncio.run(_run(args.dry_run)), args.dry_run)


if __name__ == "__main__":
    main()
