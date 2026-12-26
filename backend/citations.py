"""Sources for a reply: Claude marks each fact with an email's number, like [1], and the app does the rest."""

import re
from typing import AsyncGenerator, AsyncIterable

from retrieval import query_words

_MARK_RE = re.compile(r"\s*\[(\d{1,3}(?:,\s*\d{1,3})*)\]")
_MAYBE_MARK_RE = re.compile(r"\s*(?:\[[\d,\s]*)?$")
_WRAPPED_LINE_RE = re.compile(r"^(.{60,})\n(?=[^\s>*•-])", re.MULTILINE)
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
