"""What the user is waiting for: emails they expect, in their own words. watch_mail.py looks for them in new mail.

Only a click starts or stops a watch (docs/adr/0001-only-a-click-changes-data.md). It also ends by itself, with the
first email that clearly fits or after 30 days.
"""

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta

from pymongo.errors import DuplicateKeyError, PyMongoError

from email_scope import CHAT_KEPT, eligible_filter

logger = logging.getLogger(__name__)

MOST = 10  # that run at once, for each user
LASTS = timedelta(days=30)
WHAT_CHARS = 90


def described(what: str | None) -> str:
    """What is watched for, as one short line. It can be the title of a message. Claude's answer is sometimes only a "{"."""
    line = " ".join((what or "").split())[:WHAT_CHARS].strip(" .")
    return line if re.search(r"\w", line) else ""


def start_item(what: str, every: bool, since: datetime) -> dict:
    """The proposal to start a watch, in the page's format. `since` is when Sherlock looked and the email wasn't there."""
    return {"id": str(uuid.uuid4()), "kind": "watch", "what": what, "every": every, "since": since.isoformat()}


def stop_item(watch: dict) -> dict:
    """A running watch with the button to stop it, in the page's format."""
    return {"id": str(uuid.uuid4()), "kind": "stop", "watch_id": watch["_id"], "what": watch["what"], "every": watch["every"]}


async def running(db, owner: str) -> list[dict]:
    """The oldest first."""
    return await db["watches"].find({"owner_session": owner, "status": "running"}).sort([("started_at", 1), ("_id", 1)]).to_list(length=None)


async def list_all(db, owner: str, accounts: list[str]) -> list[dict]:
    """For the page, also those that have ended: a button in the chat can be days old."""
    found = await db["watches"].find({"owner_session": owner}).sort("started_at", 1).to_list(length=None)
    ids = [n["email_id"] for w in found for n in w.get("news", [])]
    emails = {e["id"]: e for e in await db["emails"].find(
        {**eligible_filter(owner, accounts), "id": {"$in": ids}}, {"_id": 0, "id": 1, "subject": 1, "sender": 1}).to_list(length=None)}
    return [_for_page(w, emails) for w in found]


def _for_page(watch: dict, emails: dict[str, dict]) -> dict:
    """`emails` are the ones that are still stored. Without its email, a line in the history has only the day."""
    def iso(at: datetime | None) -> str | None:
        return at and at.replace(tzinfo=UTC).isoformat()

    return {
        "id": watch["_id"],
        **{k: watch[k] for k in ("what", "every", "status", "proposal_id")},
        "started_at": iso(watch["started_at"]),
        "ends_at": iso(watch["ends_at"]),
        "ended_at": iso(watch["expires_at"] - CHAT_KEPT) if "expires_at" in watch else None,
        "checked_at": iso(watch.get("checked_at")),
        "news": [{"email_id": n["email_id"], "fit": n["fit"], "at": iso(n["at"]),
                  **{k: emails.get(n["email_id"], {}).get(k) for k in ("subject", "sender")}} for n in sorted(watch.get("news", []), key=lambda n: n["at"])],
    }


async def start(db, owner: str, proposal_id: str, what: str, every: bool, since: datetime) -> bool:
    """False if the user already has as many as can run. The same proposal twice is one watch, also at the same moment."""
    watch_id = str(uuid.uuid5(uuid.NAMESPACE_OID, f"{owner} watch {proposal_id}"))
    if await db["watches"].find_one({"_id": watch_id}, {"_id": 1}):
        return True
    if len(await running(db, owner)) >= MOST:
        return False
    now = datetime.now(UTC)
    try:
        await db["watches"].insert_one({
            "_id": watch_id,
            "owner_session": owner,
            "proposal_id": proposal_id,
            "what": what,
            "every": every,
            "status": "running",  # or found, stopped, over
            # Mail that the app stored after this is new. The click can come long after Sherlock looked.
            "since": min(since, now),
            "started_at": now,
            "ends_at": now + LASTS,
            "told": [],  # the conversations the user got a message about
            "news": [],  # and the emails, for the Watching view: ID, time, and how each fits. Nothing of what is in them
        })
    except DuplicateKeyError:
        pass
    return True


async def end(db, watch: dict, status: str) -> None:
    """An ended watch stays as long as the messages about it, because they have a button to go on."""
    await db["watches"].update_one({"_id": watch["_id"], "status": "running"},
                                   {"$set": {"status": status, "expires_at": datetime.now(UTC) + CHAT_KEPT}})


async def go_on(db, owner: str, watch: dict) -> bool:
    """Watch for another 30 days. False if the user already has as many as can run."""
    if watch["status"] == "running":
        return True
    if len(await running(db, owner)) >= MOST:
        return False
    await db["watches"].update_one({"_id": watch["_id"]}, {
        "$set": {"status": "running", "ends_at": datetime.now(UTC) + LASTS}, "$unset": {"expires_at": ""}})
    return True


async def ensure_watch_indexes(db) -> None:
    try:
        await db["watches"].create_index("expires_at", expireAfterSeconds=0)
        await db["watches"].create_index("owner_session")
    except PyMongoError as exc:
        logger.warning("watches index setup failed: %s", exc)
