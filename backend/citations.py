"""Sources for a reply: Claude marks each fact with an email's number, like [1], and the app does the rest."""

import re
from typing import AsyncGenerator, AsyncIterable

from retrieval import query_words

_MARK_RE = re.compile(r"\s*\[(\d{1,3}(?:,\s*\d{1,3})*)\]")
_MAYBE_MARK_RE = re.compile(r"\s*(?:\[[\d,\s]*)?$")
_WRAPPED_LINE_RE = re.compile(r"^(.{60,})\n(?=[^\s>*•-])", re.MULTILINE)
# "Email [1] says" or "the offer in [1] covers": here the number is a word of the sentence.
_NUMBER_AS_WORD_RE = re.compile(r"(?:(?:^|\n|[^\w\s]\s+)(Email)|\bin)$")
# "Three emails: [1], [2], and [3]. [2] is the newest": here it stands for the whole email. \0 is where the number was.
_NUMBER_AS_EMAIL_RE = re.compile(
    r"\b(?:and|or)\0|:\0(?:[,.;]| [a-z])|,\0[,.;]|(?:^|(?<!\b\w)(?<!\b[A-Z][a-z])[.!?])\0 [a-z]")  # not after "a.m." or "Dr."
_SENTENCE_END_RE = re.compile(r"\n|(?<=[.!?])(?<!\b[A-Z][a-z]\.)\s+")  # not after "Dr."


async def read_marks(chunks: AsyncIterable[str]) -> AsyncGenerator[str | tuple[int, str], None]:
    """Yield the reply's text without its marks, and for each mark: its number and the text it is for.

    A mark can be split between two chunks, so text that could be the start of one waits for the next.
    """
    waiting = said = claim = ""
    async for chunk in chunks:
        waiting += chunk
        while mark := _MARK_RE.search(waiting):
            if text := waiting[:mark.start()]:
                said += text
                yield text
            claim, said = said or claim, ""  # in "[1][2]" both marks are for the same text
            for number in re.findall(r"\d+", mark[1]):
                yield int(number), claim
            waiting = waiting[mark.end():]
        if text := waiting[:_MAYBE_MARK_RE.search(waiting).start()]:
            said += text
            yield text
            waiting = waiting[len(text):]
    if waiting:
        yield waiting


def _missing_words(before: str, after: str, sender: str, subject: str) -> str:
    """What to say instead of a number that was between these texts, or "" if the sentence is whole without it."""
    if (gap := _NUMBER_AS_WORD_RE.search(before)) and re.match(r" [a-z]", after):  # not in "the city you live in [1]."
        return f" from {sender}" if gap[1] else f" the email from {sender}"
    if _NUMBER_AS_EMAIL_RE.search(f"{before}\0{after}"):
        # The subject, because all emails of a list can have the same sender.
        name = f'"{" ".join(subject.split())}"' if subject.strip() else f"the email from {sender}"
        return f" {name}" if before else name
    return ""


async def fill_gaps(
    pieces: AsyncIterable[str | tuple[int, str]], emails: list[tuple[str, str]]
) -> AsyncGenerator[str | tuple[int, str], None]:
    """Name the email where Claude used its number as a word, although it's told not to. Without a word, "Email [1] says" has a gap.

    `emails` has the sender and the subject of each one.
    """
    said, number = "", 0
    async for piece in pieces:
        if isinstance(piece, str):
            if number and (words := _missing_words(said, piece, *emails[number - 1])):
                yield words
            said, number = said + piece, 0
        elif not number and 1 <= piece[0] <= len(emails):
            number = piece[0]
        yield piece
    if number and (words := _missing_words(said, "", *emails[number - 1])):
        yield words


def matching_quote(claim: str, body: str) -> str:
    """The email's own sentences that share the most words with the claim, or "" if none does.

    One claim can use several lines, like a flight and its seat, so each next sentence has to
    add at least two words that the ones before it don't have.
    """
    missing = set(query_words(claim.strip().rpartition("\n")[2]))
    sentences = {s.strip(): set(query_words(s)) for s in _SENTENCE_END_RE.split(_WRAPPED_LINE_RE.sub(r"\1 ", body))}
    chosen: list[str] = []
    while len(chosen) < 3:
        best = max(sentences, key=lambda s: len(missing & sentences[s]))
        if len(missing & sentences[best]) < (2 if chosen else 1):
            break
        chosen.append(best)
        missing -= sentences[best]
    return " … ".join(s for s in sentences if s in chosen)
