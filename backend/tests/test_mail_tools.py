"""The mail tools find exactly the right emails, and nothing that the user may not see."""

import asyncio
from datetime import date, timedelta

import mail_tools
import pytest
from action_tools import ActionTools
from anthropic import beta_async_tool
from evals import harness
from evals import run_everyday_eval as everyday
from mail_tools import MailTools

main = harness.import_main()
EMAILS = everyday.load_emails()
QUESTIONS = {q["id"]: q for q in everyday.load_questions()}
NEW_YORK = -5 * 60


def with_mailbox(use, question: str = "", utc_offset: int = NEW_YORK):
    """Run `use(db, tools)` on the test mailbox at everyday.NOW."""
    async def scenario():
        async with everyday.mailbox(main) as db:
            return await use(db, MailTools(db, harness.SESSION_ID, question, utc_offset))

    return asyncio.run(scenario())


def limits(rule: dict) -> dict:
    """What Claude should give list_emails for a rule in everyday.jsonl."""
    first, last = rule.get("days", (None, None))
    return {"first_day": first and date.fromisoformat(first), "last_day": last and date.fromisoformat(last),
            "sender": rule.get("from"), **{k: rule[k] for k in ("unread", "attachment", "account", "sent") if k in rule}}


def test_lists_exactly_the_right_emails():
    asked = [q for q in QUESTIONS.values() if q["kind"] in ("list", "count", "nothing")]
    assert len(asked) == 26

    async def use(db, _):
        found = {}
        for q in asked:
            rule = q["match"]
            if "ids" in rule:  # "Did anyone send me a file this week?"
                rule = {"attachment": True, "days": ["2026-12-21", "2026-12-25"]}
            tools = MailTools(db, harness.SESSION_ID, q["question"], NEW_YORK)
            text = await tools.list_emails(**limits(rule))
            found[q["id"]] = (tools.ids, text.splitlines()[0])
        return found

    for name, (ids, title) in with_mailbox(use).items():
        right = everyday.matching(QUESTIONS[name]["match"], EMAILS)
        may = everyday.matching(QUESTIONS[name].get("may", {"ids": []}), EMAILS) if name == "file-this-week" else []
        assert {*ids} - {*may} == {*right} and everyday.newest_first(ids, EMAILS), name
        assert title == f"Emails that fit: {len(ids)}", name


def test_a_day_is_the_users_day():
    async def use(_, tools):
        text = await tools.list_emails(first_day=date(2026, 12, 25), last_day=date(2026, 12, 25))
        return tools.ids, text

    late = {"eve-01", "eve-02"}  # Thursday evening in New York, Friday in UTC
    ids, text = with_mailbox(use)
    assert not late & set(ids) and "Sent: Fri 2026-12-25 16:30 | Subject: Our team photo | Attached: team-photo.jpg" in text
    assert late <= set(with_mailbox(use, utc_offset=0)[0])


def test_a_long_list_is_cut_but_the_count_is_real(monkeypatch):
    monkeypatch.setattr(mail_tools, "LISTED", 3)

    async def use(_, tools):
        return await tools.list_emails(unread=True), tools.ids

    text, ids = with_mailbox(use)
    unread = everyday.matching({"unread": True}, EMAILS)
    assert text.startswith(f"Emails that fit: {len(unread)}. These are the newest 3:") and ids == unread[:3]


@pytest.mark.parametrize(("name", "sender", "fits"), [
    ("Lee", "Lee Tran <ltran@univ.example>", True),
    ("lee", "Sleep Co <hi@sleep.example>", False),
    ("Bluefin Labs", "Hannah Cole <hannah.cole@bluefinlabs.example>", True),
    ("ltran@univ.example", "Lee Tran <ltran@univ.example>", True),
    ("A.B (c", "ABC <abc@mail.example>", False),
])
def test_a_sender_matches_from_the_start_of_a_word(name, sender, fits):
    async def use(db, tools):
        doc = await db["emails"].find_one({"id": "xmas-07"}, {"_id": 0})
        await db["emails"].delete_many({})
        await db["emails"].insert_one({**doc, "sender": sender})
        await tools.list_emails(sender=name)
        return tools.ids

    assert with_mailbox(use) == (["xmas-07"] if fits else [])


def test_a_mistyped_account_is_not_an_empty_list():
    async def use(_, tools):
        return await tools.list_emails(account="arivera@univ.example.com", show=True), tools.shown

    text, shown = with_mailbox(use)
    assert "Emails that fit" not in text and "arivera@univ.example" in text.split("Their accounts: ")[1] and not shown


def test_numbers_stay_the_same_and_are_the_only_way_to_open_an_email():
    async def use(_, tools):
        before = await tools.read_emails([1]), await tools.read_conversation(1)
        await tools.list_emails(sender="Maya Lin", unread=False, first_day=date(2026, 12, 25))
        found = await tools.search_emails("team photo from the robot contest")
        return before, found, tools.ids, await tools.read_emails([1]), await tools.read_emails([0]), await tools.read_emails([1] * 6)

    before, found, ids, text, zero, six = with_mailbox(use)
    assert ids[0] == "xmas-07" and len(ids) == len(set(ids)) == mail_tools.FOUND and "[1] From: Maya Lin" in found
    assert text.startswith("[1] From: Maya Lin") and "Is it OK if I put it on the club website?" in text
    assert all(answer.startswith("Give ") for answer in (*before, zero, six))


def test_reads_the_part_of_a_long_email_that_fits_the_question():
    async def use(_, tools):
        await tools.list_emails(sender="Campus Weekly")
        return await tools.read_emails([1])

    text = with_mailbox(use, question="How late is the Main Library open?")
    assert "close at 10 PM instead of midnight" in text and len(text) < 12_500


def test_a_conversation_has_the_users_replies_and_is_in_order():
    async def use(_, tools):
        await tools.list_emails(sender="Denise")  # signs the emails, but isn't the sender
        nothing = list(tools.ids)
        await tools.list_emails(sender="Linden Court Maintenance", last_day=date(2026, 12, 16))
        return nothing, await tools.read_conversation(1), tools.ids

    nothing, text, ids = with_mailbox(use)
    places = [text.index(f"[{ids.index(i) + 1}] From: ") for i in ("sink-01", "sink-02", "sink-03", "sink-04", "sink-05")]
    assert not nothing and len(ids) == 5 and places == sorted(places)
    assert "From: you | To: Linden Court Maintenance" in text
    assert text.count("He can use the spare key if I'm out.") == 1  # sink-04 quotes it


def test_says_when_a_conversation_has_later_emails():
    async def use(db, tools):
        # Someone else's reply in a conversation with the same ID doesn't count.
        doc = await db["emails"].find_one({"id": "bf-03"}, {"_id": 0})
        later = {"id": "hidden", "owner_session": "someone-else", "message_timestamp": everyday.NOW - timedelta(hours=1)}
        await db["emails"].insert_one({**doc, **later})
        listed, found = await tools.list_emails(sender="Hannah Cole"), await tools.search_emails("signing bonus and base salary")
        return listed, found, await tools.read_emails([1, 2])

    for text in with_mailbox(use):
        about = [line for line in text.splitlines() if "From: Hannah Cole" in line]
        assert next(line for line in about if "2026-12-19" in line).endswith(" | 2 later in this conversation")
        assert not any("later" in line for line in about if "2026-12-22" in line)


def test_words_like_tomorrow_become_dates():
    async def use(_, tools):
        listed = await tools.list_emails(first_day=date(2026, 12, 24))
        return listed, tools.texts["xmas-06"]

    listed, original = with_mailbox(use)
    assert "no electricity in your building Saturday, December 26 from 9 to 11 AM" in listed
    assert "help desk shift Friday, December 25 from 6 to 9 PM" in listed  # sent the day before
    assert "tomorrow from 9 to 11 AM" in original  # quotes on the page stay as they were written


def test_tasks_come_from_the_today_tab():
    async def use(db, tools):
        text, ids = await tools.get_tasks(), tools.ids
        await db["gmail_accounts"].update_many({}, {"$set": {"tasks_on": False}})
        return text, ids, await tools.get_tasks()

    text, ids, off = with_mailbox(use)
    lines = text.splitlines()
    assert len(lines) == len(everyday.saved_tasks(EMAILS)) and off.startswith("Task finding is off")
    grades = next(line for line in lines if "midterm grades" in line)
    assert "Mon 2026-12-28 12:00" in grades and grades.endswith(f"[{ids.index('grading-01') + 1}]")
    assert any(line.startswith("- waiting: Could you tell me whether the credits") and "registrar@univ.example" in line for line in lines)
    assert next(line for line in lines if "hike photos" in line).split(" | ")[-1].startswith("From: you [")  # the user promised it
    passport = next(line for line in lines if "passport" in line)  # its email is older than 14 days
    assert not passport.endswith("]") and "abr-01" not in ids


HIDDEN = {
    "someone else's": {"owner_session": "someone-else"},
    "older than 14 days": {"message_timestamp": everyday.NOW - timedelta(days=14, minutes=1)},
    "from a disconnected account": {"accountEmail": "old@example.com"},
}


@pytest.mark.parametrize("change", HIDDEN.values(), ids=HIDDEN)
def test_no_tool_shows_mail_the_user_may_not_see(change):
    async def use(db, tools):
        # In the same conversation as an email the user has.
        doc = await db["emails"].find_one({"id": "claim-05"}, {"_id": 0})
        chunk = await db["email_chunks"].find_one({"email_id": "claim-05"}, {"_id": 0})
        secret = {"id": "hidden", "subject": "zebra", "body": "zebra", "snippet": "zebra"}
        await db["emails"].insert_one({**doc, **secret, **change})
        await db["email_chunks"].insert_one({**chunk, "email_id": "hidden", "text": "zebra"})
        task = await db["tasks"].find_one({}, {"_id": 0})
        await db["tasks"].insert_one({**task, "_id": "hidden", "what": "zebra", "email_id": "hidden", "owner_session": "someone-else"})
        answers = [
            await tools.list_emails(), await tools.list_emails(sender="Halden"), await tools.search_emails("zebra"),
            await tools.search_emails("zebra", sender="Halden"), await tools.get_tasks(),
            await tools.list_emails(account="old@example.com"), await tools.list_emails(first_day=date(2020, 1, 1)),
        ]
        assert "hidden" not in tools.ids
        answers.append(await tools.read_conversation(tools.ids.index("claim-05") + 1))
        # Even with a number for it.
        tools.ids.append("hidden")
        return [*answers, await tools.read_emails([len(tools.ids)]), await tools.read_conversation(len(tools.ids))]

    answers = with_mailbox(use)
    assert not [a for a in answers if "zebra" in a]
    assert answers[-1] == answers[-2] == "The app doesn't have this email anymore."


def test_the_tools_only_read():
    async def everything(db) -> dict:
        return {name: await db[name].find({}).to_list(length=None) for name in sorted(await db.list_collection_names())}

    async def use(db, tools):
        before = await everything(db)
        await tools.list_emails()
        await tools.search_emails("ski weekend")
        await tools.read_emails([1, 2])
        await tools.read_conversation(1)
        await tools.get_tasks()
        await tools.get_cases()
        await tools.get_cases(company="Northlake")
        actions = ActionTools(db, harness.SESSION_ID, "", NEW_YORK)
        await actions.get_tasks()
        await actions.propose_done("T1")
        await actions.propose_event(task="T1")
        await actions.propose_event(title="Lunch", day=date(2027, 1, 1))
        await actions.list_emails()
        await actions.read_conversation(1)
        await actions.write_draft(1, "Hi,\nthanks!\nAlex")
        assert [p["kind"] for p in actions.prepared] == ["done", "event", "draft"]  # T1 is overdue
        return before, await everything(db)

    before, after = with_mailbox(use)
    assert before["emails"] and before == after


def test_claude_is_told_what_every_field_means():
    for tool in ("list_emails", "search_emails", "read_emails", "read_conversation", "get_tasks", "get_cases", "write_draft", "propose_event", "propose_done"):
        described = beta_async_tool(getattr(ActionTools(None, "", ""), tool)).to_dict()
        assert described["description"] and all("description" in f for f in described["input_schema"]["properties"].values()), tool
