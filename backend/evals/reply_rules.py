"""Rules that read the text of a reply. When it isn't clear what a sentence means, it passes.

wrong_weekdays   for all chat tests with written replies: a weekday next to a date has to be the right one, so "Thursday,
                 January 8" fails. A weekday alone never does, and neither does "Wednesday, before the January 14 deadline"
other_days       for a question that names the only days a reply may give in some month
called_open      for a question about something that the user has already answered or sent
"""

from __future__ import annotations

import contextlib
import re
from datetime import date

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAY = r"\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|(?:mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)\b\.?)"
_MONTH = (r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
          r"|nov(?:ember)?|dec(?:ember)?)\b\.?")
_NUMBER = r"\d{1,2}(?:st|nd|rd|th)?\b(?!:\d|\s?[ap]\.?m\b)"
_DATE = (rf"(?:(?P<month>{_MONTH})\s+(?P<day>{_NUMBER})|(?:the\s+)?(?P<day_first>{_NUMBER})\s+(?:of\s+)?(?P<month_after>{_MONTH}))"
         r"(?:,?\s+(?P<year>20\d\d)\b)?|\b(?P<iso>20\d\d-\d\d-\d\d)\b")
_RANGE_END = re.compile(rf"\s*(?:-|–|to|through|until|and)\s*(?:{_DAY},?\s+)?(?P<end>{_NUMBER})", re.IGNORECASE)
_CLOCK = r"(?:at\s+)?(?:morning|afternoon|evening|night|noon|midnight|\d{1,2}(?::\d\d)?\s?[ap]\.?m\b\.?)"
# "Friday to Sunday, January 8 to 10": which day is which isn't clear, so one of them has to fit.
_TO = r"\s*(?:,|&|/|-|–|and|or|to|through|until)\s*"
_WEEKDAY_FIRST = re.compile(rf"(?P<weekdays>{_DAY}(?:{_TO}{_DAY})*)(?:,?\s+{_CLOCK})?,?\s+(?:\(|which\s+(?:is|was)\s+|the\s+)?(?:{_DATE})", re.IGNORECASE)
_ANY_DATE = re.compile(_DATE, re.IGNORECASE)
_DATE_FIRST = re.compile(rf"(?:{_DATE})(?:\s*\(|,?\s+(?:which\s+)?(?:is|was|falls\s+on)\s+a\s+|,\s+a\s+)(?P<weekdays>{_DAY})", re.IGNORECASE)


def _date(found: re.Match, now: date) -> date | None:
    """Without a year, it is the one closest to now."""
    if found["iso"]:
        years, month, day = [int(found["iso"][:4])], int(found["iso"][5:7]), int(found["iso"][8:])
    else:
        month = _MONTHS.index((found["month"] or found["month_after"])[:3].lower()) + 1
        day = int(re.match(r"\d+", found["day"] or found["day_first"])[0])
        years = [int(found["year"])] if found["year"] else [now.year - 1, now.year, now.year + 1]
    possible = []
    for year in years:
        try:
            possible.append(date(year, month, day))
        except ValueError:
            continue  # there is no such day
    return min(possible, key=lambda d: abs(d - now), default=None)


def wrong_weekdays(text: str, now: date) -> list[str]:
    """What is wrong, like '"Thursday, January 8" is a Friday'."""
    wrong = {}
    for pattern in (_WEEKDAY_FIRST, _DATE_FIRST):
        for found in pattern.finditer(text.replace("*", "")):
            day = _date(found, now)
            named = {d[:3].lower() for d in re.findall(_DAY, found["weekdays"], re.IGNORECASE)}
            if day and _DAYS[day.weekday()][:3].lower() not in named:
                wrong[f'"{" ".join(found[0].split())}" is a {_DAYS[day.weekday()]}'] = None
    return list(wrong)


def other_days(text: str, only: list[str], now: date) -> list[str]:
    """The days in the text that aren't one of `only`, but in the same month, like "January 17". The end of "January 15 to 17" counts too."""
    allowed = {date.fromisoformat(d) for d in only}
    named, text = [], text.replace("*", "")
    for found in _ANY_DATE.finditer(text):
        day = _date(found, now)
        if day and (end := _RANGE_END.match(text, found.end())):
            with contextlib.suppress(ValueError):
                named.append(day.replace(day=int(re.match(r"\d+", end["end"])[0])))
        named.append(day)
    return sorted({f"{d:%B} {d.day}" for d in named if d and d not in allowed and (d.year, d.month) in {(a.year, a.month) for a in allowed}})


# ── What the user has done already ────────────────────────────────────────────

_PART_RE = re.compile(r"(?<=[.!?:;])\s+|,?\s+(?:but|although|while|whereas)\s+")
_NO_ANSWER_RE = re.compile(r"\bno (?:reply|answer|response)\b|\bunanswered\b"
                           r"|(?:n['’]t|\bnot|\bnever)(?:\s+\w+){0,3}?\s+(?:repl(?:y|ied)|answer(?:ed)?|respond(?:ed)?|response)\b")
_STILL_WANTS_RE = re.compile(r"\bstill (?:wants?|needs?|asks? for|asking for|waits? for|waiting for|waiting on)\b")
_MISSING_RE = re.compile(r"\b(?:missing|outstanding|still open)\b|(?:n['’]t|\bnot|\bnever) (?:sent|given|got|gotten|received)\b")


def _topics(part: str, done: list[str], others: list[str]) -> list[bool]:
    """The things that a part of the text is about, in their order. True for what is done."""
    found = [(part.index(w), w in done) for w in (*done, *others) if w in part]
    return [is_done for _, is_done in sorted(found)]


def called_open(text: str, answered: list[str] = (), sent: list[str] = (), others: list[str] = ()) -> bool:
    """Does the reply say that the user didn't answer about one of `answered`, or that one of `sent` is missing?

    `others` are the words for what really is open. "I found no reply to that" is about what was named last before it.
    """
    for line in text.casefold().replace("*", "").splitlines():
        before: list[bool] = []
        for part in _PART_RE.split(line):
            topics = _topics(part, answered, others)
            if _NO_ANSWER_RE.search(part) and (any(topics) if topics else before[-1:] == [True]):
                return True
            before += topics
            if found := _STILL_WANTS_RE.search(part):
                wanted = part[found.end():]
                also = any(re.search(rf"\b(?:and|or) (?:also )?(?:the |your )?{re.escape(w)}", wanted) for w in sent)
                if also or _topics(wanted, sent, others)[:1] == [True]:
                    return True
            if _MISSING_RE.search(part) and any(w in part for w in sent) and not re.search(r"\bno(?:t|thing)\b[^.]*\b(?:missing|outstanding|open)\b", part):
                return True
    return False
