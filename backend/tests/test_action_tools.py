"""The tools that prepare something: what they refuse, and that the app's own data wins over what Claude gives them."""

import asyncio
from datetime import date, timedelta

import action_tools
import pytest
from action_tools import ActionTools
from anthropic import beta_async_tool
from evals import harness
from evals import run_everyday_eval as everyday

main = harness.import_main()
EMAILS = everyday.load_emails()
SAVED = {t["what"]: t for t in everyday.saved_tasks(EMAILS)}
NEW_YORK = -5 * 60


def with_mailbox(use, utc_offset: int = NEW_YORK, before=None):
    """Run `use(db, tools)` on the test mailbox at everyday.NOW, which is Friday, December 25, 5 PM in New York."""
    async def scenario():
        async with everyday.mailbox(main) as db:
            if before:
                await before(db)
            return await use(db, ActionTools(db, harness.SESSION_ID, "", utc_offset))

    return asyncio.run(scenario())


async def number_of(tools: ActionTools, what: str) -> str:
    """The number of a saved item, as Claude finds it."""
    lines = (await tools.get_tasks()).splitlines()
    return next(line for line in lines if f": {what} |" in line).split()[1]


# ── Drafts ────────────────────────────────────────────────────────────────────

HI = "Hi,\nI'll be there.\nAlex"


async def find(tools: ActionTools, email_id: str) -> int:
    """The number of an email that Claude has only seen in a list."""
    tools.ids.append(email_id)
    return len(tools.ids)


def test_a_draft_goes_to_the_sender():
    async def use(_, tools):
        lee = await find(tools, "shf-01")
        await tools.read_conversation(lee)
        return await tools.write_draft(lee, f"  {HI}\n"), tools.prepared

    said, [item] = with_mailbox(use)
    lee = next(e for e in EMAILS if e["id"] == "shf-01")
    assert {**item, "id": None} == {
        "id": None, "kind": "draft", "email_id": "shf-01", "stored": True, "to": lee["from"], "subject": lee["subject"], "text": HI,
        "account": lee["account"], "thread_id": lee["thread"], "emails": [{"id": "shf-01", "from": lee["from"]}]}
    assert lee["from"] in said and "Nothing has been sent" in said


@pytest.mark.parametrize(("to", "address"), [
    ("Elena Gomez <egomez@univ.example>", "Elena Gomez <egomez@univ.example>"),
    ("egomez@univ.example, sam.okoro@univ.example", "egomez@univ.example"),
    ("Alex <ALEX.rivera@example.com>, \"Gomez, Elena\" <egomez@univ.example>", "Gomez, Elena <egomez@univ.example>"),  # the user's other account
    ("arivera@univ.example", None), ("", None),
])
def test_an_answer_to_the_users_own_email_goes_to_who_got_it(to, address):
    async def change(db):
        await db["emails"].update_one({"id": "swp-01"}, {"$set": {"to": to}})

    async def use(_, tools):
        own = await find(tools, "swp-01")
        await tools.read_conversation(own)
        return await tools.write_draft(own, HI), tools.prepared

    said, prepared = with_mailbox(use, before=change)
    assert [p["to"] for p in prepared] == ([address] if address else [])
    assert address in said and prepared[0]["emails"] == [{"id": "swp-01", "from": None}] if address else "no one to reply to" in said


def test_the_whole_conversation_has_to_be_read_first():
    """Otherwise the user could already have answered, or the plan could have changed."""
    async def add(db):
        email = await db["emails"].find_one({"id": "shf-01"}, {"_id": 0})
        await db["emails"].insert_one({**email, "id": "shf-02", "message_timestamp": email["message_timestamp"] + timedelta(minutes=5)})

    async def use(_, tools):
        lee = await find(tools, "shf-01")
        said = [await tools.write_draft(lee, HI)]
        await tools.read_emails([lee])
        said.append(await tools.write_draft(lee, HI))
        before = list(tools.prepared)
        await tools.read_conversation(lee)
        return said, before, await tools.write_draft(lee, HI), tools.prepared

    said, before, written, prepared = with_mailbox(use, before=add)
    assert said == ["Read the conversation of email [1] first."] * 2 and not before
    assert written.startswith("Written, for ") and len(prepared) == 1


def test_a_draft_says_which_other_emails_it_uses():
    async def use(_, tools):
        jordan, priya = await find(tools, "mov-01"), await find(tools, "priya-01")
        await tools.read_conversation(jordan)
        before = await tools.write_draft(jordan, HI, others=[priya])
        await tools.read_emails([priya])
        await tools.write_draft(jordan, HI, others=[priya, jordan, priya])
        return before, tools.prepared

    before, [item] = with_mailbox(use)
    assert before == "Read email [2] first." and [e["id"] for e in item["emails"]] == ["mov-01", "priya-01"]


def test_a_second_draft_for_the_same_email_replaces_the_first():
    async def use(_, tools):
        lee, jordan = await find(tools, "shf-01"), await find(tools, "mov-01")
        for number in (lee, jordan):
            await tools.read_conversation(number)
        for number, text in ((lee, "One"), (jordan, "Two"), (lee, "Three")):
            await tools.write_draft(number, text)
        return tools.prepared

    assert [(p["email_id"], p["text"]) for p in with_mailbox(use)] == [("mov-01", "Two"), ("shf-01", "Three")]


@pytest.mark.parametrize(("given", "reason"), [
    ({"email": 1, "text": " \n"}, "Give the whole text"),
    ({"email": 0, "text": HI}, "an email that you already have"),
    ({"email": 9, "text": HI}, "an email that you already have"),
    ({"email": 1, "text": HI, "others": [9]}, "an email that you already have"),
])
def test_a_draft_is_refused_with_a_reason(given, reason):
    async def use(_, tools):
        await tools.read_conversation(await find(tools, "shf-01"))
        return await tools.write_draft(**given), tools.prepared

    said, prepared = with_mailbox(use)
    assert reason in said and not prepared


NOT_THE_USERS = pytest.mark.parametrize("change", [
    {"owner_session": "someone-else"}, {"accountEmail": "not-connected@example.com"}, {"message_timestamp": everyday.NOW - timedelta(days=15)}])


@NOT_THE_USERS
def test_no_draft_answers_or_uses_mail_the_user_may_not_see(change):
    async def hide(db):
        await db["emails"].update_one({"id": "shf-01"}, {"$set": change})

    async def use(_, tools):
        lee, jordan = await find(tools, "shf-01"), await find(tools, "mov-01")  # the page can send any ID
        for number in (lee, jordan):
            await tools.read_conversation(number)
        return await tools.write_draft(lee, HI), await tools.write_draft(jordan, HI, others=[lee]), tools.prepared

    answers, uses, prepared = with_mailbox(use, before=hide)
    assert answers == "The app doesn't have this email anymore." and uses == "Read email [1] first." and not prepared


# ── Finished tasks ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("what", ["Pay the $64.20 electric bill", "Upload your I-9 documents"])
def test_a_proposal_has_the_words_of_the_saved_task(what):
    async def use(_, tools):
        return await tools.propose_done(await number_of(tools, what)), tools.prepared

    said, [item] = with_mailbox(use)
    saved = SAVED[what]
    assert (item["what"], item["task_id"], item["due"], item["email_id"]) == (what, saved["_id"], saved["due"], saved["email_id"])
    assert what in said and "Nothing has changed" in said


def test_numbers_stay_the_same():
    async def use(_, tools):
        return await tools.get_tasks(), await tools.get_tasks()

    first, second = with_mailbox(use)
    assert first == second and first.splitlines()[0].startswith("- T1 ") and first.splitlines()[1].startswith("- T2 ")


def test_an_appointment_has_nothing_to_mark():
    async def use(_, tools):
        return await tools.propose_done(await number_of(tools, "Eye exam with Dr. Lin")), tools.prepared

    said, prepared = with_mailbox(use)
    assert "appointment" in said and not prepared


@pytest.mark.parametrize("task", ["T0", "T99", "1", "", "[1]", "task-19", "Pay the $64.20 electric bill"])
def test_an_unknown_task_is_refused_with_a_reason(task):
    async def use(_, tools):
        before = await tools.propose_done("T1")  # not looked up yet
        await tools.get_tasks()
        return before, await tools.propose_done(task), tools.prepared

    before, said, prepared = with_mailbox(use)
    assert before == said == "Give the number of a saved item from get_tasks, like T1." and not prepared


def test_a_task_whose_email_is_gone_has_nothing_to_open():
    async def forget(db):
        await db["emails"].delete_one({"id": "ele-01"})

    async def use(_, tools):
        await tools.propose_done(await number_of(tools, "Pay the $64.20 electric bill"))
        return tools.prepared

    [item] = with_mailbox(use, before=forget)
    assert not item["stored"] and item["email_id"] == "ele-01"


def test_the_11th_proposal_is_refused():
    async def use(_, tools):
        await tools.read_conversation(await find(tools, "shf-01"))
        await tools.write_draft(1, HI)  # a draft is no proposal
        lines = (await tools.get_tasks()).splitlines()
        tasks = [line.split()[1] for line in lines if " task: " in line]
        said = [await tools.propose_done(t) for t in tasks[:11]]
        return said, await tools.propose_done(tasks[0]), tools.prepared

    said, again, prepared = with_mailbox(use)
    assert len(prepared) == 1 + action_tools.PROPOSALS and all(s.startswith("Prepared") for s in said[:10])
    assert "only 10" in said[10] and again == said[0]  # one that is already there is no 11th


# ── Calendar events ───────────────────────────────────────────────────────────


def test_the_saved_words_day_and_time_win():
    async def use(_, tools):
        number = await number_of(tools, "Eye exam with Dr. Lin")
        said = await tools.propose_event(task=number, title="Party", day=date(2027, 2, 1), time="25:00", notes="Free", email=99)
        return said, tools.prepared

    said, [item] = with_mailbox(use)
    assert (item["title"], item["date"], item["time"], item["email_id"], item["notes"]) == ("Eye exam with Dr. Lin", "2027-01-06", "14:30", "eye-02", None)
    assert "Wed 2027-01-06 14:30" in said and "Nothing has changed" in said


def test_an_event_from_an_email_that_claude_has_read():
    async def use(_, tools):
        await tools.list_emails(sender="city museum")
        tour = {"title": "Curator's tour", "day": date(2027, 1, 9), "time": "14:00", "email": 1}
        before = await tools.propose_event(**tour)
        await tools.read_emails([1])
        return before, await tools.propose_event(**tour), tools.prepared

    before, said, [item] = with_mailbox(use)
    assert before == "Read email [1] first." and said.startswith("Prepared: Curator's tour, Sat 2027-01-09 14:00.")
    assert (item["email_id"], item["sender"], item["stored"]) == ("mus-01", "City Museum <news@citymuseum.example>", True)


def test_an_event_from_the_users_words_has_no_email():
    async def use(_, tools):
        await tools.propose_event(title="Conference", day=date(2027, 1, 20), notes="Ends on January 22")
        return tools.prepared

    [item] = with_mailbox(use)
    assert (item["title"], item["date"], item["time"], item["notes"], item["email_id"]) == ("Conference", "2027-01-20", None, "Ends on January 22", None)


@pytest.mark.parametrize(("given", "reason"), [
    ({}, "Give task, or title and day."),
    ({"title": "Lunch"}, "Give task, or title and day."),
    ({"title": "  ", "day": date(2027, 1, 1)}, "Give task, or title and day."),
    ({"title": "Lunch", "day": date(2027, 1, 1), "time": "25:00"}, "24-hour clock"),
    ({"title": "Lunch", "day": date(2027, 1, 1), "time": "noon"}, "24-hour clock"),
    ({"title": "Lunch", "day": date(2026, 12, 24)}, "Thu 2026-12-24 has passed: today is Fri 2026-12-25."),
    ({"title": "Lunch", "day": date(2027, 1, 1), "email": 99}, "an email that you already have"),
    ({"title": "Lunch", "day": date(2027, 1, 1), "email": 0}, "an email that you already have"),
    ({"task": "T99"}, "saved item from get_tasks"),
])
def test_an_event_is_refused_with_a_reason(given, reason):
    async def use(_, tools):
        await tools.get_tasks()
        return await tools.propose_event(**given), tools.prepared

    said, prepared = with_mailbox(use)
    assert reason in said and not prepared


def test_a_day_that_does_not_exist_is_refused_with_a_reason():
    async def use(_, tools):
        with pytest.raises(ValueError, match="day"):
            await beta_async_tool(tools.propose_event).call({"title": "Lunch", "day": "2027-02-30"})
        return tools.prepared

    assert not with_mailbox(use)


@pytest.mark.parametrize("what", ["Study group", "Could you tell me whether the credits from my summer course have been added to my record?"])
def test_a_saved_item_that_is_over_or_has_no_day_is_refused(what):
    async def rename(db):
        await db["tasks"].update_one({"what": "Algorithms study group"}, {"$set": {"what": "Study group"}})  # yesterday

    async def use(_, tools):
        return await tools.propose_event(task=await number_of(tools, what)), tools.prepared

    said, prepared = with_mailbox(use, before=rename)
    assert ("has passed" if what == "Study group" else "has no day") in said and not prepared


@pytest.mark.parametrize(("utc_offset", "today"), [(NEW_YORK, 25), (3 * 60, 26)])
def test_today_is_the_users_day(utc_offset, today):
    """It is 10 PM in UTC: still December 25 in New York, and already the 26th in Istanbul."""
    async def use(_, tools):
        return [(await tools.propose_event(title="Walk", day=date(2026, 12, d))).split(":")[0] for d in (today - 1, today)]

    before, on_the_day = with_mailbox(use, utc_offset)
    assert "has passed" in before and on_the_day == "Prepared"


def test_the_same_event_counts_once():
    async def use(_, tools):
        for notes in ("At noon", "Bring cash"):
            await tools.propose_event(title="Lunch", day=date(2027, 1, 1), notes=notes)
        await tools.propose_event(title="Lunch", day=date(2027, 1, 2))
        return tools.prepared

    assert [p["date"] for p in with_mailbox(use)] == ["2027-01-01", "2027-01-02"]


@NOT_THE_USERS
def test_no_event_comes_from_mail_the_user_may_not_see(change):
    async def hide(db):
        await db["emails"].update_one({"id": "mus-01"}, {"$set": change})

    async def use(_, tools):
        tools.ids = ["mus-01"]  # the page can send any ID
        read = await tools.read_emails([1])
        return read, await tools.propose_event(title="Tour", day=date(2027, 1, 9), email=1), tools.prepared

    read, said, prepared = with_mailbox(use, before=hide)
    assert read == "The app doesn't have this email anymore." and said == "Read email [1] first." and not prepared
