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


def dated(body: str = "", subject: str = "", hours: int = 0) -> dict:
    """An email that came at 11 PM on Thursday, December 31, for a user who is `hours` from UTC."""
    email = {"message_timestamp": datetime(2026, 12, 31, 23), "body": body, "subject": subject, "snippet": body}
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
