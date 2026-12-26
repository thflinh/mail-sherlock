"""Reading the [1] marks in a reply, and finding the sentence that backs each one."""

import asyncio

import pytest
from citations import fill_gaps, matching_quote, read_marks


EMAILS = [("Priya", "Final round"), ("Bluefin", "Your\n offer"), ("Marcus", "")]  # who wrote them, and their subjects


def read(*chunks: str, emails: list[tuple[str, str]] | None = None) -> list:
    async def stream():
        for chunk in chunks:
            yield chunk

    async def pieces():
        marked = read_marks(stream())
        return [piece async for piece in (marked if emails is None else fill_gaps(marked, emails))]

    return asyncio.run(pieces())


def test_marks_leave_the_text_and_say_what_they_are_for():
    assert read("It cost $5 [1]. It ships Friday [2][3].") == [
        "It cost $5", (1, "It cost $5"), ". It ships Friday", (2, ". It ships Friday"), (3, ". It ships Friday"), "."]
    assert read("Both [1, 2]") == ["Both", (1, "Both"), (2, "Both")]


@pytest.mark.parametrize("reply", ["It cost $5 [1]. It ships Friday [2, 13]. Done.", "[1] first", "a [b] c [", "x [2026] y", "a \n\n b "])
def test_splitting_the_stream_anywhere_changes_nothing(reply):
    def summary(pieces):
        return "".join(p for p in pieces if isinstance(p, str)), [p for p in pieces if not isinstance(p, str)]

    whole = summary(read(reply))
    assert summary(read(*reply)) == whole
    assert all(summary(read(reply[:i], reply[i:])) == whole for i in range(len(reply)))


def test_ordinary_brackets_stay():
    assert "".join(read("a [b] c [", "x [2026]")) == "a [b] c [x [2026]"
    assert "".join(read("It ends with [")) == "It ends with ["


@pytest.mark.parametrize("reply, shown", [
    ("I couldn't find that. Email [1] confirms the interview.", "I couldn't find that. Email from Priya confirms the interview."),
    ("The offer in [2] covers salary, and the stipend in [1] doesn't.",
     "The offer in the email from Bluefin covers salary, and the stipend in the email from Priya doesn't."),
    ("The terms in [1][2] say so.", "The terms in the email from Priya say so."),
    # In a list, all emails can have the same sender.
    ("They sent you three emails: [1], [2], and [3]. [2] is the newest, and [1] already said it.",
     'They sent you three emails: "Final round", "Your offer", and the email from Marcus. "Your offer" is the newest, and "Final round" already said it.'),
    ("Two emails fit: [1] and [2]", 'Two emails fit: "Final round" and "Your offer"'),
    ("Only one of them, [1], is from today.", 'Only one of them, "Final round", is from today.'),
    ("[2] has the salary.", '"Your offer" has the salary.'),
])
def test_a_number_used_as_a_word_becomes_the_sender_or_the_subject(reply, shown):
    for pieces in (read(reply, emails=EMAILS), read(*reply, emails=EMAILS)):
        assert "".join(p for p in pieces if isinstance(p, str)) == shown
        assert [p for p in pieces if not isinstance(p, str)] == [p for p in read(reply) if not isinstance(p, str)]


@pytest.mark.parametrize("reply", [
    "AutoPay is on [1]. It's what you're proud of [1].", "The city you live in [1]. Yes [2] and no.", "It came in [1]",
    "The parking email [1] says so.", "Pixelbay sent 3 emails [1][2].", "Email [9] says so.", "Check in [1], then rest.",
    "It ships Friday, [2] and arrives Monday.", "It starts at 9 a.m. [1] and ends at noon.", "You'll meet Dr. [1] on Monday.",
    "Three emails: [1][2]\n- One", "It cost $5. [1] It ships Friday. [2]", "Boots and socks [1]."])
def test_a_sentence_that_is_whole_without_its_number_stays(reply):
    assert read(reply, emails=EMAILS) == read(reply)


def test_the_quote_is_the_sentence_closest_to_the_claim():
    body = "Hi Alex,\n\nThanks for your order. The boots cost $89.99.\n- Socks: $24.99\nOrder total: $134.98\n\nLumen"
    assert matching_quote("Your total was $134.98", body) == "Order total: $134.98"
    assert matching_quote("The boots were $89.99", body) == "The boots cost $89.99."
    assert matching_quote("The boots in your order were $89.99", body) == "The boots cost $89.99."  # not every line about it
    assert matching_quote("Boots and socks:\n- Socks were $24.99", body) == "- Socks: $24.99"
    assert matching_quote("Boots at $89.99, for an order total of $134.98", body) == (
        "The boots cost $89.99. … Order total: $134.98")
    assert matching_quote("A cleaning with Dr. Patel", "It's Alex. A cleaning with Dr. Patel is due.") == (
        "A cleaning with Dr. Patel is due.")
    assert matching_quote("See you soon", body) == ""
    assert matching_quote("Anything", "") == ""


def test_a_sentence_wrapped_by_the_mail_program_is_quoted_whole():
    body = "The plumber will come on Friday between nine and eleven in the\nmorning, so please make sure someone is at home to let them in.\nThanks"
    assert matching_quote("Someone must be home on Friday morning", body) == (
        "The plumber will come on Friday between nine and eleven in the morning, so please make sure someone is at home to let them in.")
