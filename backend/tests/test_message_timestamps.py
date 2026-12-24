"""Gmail's internalDate is saved at ingest."""

import asyncio
from datetime import UTC, datetime

from evals import harness
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
EMAILS = harness.load_emails()
PRIMARY = "alex.rivera@example.com"


def _as_utc(value: datetime) -> datetime:
    """MongoDB returns naive UTC datetimes unless the client is created tz-aware."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _internal_date(fakes: dict, account: str, email_id: str) -> datetime:
    raw = fakes[account].get(userId="me", id=email_id).execute()
    return datetime.fromtimestamp(int(raw["internalDate"]) / 1000, UTC)


def test_sync_stores_internal_date_as_message_timestamp():
    async def scenario():
        db = AsyncMongoMockClient()["test"]
        fakes = await harness.ingest(main, db, EMAILS, datetime.now(UTC))
        return fakes, await db["emails"].find({}).to_list(length=None)

    fakes, docs = asyncio.run(scenario())
    assert len(docs) == len(EMAILS)
    for d in docs:
        assert _as_utc(d["message_timestamp"]) == _internal_date(fakes, d["accountEmail"], d["id"])


def test_missing_internal_date_is_stored_as_none():
    raw = harness.to_gmail_message(EMAILS[0], datetime.now(UTC))
    del raw["internalDate"]
    assert main._raw_message_to_doc(raw, PRIMARY)["message_timestamp"] is None
