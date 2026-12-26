"""How much of each email goes into the text a reply is written from."""

import asyncio
from datetime import datetime, timedelta, timezone

import chunk_index
import evidence
import pytest
from evidence import with_dates
from mongomock_motor import AsyncMongoMockClient

QUESTION = "How much is the invoice total?"
ANSWER = "The invoice total due is $145."


def fit(*bodies: str) -> list[str]:
    """The text each of these emails gets in the prompt, best email first."""
    docs = [{"id": f"e{i}", "owner_session": "s", "subject": "x", "body": b} for i, b in enumerate(bodies)]

    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await chunk_index.rebuild_chunks_for_emails(db, docs)
        return await evidence.fit_evidence(db, QUESTION, docs)

    return [e["body"] for e in asyncio.run(scenario())]


def long_email(name: str) -> str:
    """About 13,000 characters, with the answer at the very end."""
    filler = [f"Note {i} " + " ".join(f"{name}{i}w{j}" for j in range(100)) for i in range(15)]
    return "\n\n".join([*filler, f"{ANSWER} Sent by {name}."])


# ── Dates ─────────────────────────────────────────────────────────────────────


def dated(body: str = "", subject: str = "", hours: int = 0, day: int = 31) -> dict:
    """An email that came at 11 PM on Thursday, December 31, for a user who is `hours` from UTC."""
    email = {"message_timestamp": datetime(2026, 12, day, 23), "body": body, "subject": subject, "snippet": body}
    return with_dates(email, timezone(timedelta(hours=hours)))


@pytest.mark.parametrize(("text", "expected"), [
    ("The power is off tomorrow from 9 to 11 AM.", "The power is off Friday, January 1 from 9 to 11 AM."),
    ("Tell me by TONIGHT. Tickets go tmrw.", "Tell me by Thursday night, December 31. Tickets go Friday, January 1."),
    ("Tomorrow morning is fine, yesterday wasn't.", "Friday morning, January 1 is fine, Wednesday, December 30 wasn't."),
    ("Today's list, and tomorrow\u2019s exam...today?", "Thursday, December 31's list, and Friday, January 1\u2019s exam...Thursday, December 31?"),
    ("Order at shop.example/today, today.example or a.example/ends-today", "Order at shop.example/today, today.example or a.example/ends-today"),
])
def test_words_like_tomorrow_become_dates(text, expected):
    email = dated(text, subject=text)
    assert email["body"] == email["snippet"] == email["subject"] == expected


@pytest.mark.parametrize(("day", "text", "expected"), [
    (31, "The portal is offline next week. Next week's hours change.",
     "The portal is offline the week of January 4. The week of January 4's hours change."),
    (31, "We met last week. The letter comes later this week.", "We met the week of December 21. The letter comes later the week of December 28."),
    (20, "A carpenter comes next week.", "A carpenter comes the week of December 21."),  # sent on a Sunday
    (31, "Photos by Tuesday, please.", "Photos by Tuesday, January 5, please."),
    (31, "Before Friday morning, or until SUNDAY at 5 PM", "Before Friday morning, January 1, or until Sunday, January 3 at 5 PM"),
    (31, "The site was down, so you have until Monday.", "The site was down, so you have until Monday, January 4."),
    (31, "Rent is due Friday. Grades are due on Monday.", "Rent is due Friday, January 1. Grades are due on Monday, January 4."),
    (31, "Moved to next Thursday, not this Sunday", "Moved to Thursday, January 7, not Sunday, January 3"),
    (31, "The book is due in 5 days. Your trial ends in 1 day.", "The book is due on Tuesday, January 5. Your trial ends on Friday, January 1."),
])
def test_other_words_that_mean_one_date_become_it(day, text, expected):
    assert dated(text, day=day)["body"] == expected


@pytest.mark.parametrize(("day", "text"), [
    (31, "I'll pick you up on Friday. It came in on Monday."),  # the first can be weeks away, and the second is over
    (14, "I've put you down for next Tuesday."),  # on a Monday: tomorrow, or a week later?
    (20, "See you next Monday. What's on this week? We met last week."),  # on a Sunday: which week?
    (31, "This Monday we met. Come by Thursday."),  # it is Thursday
    (31, "You had until Friday to sign. The report was due Monday."),
    (31, "It's due by Friday, February 5, or by Friday (Feb 5), by Friday the 5th, by Friday 5 February, by Friday morning, Feb 5."),
    (31, "Reply by Friday of the first week, by Friday next to the desk, or by Friday every month."),
    (31, "It takes the next week, the last week of June, or next week or two. This weekend is free."),
    (31, "It arrived in 5 days. Your domain expires in 365 days. This offer ends in 99999999999 days."),
])
def test_words_that_can_mean_several_days_stay(day, text):
    assert dated(text, day=day)["body"] == text


@pytest.mark.parametrize(("text", "expected"), [
    ("The form is due on January 5.", "The form is due on Tuesday, January 5."),
    ("Lakeshore (Jan 5), Westbrook (JAN. 15th)", "Lakeshore (Tuesday, Jan 5), Westbrook (Friday, JAN. 15th)"),
    ("A ski trip from January 16 to 18", "A ski trip from Saturday, January 16 to 18"),
    ("Sent December 22, due March 20 at 5 PM", "Sent Tuesday, December 22, due Saturday, March 20 at 5 PM"),
    ("It ends on June 30, 2028. We met on May 2 2025.", "It ends on Friday, June 30, 2028. We met on Friday, May 2 2025."),
    ("Money, January 5", "Money, Tuesday, January 5"),
    ("By Friday or January 5", "By Friday, January 1 or Tuesday, January 5"),
])
def test_a_date_gets_its_weekday(text, expected):
    assert dated(text)["body"] == expected


@pytest.mark.parametrize("text", [
    "See you Saturday, January 9, Tue, Jan 5, Friday evening, January 1, or Friday (January 8).",
    "January 9 (Saturday), January 9, a Saturday, or January 5, 2028 (Wednesday). Founded on January 5, 1865.",
    "The lease starts on August 1. It began on October 3.",  # which year?
    "Pay by 1/8, on the 5th, on February 30, or in January 2027.",
    "You may 2 times, or march 5 miles. Room Jan 5:30, 5 January 10 AM",
    "shop.example/January 5, Market 12, Mark 5, Junction 9, Decide 3",
])
def test_a_date_stays_with_its_weekday_or_without_a_sure_year(text):
    assert dated(text)["body"] == text


@pytest.mark.parametrize("older", [
    "On Tue, Dec 22, 2026 at 9:00 AM Maya Lin <maya@univ.example> wrote:\n> Is tomorrow OK?",
    "> Is tomorrow OK?",
    "From: Maya Lin\nSent: Tuesday, December 22, 2026 9:00 AM\nTo: Alex\n\nIs tomorrow OK?",
    "-----Original Message-----\nIs tomorrow OK?",
    "---------- Forwarded message ---------\nFrom: Maya Lin\nDate: Tue, Dec 22, 2026\n\nIs tomorrow OK?",
    "Begin forwarded message:\n\nIs tomorrow OK?",
])
def test_in_an_older_email_tomorrow_was_another_day(older):
    assert dated(f"See you today.\n\n{older}")["body"] == f"See you Thursday, December 31.\n\n{older}"


def test_in_a_preview_the_older_email_is_on_the_same_line():
    text = "Yes, today. On Tue, Dec 22, 2026 Maya Lin wrote: Is tomorrow OK?"
    assert dated(text)["snippet"] == text.replace("Yes, today", "Yes, Thursday, December 31")


@pytest.mark.parametrize("subject", ["Re: Lunch tomorrow?", "RE: Lunch tomorrow?", "Fwd: Lunch tomorrow?", "FW: Lunch tomorrow?"])
def test_the_subject_of_a_reply_is_from_an_older_email(subject):
    assert dated(subject=subject)["subject"] == subject


def test_the_day_of_an_email_is_the_users_day():
    assert dated("It's today.", hours=-5)["body"] == "It's Thursday, December 31."
    assert dated("It's today.", hours=2)["body"] == "It's Friday, January 1."


# ── Space ─────────────────────────────────────────────────────────────────────


def test_five_long_emails_share_the_space_and_keep_their_answers():
    texts = fit(*(long_email(name) for name in "abcde"))
    assert sum(map(len, texts)) <= evidence.EVIDENCE_CHARS
    assert len(texts[0]) <= evidence.BEST_EMAIL_CHARS
    assert all(f"{ANSWER} Sent by {name}." in text for name, text in zip("abcde", texts))


def test_short_emails_stay_whole_and_leave_their_space_to_the_next():
    short = "\n\n".join(["Hi Alex,", "See you at noon.", "-- \nMaya"])
    texts = fit(short, short.replace("noon", "six"), long_email("c"))
    assert texts[:2] == [short, short.replace("noon", "six")]
    assert len(texts[2]) > evidence.EVIDENCE_CHARS / 2


# ── Quotes ────────────────────────────────────────────────────────────────────

FIRST = "Hi Denise,\n\nThe pipe under my kitchen sink has been leaking since Sunday, and the floor is wet."
REPLY = """Marcus can come on Friday.

On Tue, Dec 1, 2026 at 9:00 AM Alex Rivera <alex@example.com> wrote:

> Hi Denise,
>
> The pipe under my kitchen sink has been leaking
> since Sunday, and the floor is wet."""


def test_a_quote_of_an_email_already_included_is_dropped():
    [_, text] = fit(FIRST, REPLY)
    assert "Marcus can come on Friday." in text and "leaking" not in text


def test_a_quote_is_kept_when_the_email_it_repeats_is_not_included():
    [_, text] = fit("Something else.", REPLY)
    assert "leaking" in text and "Alex Rivera <alex@example.com> wrote:" in text


def test_a_short_quote_is_kept_because_it_can_match_by_accident():
    [_, text] = fit("Yes, the lab is open.", "Great!\n\nOn Tue, Maya <m@example.com> wrote:\n\n> Yes")
    assert text.endswith("> Yes")
