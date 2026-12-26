"""The email text a reply is written from: a few emails, best first, within a fixed size."""

import re
from datetime import UTC, datetime, timedelta, timezone

from chunk_index import merged_chunk_body_for_query
from email_parser import mark_sections
from passage_select import body_for_llm

EVIDENCE_EMAILS = 5
EVIDENCE_CHARS = 12_000  # about 3,000 tokens
BEST_EMAIL_CHARS = 5_200  # the best email can't use more, so there is always room for the others
_DAY_WORDS = {"yesterday": -1, "today": 0, "tonight": 0, "tomorrow": 1, "tmrw": 1}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WEEKS = {"last": -7, "this": 0, "next": 7}
_PART = "morning|afternoon|evening|night"
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?"
          r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b")
_WEEKDAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\b"
# Words that mean a day counted from the day of the email. "On Friday" isn't here: it can be weeks away, or over.
_WHEN_RE = re.compile(rf"""
    (?<![\w/@=])(?<!\w-)  # not in a web address, like "shop.example/ends-today"
    (?: (?P<word>{'|'.join(_DAY_WORDS)}) (?P<word_part>\ (?:{_PART}))?
      | (?P<lead>by|before|until|due(?:\ on)?|this|next)\s(?P<weekday>{'|'.join(_WEEKDAYS)}) (?P<part>\ (?:{_PART}))?+
        (?![,\s(]*(?:the\ )?(?:{_MONTH}|\d+(?:st|nd|rd|th|[/.]\d|\ {_MONTH})))  # "by Friday, February 5" has its date
        (?!\s(?:of|next|after|before|following|every|each)\b)
      | (?<!the\ )(?P<week>last|this|next)\sweek (?!\s(?:of|or)\b)
      | (?P<verb>due|expires?|ends?|starts?|renews?)\sin\s(?P<days>\d{{1,2}})\sdays?
      | (?P<has_weekday>{_WEEKDAY}\.?(?:\ (?:{_PART}))?[,\s(]+)?(?<!\d\s)(?<!\d(?:st|nd|rd|th)\s)
        (?P<month>{_MONTH})\.?\s(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s(?P<year>(?:19|20)\d\d))?+
        (?!:\d|,?\s\d{{4}}\b|,?\s\(?(?:an?\s)?{_WEEKDAY}) )
    (?![\w/@=]|[.-]\w)""", re.IGNORECASE | re.VERBOSE)
_OVER_RE = re.compile(r"\b(?:was|were|had)\b[^,.!?\n]*$", re.IGNORECASE)  # "you had until Friday"
# Where an older email starts: a quote, or one that was forwarded.
_OLDER_RE = re.compile(r"^\s*>|\bwrote:|-{2,} ?(?:original|forwarded) message|^begin forwarded message:|^From:.*\n(?:.*\n){0,2}Sent:",
                       re.IGNORECASE | re.MULTILINE)
_REPLY_SUBJECT_RE = re.compile(r"\s*(?:re|fwd?)\s*:", re.IGNORECASE)


def with_dates(email: dict, user_time: timezone) -> dict:
    """The email for a prompt, with dates in place of words like "tomorrow", "next week", and "by Tuesday",
    and with the weekday of dates like "January 5".

    Claude often counts those from now, not from the day of the email. They stay where they can mean more than
    one day, and in an older email, quoted or forwarded, where they mean yet another day.
    """
    sent = email["message_timestamp"].replace(tzinfo=UTC).astimezone(user_time)
    today = sent.weekday()

    def date(days: int, part: str = "") -> str:
        day = sent + timedelta(days=days)
        return f"{day:%A}{part.lower()}, {day:%B} {day.day}"

    def with_weekday(match: re.Match) -> str:
        """Without a year, only a day from the last month to the next four can't be of another year."""
        for year in [int(match["year"])] if match["year"] else (sent.year - 1, sent.year, sent.year + 1):
            try:
                day = datetime(year, _MONTHS.index(match["month"][:3].lower()) + 1, int(match["day"]))
            except ValueError:  # February 30
                continue
            if match["year"] or -31 <= (day.date() - sent.date()).days <= 120:
                return f"{day:%A}, {match[0]}"
        return match[0]

    def as_date(match: re.Match) -> str:
        if word := (match["word"] or "").lower():
            return date(_DAY_WORDS[word], " night" if word == "tonight" else match["word_part"] or "")
        if match["month"]:
            return match[0] if match["has_weekday"] or match["month"] in ("may", "march") else with_weekday(match)
        if match["days"]:
            return f"{match['verb']} on {date(int(match['days']))}"
        lead = (match["lead"] or match["week"]).lower()
        if today == 6 and ((lead == "next" and match["weekday"]) or lead in ("this", "last")):
            return match[0]  # on a Sunday, some people have already started the new week
        if match["week"]:
            monday = sent + timedelta(days=_WEEKS[lead] - today)
            return f"{'The' if match[0][0].isupper() else 'the'} week of {monday:%B} {monday.day}"
        days = (_WEEKDAYS.index(match["weekday"].lower()) - today) % 7 or 7
        new_week = today + days > 6
        if lead in ("this", "next"):  # on a Monday, "next Tuesday" can be tomorrow or a week later
            return date(days, match["part"] or "") if new_week == (lead == "next") else match[0]
        if days == 7 or _OVER_RE.search(match.string, 0, match.start()):
            return match[0]
        return f"{match['lead']} {date(days, match['part'] or '')}"

    dated = dict(email)
    for field in ("subject", "snippet", "body"):
        text = email.get(field) or ""
        if field == "subject" and _REPLY_SUBJECT_RE.match(text):
            continue
        older = _OLDER_RE.search(text)
        end = older.start() if older else len(text)
        dated[field] = _WHEN_RE.sub(as_date, text[:end]) + text[end:]
    return dated


def squeeze(text: str) -> str:
    """The words alone: no `>` marks, and no line breaks, which mail programs move when they quote."""
    return " ".join(re.sub(r"^[\s>]+", "", text, flags=re.MULTILINE).split())


def without_repeated_quotes(body: str, included: str) -> str:
    """Drop each quoted paragraph that `included` (squeezed text) already has.

    Replies usually quote the whole conversation, so five of them would repeat it five times.
    """
    kept = []
    for section in mark_sections(body):
        text = body[section["start"]:section["end"]]
        if section["type"] != "quote":
            kept.append(text)
            continue
        header = ""
        for paragraph in re.split(r"(?<=wrote:)\n|\n[\s>]*\n", text):
            words = squeeze(paragraph)
            if words.endswith("wrote:"):
                header = f"{paragraph}\n"  # kept only if something under it is
            # A short one, like "Yes", could match by accident.
            elif words and (len(words) < 20 or words not in included):
                kept.append(f"{header}{paragraph}\n\n")
                header = ""
    return "".join(kept).strip()


async def fit_evidence(db, question: str, emails: list[dict]) -> list[dict]:
    """The same emails, best first, with their text cut to fit EVIDENCE_CHARS together.

    An email that fits its share stays whole, and what it doesn't use goes to the ones after it.
    A longer one keeps the parts closest to the question.
    """
    left = EVIDENCE_CHARS
    included = ""
    fitted = []
    for i, email in enumerate(emails):
        share = left // (len(emails) - i) if i else BEST_EMAIL_CHARS
        raw = email.get("body") or email.get("snippet") or ""
        body = without_repeated_quotes(raw, included)
        if len(body) > share:
            body = await merged_chunk_body_for_query(db, email, question, max_chars=share)
            body = without_repeated_quotes(body or body_for_llm(raw, question, max_chars=share), included)
        left -= len(body)
        included += f" {squeeze(body)}"
        fitted.append({**email, "body": body})
    return fitted
