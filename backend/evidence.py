"""The email text a reply is written from: a few emails, best first, within a fixed size."""

import re
from datetime import UTC, timedelta, timezone

from chunk_index import merged_chunk_body_for_query
from email_parser import mark_sections
from passage_select import body_for_llm

EVIDENCE_EMAILS = 5
EVIDENCE_CHARS = 12_000  # about 3,000 tokens
BEST_EMAIL_CHARS = 5_200  # the best email can't use more, so there is always room for the others
_DAY_WORDS = {"yesterday": -1, "today": 0, "tonight": 0, "tomorrow": 1, "tmrw": 1}
# Not in a web address, like "shop.example/ends-today".
_DAY_WORD_RE = re.compile(rf"(?<![\w/@=])(?<!\w-)({'|'.join(_DAY_WORDS)})( morning| afternoon| evening| night)?(?![\w/@=]|[.-]\w)",
                          re.IGNORECASE)
# Where an older email starts: a quote, or one that was forwarded.
_OLDER_RE = re.compile(r"^\s*>|\bwrote:|-{2,} ?(?:original|forwarded) message|^begin forwarded message:|^From:.*\n(?:.*\n){0,2}Sent:",
                       re.IGNORECASE | re.MULTILINE)
_REPLY_SUBJECT_RE = re.compile(r"\s*(?:re|fwd?)\s*:", re.IGNORECASE)


def with_dates(email: dict, user_time: timezone) -> dict:
    """The email for a prompt, with dates in place of words like "tomorrow".

    Claude often counts those from now, not from the day of the email. In an older email, quoted or forwarded,
    they mean yet another day, so there they stay.
    """
    sent = email["message_timestamp"].replace(tzinfo=UTC).astimezone(user_time)

    def as_date(match: re.Match) -> str:
        word, part = match[1].lower(), match[2] or ""
        day = sent + timedelta(days=_DAY_WORDS[word])
        return f"{day:%A}{' night' if word == 'tonight' else part.lower()}, {day:%B} {day.day}"

    dated = dict(email)
    for field in ("subject", "snippet", "body"):
        text = email.get(field) or ""
        if field == "subject" and _REPLY_SUBJECT_RE.match(text):
            continue
        older = _OLDER_RE.search(text)
        end = older.start() if older else len(text)
        dated[field] = _DAY_WORD_RE.sub(as_date, text[:end]) + text[end:]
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
