"""Rank a user's emails for a query, by their chunks.

Each chunk gets two scores. Meaning: how close its vector is to the query's, which finds emails that
say it in other words. Keywords: BM25, which finds what vectors blur, such as order numbers and
names. An email ranks by its best chunk.
"""

from __future__ import annotations

import math
import re

import numpy as np

from embeddings import vectors_from_bytes

# Against meaning at 1. It looks high because keyword scores are low: the best email gets about 0.1
# for a typical question and 0.6 for an order number. Tuned on the dev questions, where anything
# from 2 to 5 does about as well.
KEYWORD_WEIGHT = 3
# BM25's usual settings: how fast repeating a word stops helping, and how much long chunks are marked down.
_K1, _B = 1.5, 0.75

_WORD_RE = re.compile(r"[^\W_]+(?:[-._@][^\W_]+)*")  # letters and digits of any language
_SEPARATOR_RE = re.compile(r"[-._@]")
_STOP_WORDS = frozenset(
    "a an and any are as at be been but by can could did do does for from get had has have how i if in into is it "
    "its me my of on or our should so some something than that the their them then there these they this those to "
    "up us was we were what when where which who whom why will with would you your".split()
)


def words(text: str) -> list[str]:
    """Words to match on. "LO-58213" gives itself and its parts, so "58213" finds it too."""
    whole = _WORD_RE.findall(text.lower())
    return whole + [part for word in whole if not word.isalnum() for part in _SEPARATOR_RE.split(word)]


def query_words(query: str) -> list[str]:
    """The words worth looking for. A single letter is what's left of "what's" or "I'm"."""
    return [w for w in dict.fromkeys(words(query)) if w not in _STOP_WORDS and (len(w) > 1 or w.isdigit())]


def keyword_scores(query: str, texts: list[str]) -> np.ndarray:
    """BM25 of each text, as a share of the most this query could score.

    Dividing by the best text instead would give full marks to a text that shares one common word
    with the query, when nothing better exists.
    """
    docs = [words(t) for t in texts]
    lengths = np.array([len(d) for d in docs], dtype=np.float32)
    length_penalty = _K1 * (1 - _B + _B * lengths / (lengths.mean() or 1))
    scores, most = np.zeros(len(docs), dtype=np.float32), 0.0
    for word in query_words(query):
        counts = np.array([d.count(word) for d in docs], dtype=np.float32)
        found = np.count_nonzero(counts)
        rarity = math.log(1 + (len(docs) - found + 0.5) / (found + 0.5))
        scores += rarity * counts / (counts + length_penalty)
        most += rarity
    return scores / (most or 1)


def rank_emails(query: str, query_vec: np.ndarray, emails: list[dict], chunks: list[dict]) -> list[tuple[float, str]]:
    """For each email, its score (the best email gets 1) and the text of its best chunk.

    An email without chunks isn't indexed yet, or its indexing failed. It is matched by the words in
    its subject and snippet until the next sync.
    """
    chunks_of: dict[str, list[dict]] = {}
    for chunk in chunks:
        chunks_of.setdefault(chunk["email_id"], []).append(chunk)
    rows = [(i, chunk) for i, e in enumerate(emails)
            for chunk in chunks_of.get(e["id"]) or [{"text": e.get("snippet") or ""}]]

    keywords = keyword_scores(query, [
        f"{emails[i].get('subject') or ''} {emails[i].get('sender') or ''} {chunk['text']}" for i, chunk in rows])
    # Stretched to 0-1, because every model puts its similarities in a different range.
    meaning = np.zeros(len(rows), dtype=np.float32)
    indexed = [r for r, (_, chunk) in enumerate(rows) if "embedding" in chunk]
    if indexed:
        similarity = vectors_from_bytes([rows[r][1]["embedding"] for r in indexed]) @ query_vec
        meaning[indexed] = (similarity - similarity.min()) / (np.ptp(similarity) or 1)

    scores = meaning + KEYWORD_WEIGHT * keywords
    scores /= scores.max() or 1
    best: list[tuple[float, str]] = [(-1.0, "")] * len(emails)
    for (i, chunk), score in zip(rows, scores.tolist()):
        best[i] = max(best[i], (score, chunk["text"]), key=lambda pair: pair[0])
    return best
