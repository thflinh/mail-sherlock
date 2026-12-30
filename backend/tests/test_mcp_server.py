"""Another AI app can look into the owner's mail through MCP, and can't change anything or see anyone else's."""

import asyncio
import re
from datetime import UTC, date, timedelta
from types import SimpleNamespace

import mcp_server
import pytest
from evals import harness
from evals import run_everyday_eval as everyday
from evals.run_case_eval import save_cases
from mcp import Client
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
TOOLS = {"list_emails", "search_emails", "read_emails", "read_conversation", "get_tasks", "get_cases"}


class _Named:
    """The test database, which can't make views. It notes which collections the tools ask for."""

    def __init__(self, db):
        self.db, self.asked = db, set()

    def __getitem__(self, name):
        self.asked.add(name)
        return self.db[name]


def with_client(use):
    """Run `use(db, call)` on the test mailbox, where `call(tool, **arguments)` is a real MCP call and returns its text."""
    async def scenario():
        async with everyday.mailbox(main) as db:
            named = _Named(db)
            async with Client(mcp_server.make_server(named, harness.SESSION_ID)) as client:
                async def call(tool: str, **arguments) -> str:
                    result = await client.call_tool(tool, arguments)
                    return result.content[0].text

                call.client, call.asked = client, named.asked
                return await use(db, call)

    return asyncio.run(scenario())


def test_there_are_six_tools_and_all_of_them_only_read():
    async def use(_, call):
        return (await call.client.list_tools()).tools

    tools = with_client(use)
    assert {t.name for t in tools} == TOOLS
    assert all(t.annotations.read_only_hint and t.description for t in tools)


def test_a_client_can_look_up_mail_tasks_and_cases():
    async def use(db, call):
        await save_cases(db)
        found = await call("search_emails", words="ski weekend")
        email = re.match(r"\[(.+?)\] From:", found)[1]
        return {
            "listed": await call("list_emails", sender="Campus Weekly"),
            "found": await db["emails"].find_one({"id": email}),
            "read": await call("read_emails", ids=[email], question="ski weekend"),
            "conversation": await call("read_conversation", id=email, question="ski weekend"),
            "tasks": await call("get_tasks"),
            "cases": await call("get_cases"),
        }, email

    got, email = with_client(use)
    assert got["listed"].startswith("Emails that fit: 1\n")
    assert got["found"]["subject"] in got["read"] and f"[{email}]" in got["read"] and f"[{email}]" in got["conversation"]
    assert re.search(r"^- task: .+ \[[\w-]+\]$", got["tasks"], re.MULTILINE)
    assert re.search(r"^- Bluefin Labs, .+ \| Stage: offer \| .+ \[bf-03\]$", got["cases"], re.MULTILINE)


def test_a_long_email_is_cut_to_the_parts_that_fit_the_question():
    async def use(_, call):
        listed = await call("list_emails", sender="Campus Weekly")
        email = re.search(r"\[(.+?)\] From:", listed)[1]
        return [await call("read_emails", ids=[email], question=q) for q in ("library hours", "parking permits")]

    library, parking = with_client(use)
    assert library != parking


def test_nothing_changes_in_the_database():
    async def everything(db) -> dict:
        return {name: await db[name].find({}).to_list(length=None) for name in sorted(await db.list_collection_names())}

    async def use(db, call):
        await save_cases(db)
        before = await everything(db)
        used = {
            "list_emails": await call("list_emails"),
            "search_emails": await call("search_emails", words="ski weekend"),
            "read_emails": await call("read_emails", ids=["claim-05"], question="claim"),
            "read_conversation": await call("read_conversation", id="claim-05", question="claim"),
            "get_tasks": await call("get_tasks"),
            "get_cases": await call("get_cases", company="Bluefin"),
        }
        return before, await everything(db), used

    before, after, used = with_client(use)
    assert before["emails"] and before == after
    assert used.keys() == TOOLS and "[claim-05]" in used["read_emails"] and "[bf-03]" in used["get_cases"]


HIDDEN = {
    "someone else's": {"owner_session": "someone-else"},
    "too old": {"message_timestamp": everyday.NOW - timedelta(days=14, minutes=1)},
    "from a disconnected account": {"accountEmail": "old@example.com"},
}


@pytest.mark.parametrize("change", HIDDEN.values(), ids=HIDDEN)
def test_a_client_never_gets_mail_the_owner_may_not_see(change):
    async def use(db, call):
        # In the same conversation as an email the owner has.
        doc = await db["emails"].find_one({"id": "claim-05"}, {"_id": 0})
        chunk = await db["email_chunks"].find_one({"email_id": "claim-05"}, {"_id": 0})
        await db["emails"].insert_one({**doc, "id": "hidden", "subject": "zebra", "body": "zebra", "snippet": "zebra", **change})
        await db["email_chunks"].insert_one({**chunk, "email_id": "hidden", "text": "zebra"})
        by_id = [await call("read_emails", ids=["hidden"], question="zebra"), await call("read_conversation", id="hidden", question="zebra")]
        return by_id, [
            await call("list_emails"), await call("list_emails", first_day="2020-01-01"), await call("list_emails", account="old@example.com"),
            await call("search_emails", words="zebra"), await call("read_conversation", id="claim-05", question="zebra"),
        ]

    by_id, others = with_client(use)
    assert by_id == ["The app doesn't have this email anymore."] * 2
    assert "[claim-05]" in others[-1] and not [text for text in others if "zebra" in text or "hidden" in text]


def test_the_client_cant_choose_whose_mail_it_reads():
    async def use(db, call):
        await db["gmail_accounts"].insert_one({"email": "other@example.com", "owner_session": "someone-else", "tasks_on": True})
        fields = {f for t in (await call.client.list_tools()).tools for f in t.input_schema["properties"]}
        return fields, await call("list_emails", account="other@example.com"), await call("get_tasks", session_id="someone-else", owner="someone-else")

    fields, listed, tasks = with_client(use)
    assert fields == {"first_day", "last_day", "unread", "attachment", "sender", "account", "sent", "words", "ids", "id", "question", "company"}
    assert listed.startswith("other@example.com isn't an account of the user.")
    assert "- task: " in tasks


def test_the_views_have_all_the_tools_need_and_not_the_access_to_gmail():
    """Without a view, the tool would find nothing and say so, which is a wrong answer."""
    async def use(db, call):
        await save_cases(db)
        for tool, arguments in {"list_emails": {}, "search_emails": {"words": "ski"}, "read_emails": {"ids": ["claim-05"], "question": ""},
                                "read_conversation": {"id": "claim-05", "question": ""}, "get_tasks": {}, "get_cases": {}}.items():
            await call(tool, **arguments)
        return call.asked

    views = mcp_server.views("me")
    assert with_client(use) == views.keys()
    assert all(pipeline[0]["$match"] in ({"owner_session": "me"}, {"ingest_key": "me"}) for pipeline in views.values())
    assert views["gmail_accounts"][1] == {"$project": {"owner_session": 1, "email": 1, "tasks_on": 1}}


def test_a_day_is_a_day_on_this_computer():
    tools = mcp_server.IdTools(None, "me")
    assert tools._start_of(date(2026, 7, 1)).astimezone().replace(tzinfo=None).isoformat() == "2026-07-01T00:00:00"
    assert tools._start_of(date(2026, 7, 1)).tzinfo is UTC


def test_the_server_only_uses_its_own_address_and_the_views(monkeypatch):
    monkeypatch.delenv("MCP_MONGODB_URI", raising=False)
    monkeypatch.setenv("MONGODB_URI", "mongodb://the-app")
    with pytest.raises(SystemExit, match="MCP_MONGODB_URI is missing"):
        asyncio.run(mcp_server.serve())

    db, connected, served = AsyncMongoMockClient()["mail"], [], []

    async def connect(address):
        connected.append(address)
        return db

    async def nothing():
        pass

    def make_server(views, owner):
        served.append((views["emails"].name, owner))
        return SimpleNamespace(run_stdio_async=nothing)

    monkeypatch.setenv("MCP_MONGODB_URI", "mongodb://only-views")
    monkeypatch.setattr(mcp_server, "connect", connect)
    monkeypatch.setattr(mcp_server, "make_server", make_server)

    async def scenario():
        await db["gmail_accounts"].insert_one({"owner_session": "someone-else"})
        with pytest.raises(SystemExit, match="The views are missing or empty"):
            await mcp_server.serve()
        await db["mcp_gmail_accounts"].insert_one({"owner_session": "me"})
        await mcp_server.serve()

    asyncio.run(scenario())
    assert {*connected} == {"mongodb://only-views"} and served == [("mcp_emails", "me")]
