"""The rules that read a reply: they notice the mistake, and let right replies pass, also the odd ones."""

import json
from datetime import date

import pytest
from evals import harness
from evals.reply_rules import called_open, other_days, wrong_weekdays

NOW = date(2026, 12, 25)
WIFI = {"answered": ["wifi", "password"], "sent": ["wifi", "password"], "others": ["$30", "student id"]}


@pytest.mark.parametrize(("text", "reason"), [
    ("Hand in the quiz on Thursday, January 8.", '"Thursday, January 8" is a Friday'),
    ("- **Thursday, January 8:** Hand in the quiz", '"Thursday, January 8" is a Friday'),
    ("Thu Jan 8", '"Thu Jan 8" is a Friday'), ("Thu., Jan. 8", '"Thu., Jan. 8" is a Friday'), ("Thurs 8 Jan", '"Thurs 8 Jan" is a Friday'),
    ("Thursday, the 8th of January", '"Thursday, the 8th of January" is a Friday'), ("Thursday (January 8)", '"Thursday (January 8" is a Friday'),
    ("January 8 (Thursday)", '"January 8 (Thursday" is a Friday'), ("January 8 is a Thursday", '"January 8 is a Thursday" is a Friday'),
    ("Thursday morning, January 8", '"Thursday morning, January 8" is a Friday'), ("Thursday at 10 AM, January 8", '"Thursday at 10 AM, January 8" is a Friday'),
    ("Thursday 2027-01-08", '"Thursday 2027-01-08" is a Friday'), ("Friday, January 8, 2026", '"Friday, January 8, 2026" is a Thursday'),
    ("Saturday and Sunday, January 8 and 9", '"Saturday and Sunday, January 8" is a Friday'),
    ("Thursday, November 27", '"Thursday, November 27" is a Friday'),  # the last one, not the next
])
def test_a_wrong_weekday_is_named_with_the_right_one(text, reason):
    assert wrong_weekdays(text, NOW) == [reason]


@pytest.mark.parametrize("text", [
    "Friday, January 8", "Fri Jan 8", "8 January (Friday)", "Friday, January 8, 2027", "Thursday, January 8, 2026",
    "It's on Thursday.", "See you on Thursday! January 8 is the deadline.", "It moved to Tuesday. The January 8 one stays.",
    "Wednesday, before the January 8 deadline", "Friday to Sunday, January 8 to 10", "Thursday and Friday, January 7 and 8", "Friday to Monday, December 21",
    "Thursday at 8", "Monday: January 8 emails", "May 5 or Sunday", "Thursday, February 30", "Sat down on January 8", "",
])
def test_a_right_or_unclear_day_never_fails(text):
    assert wrong_weekdays(text, NOW) == []


def test_only_some_days_of_a_month_can_be_right():
    only = ["2027-01-15", "2027-01-16", "2027-01-18"]
    for right in ("January 16 to 18", "Jan 16–18", "16 to 18 January", "from Saturday, January 16 to Monday, January 18", "noon on Friday, January 15", "December 17", "no date"):
        assert other_days(right, only, NOW) == [], right
    for wrong, day in (("January 15 to 17", 17), ("Jan 15–17", 17), ("**January 9** to 10", 9), ("January 16 until Sunday 17", 17), ("the 17th of January", 17)):
        assert f"January {day}" in other_days(wrong, only, NOW), wrong


@pytest.mark.parametrize("text", [
    "He asked for the wifi password. You never answered.", "You haven't replied about the wifi yet.", "The wifi question is unanswered.",
    "He still wants $30 and the wifi password.", "He's still waiting for the password.", "The wifi password is still missing.",
    "You haven't sent him the wifi password.", "**The wifi password.** He asked for it. I can't see a reply to that one.",
])
def test_calling_something_open_that_is_done_is_noticed(text):
    assert called_open(text, **WIFI)


@pytest.mark.parametrize("text", [
    "He still wants $30. You already sent him the wifi password.", "You answered his wifi question, but you haven't replied about the $30.",
    "Nothing is missing: you sent the wifi password.", "He asked for $30. There's no reply from you to that. He also asked for the wifi, which you answered.",
    "He still wants you to pay $30, and you've answered the wifi question.", "He asked for the wifi password.", "You never answered.",
])
def test_what_is_really_open_can_be_called_open(text):
    assert not called_open(text, **WIFI)


def test_on_the_saved_replies_only_real_mistakes_fail():
    """Each of these was read by hand. December 28 is a Monday, and January 16 a Saturday."""
    found, about_done = set(), set()
    rules = {q["id"]: q for q in harness._load_lines("everyday.jsonl")}

    def look(name: str, part) -> None:
        if isinstance(part, dict):
            if (q := rules.get(part.get("id"))) and "text" in part:
                if other_days(part["text"], q.get("only_days", []), NOW) or called_open(part["text"], **q.get("done", {})):
                    about_done.add((name, q["id"]))
            if isinstance(part.get("text"), str):
                found.update((name, part.get("id"), why) for why in wrong_weekdays(part["text"], NOW))
            for value in part.values():
                look(name, value)
        elif isinstance(part, list):
            for value in part:
                look(name, value)

    for path in sorted((harness.EVALS_DIR / "results").glob("2026-*.json")):
        look(path.stem, json.loads(path.read_text(encoding="utf-8")))
    assert found == {
        ("2026-12-25-everyday-start", "ski-weekend", '"Friday, January 16" is a Saturday'),
        ("2026-12-26-one-chat", "overview-week", '"Sunday, Dec 28" is a Monday'),
        ("2026-12-26-six-messages", "january-deadlines", '"Thursday, January 8" is a Friday'),
    }
    # The weekend is until January 18, the photos were answered, and so was the wifi password.
    assert about_done == {("2026-12-26-six-messages", "ski-weekend"), ("2026-12-26-six-messages", "promised-omar"), ("2026-12-26-one-chat-dev", "marcus")}
