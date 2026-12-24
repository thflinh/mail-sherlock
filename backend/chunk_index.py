"""Per-email body chunk store + embedding retrieval for answer/extract (chunk-level RAG).

Chunking is structural: sections (body / quote / signature) -> paragraphs packed together
up to a token budget. A paragraph too big for one chunk is split at lines, then sentences,
then words, and those pieces are packed with a small overlap. Every chunk is an exact
[start, end) span of the canonical body. Its embedding also sees a short context header
(subject, sender, date) so a chunk like "$145" still says what it belongs to.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

import numpy as np
from pymongo.errors import PyMongoError

from email_parser import mark_sections
from embeddings import EMBEDDING_DIM, MODEL_NAME, cosine_similarity, count_tokens, encode, vectors_from_bytes

logger = logging.getLogger(__name__)

EMAIL_CHUNKS = "email_chunks"

CHUNKER_VERSION = "structural-v2"
# Saved on each email once its chunks are. When this changes, the next sync indexes stored mail again.
INDEX_VERSION = f"{MODEL_NAME}/{CHUNKER_VERSION}"
MODEL_MAX_TOKENS = 256  # all-MiniLM-L6-v2 truncates input beyond this
SPECIAL_TOKENS = 2  # [CLS] and [SEP]
TARGET_TOKENS = 160  # content per chunk, before the header
OVERLAP_TOKENS = 24  # repeated across a split inside one paragraph
INSERT_BATCH = 400

_PARAGRAPH_RE = re.compile(r"\n[ \t]*\n")
# Ever finer split points for a paragraph that doesn't fit: lines, sentences, words.
_SPLIT_LEVELS = (re.compile(r"\n"), re.compile(r"(?<=[.!?])\s+"), re.compile(r"\s+"))


def ingest_key_for_email(doc: dict) -> str:
    """Partition chunks the same way emails are scoped in Mongo (session or account)."""
    s = (doc.get("owner_session") or "").strip()
    if s:
        return s
    return (doc.get("accountEmail") or "").strip()


def _pieces(body: str, start: int, end: int, separator: re.Pattern) -> list[tuple[int, int]]:
    """Non-blank spans of body[start:end] between separator matches, trimmed of whitespace."""
    out = []
    pos = start
    for m in [*separator.finditer(body, start, end), None]:
        stop = m.start() if m else end
        s, e = pos, stop
        while s < e and body[s].isspace():
            s += 1
        while e > s and body[e - 1].isspace():
            e -= 1
        if s < e:
            out.append((s, e))
        if m:
            pos = m.end()
    return out


def _hard_split(start: int, end: int, fits) -> list[tuple[int, int]]:
    """Last resort for a single "word" over budget (a long URL): the longest fitting prefixes."""
    out = []
    while start < end:
        lo, hi = start + 1, end
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fits(start, mid):
                lo = mid
            else:
                hi = mid - 1
        out.append((start, lo))
        start = lo
    return out


def _units(body: str, start: int, end: int, level: int, fits) -> list[tuple[int, int]]:
    """Split a span at the finest level needed so every piece fits."""
    if fits(start, end):
        return [(start, end)]
    if level == len(_SPLIT_LEVELS):
        return _hard_split(start, end, fits)
    pieces = _pieces(body, start, end, _SPLIT_LEVELS[level])
    if len(pieces) <= 1:
        return _units(body, start, end, level + 1, fits)
    return [u for s, e in pieces for u in _units(body, s, e, level + 1, fits)]


def _pack_with_overlap(body: str, units: list[tuple[int, int]], fits, count) -> list[tuple[int, int]]:
    """Greedily join consecutive units; each new chunk repeats the previous chunk's last
    units when they total at most OVERLAP_TOKENS, so a sentence split across chunks keeps
    its lead-in."""
    chunks = []
    current: list[tuple[int, int]] = []
    for unit in units:
        if current and fits(current[0][0], unit[1]):
            current.append(unit)
            continue
        if current:
            chunks.append((current[0][0], current[-1][1]))
            keep = len(current)
            while (keep > 1 and count(body[current[keep - 1][0]:current[-1][1]]) <= OVERLAP_TOKENS
                   and fits(current[keep - 1][0], unit[1])):
                keep -= 1
            current = current[keep:]
        current.append(unit)
    if current:
        chunks.append((current[0][0], current[-1][1]))
    return chunks


def split_body(body: str, sections: list[dict], max_tokens: int) -> list[dict]:
    """Chunk spans {start, end, section}; chunks never cross a section boundary."""
    count = count_tokens

    def fits(start: int, end: int) -> bool:
        return count(body[start:end]) <= max_tokens

    chunks: list[dict] = []
    for section in sections:
        spans: list[tuple[int, int]] = []
        group: tuple[int, int] | None = None  # paragraphs packed so far
        for s, e in _pieces(body, section["start"], section["end"], _PARAGRAPH_RE):
            if group and fits(group[0], e):
                group = (group[0], e)
                continue
            if group:
                spans.append(group)
                group = None
            if fits(s, e):
                group = (s, e)
            else:
                spans += _pack_with_overlap(body, _units(body, s, e, 0, fits), fits, count)
        if group:
            spans.append(group)
        chunks += [{"start": s, "end": e, "section": section["type"]} for s, e in spans]
    return chunks


def context_header(doc: dict) -> str:
    """What every chunk of this email is embedded with, ahead of its own text."""
    sent = doc.get("message_timestamp")
    date = sent.strftime("%Y-%m-%d") if isinstance(sent, datetime) else (doc.get("date") or "")
    lines = [f"Subject: {(doc.get('subject') or '')[:150]}", f"From: {(doc.get('sender') or '')[:100]}"]
    if date:
        lines.append(f"Date: {date[:40]}")
    return "\n".join(lines) + "\n\n"


def chunk_email(doc: dict) -> list[dict]:
    """Chunk spans for one email, plus the text each is embedded as."""
    body = doc.get("body") or ""
    header = context_header(doc)
    if not body.strip():  # nothing but attachments: still findable by subject and sender
        return [{"start": 0, "end": 0, "section": "body", "text": "", "embed_text": header}]
    budget = min(TARGET_TOKENS, MODEL_MAX_TOKENS - SPECIAL_TOKENS - count_tokens(header))
    sections = doc.get("body_sections") or mark_sections(body)  # seed data has no stored sections
    spans = split_body(body, sections, budget)
    return [{**span, "text": body[span["start"]:span["end"]],
             "embed_text": header + body[span["start"]:span["end"]]} for span in spans]


def build_chunk_documents(emails: list[dict]) -> list[dict]:
    """CPU: chunk bodies + batch-encode; returns flat Mongo docs (no _id)."""
    records: list[dict] = []
    for doc in emails:
        ikey = ingest_key_for_email(doc)
        eid = doc.get("id") or ""
        if not ikey or not eid:
            continue
        for ordinal, chunk in enumerate(chunk_email(doc)):
            records.append({
                "ingest_key": ikey,
                "email_id": eid,
                "message_timestamp": doc.get("message_timestamp"),
                "chunk_id": f"{eid}:{CHUNKER_VERSION}:{ordinal}",
                "chunk_idx": ordinal,
                "start": chunk["start"],
                "end": chunk["end"],
                "section": chunk["section"],
                "text": chunk["text"],
                "chunker_version": CHUNKER_VERSION,
                "embed_text": chunk["embed_text"],
            })

    batch = 256
    for offset in range(0, len(records), batch):
        group = records[offset : offset + batch]
        vecs = encode([r.pop("embed_text") for r in group])
        for record, vec in zip(group, vecs):
            record["embedding"] = vec.astype(np.float32).tobytes()
    return records


async def ensure_chunk_indexes(db) -> None:
    try:
        coll = db[EMAIL_CHUNKS]
        await coll.create_index([("ingest_key", 1), ("email_id", 1)])
        await coll.create_index([("ingest_key", 1), ("email_id", 1), ("chunk_idx", 1)])
    except PyMongoError as exc:
        logger.warning("email_chunks index create failed: %s", exc)


async def rebuild_chunks_for_emails(db, emails: list[dict]) -> None:
    """Replace the chunks of these emails. Raises if they can't be saved."""
    if not emails:
        return
    try:
        import asyncio

        loop = asyncio.get_running_loop()
        records = await loop.run_in_executor(None, build_chunk_documents, emails)
    except RuntimeError:
        records = build_chunk_documents(emails)

    keys = {ingest_key_for_email(e) for e in emails}
    keys.discard("")
    ids = [e.get("id") for e in emails if e.get("id")]
    if not keys or not ids:
        return
    if len(keys) != 1:
        logger.warning("rebuild_chunks_for_emails: skip mixed ingest_key batch %s", keys)
        return
    ingest_key = next(iter(keys))

    coll = db[EMAIL_CHUNKS]
    await coll.delete_many({"ingest_key": ingest_key, "email_id": {"$in": ids}})
    for i in range(0, len(records), INSERT_BATCH):
        await coll.insert_many(records[i : i + INSERT_BATCH], ordered=False)


async def merged_chunk_body_for_query(
    db,
    email_doc: dict,
    query: str,
    *,
    max_chars: int = 5200,
    top_chunks: int = 14,
) -> tuple[str | None, dict[str, Any]]:
    meta: dict[str, Any] = {
        "chunk_row_count": 0,
        "chunks_used": 0,
        "used_chunk_rag": False,
    }
    ikey = ingest_key_for_email(email_doc)
    email_id = str(email_doc.get("id") or "")
    if not ikey or not email_id:
        return None, meta

    coll = db[EMAIL_CHUNKS]
    try:
        rows = await coll.find(
            {"ingest_key": ikey, "email_id": email_id},
            {"embedding": 1, "text": 1, "chunk_idx": 1, "start": 1, "end": 1},
        ).to_list(length=500)
    except PyMongoError as exc:
        logger.warning("merged_chunk_body_for_query read failed: %s", exc)
        return None, meta

    meta["chunk_row_count"] = len(rows)
    clean = [
        r
        for r in rows
        if isinstance(r.get("embedding"), bytes) and len(r["embedding"]) == EMBEDDING_DIM * 4  # float32
    ]
    if not clean:
        return None, meta

    qtext = (query or "").strip() or (clean[0].get("text") or "")[:200]
    try:
        qvec = encode([qtext])[0].astype(np.float32)
    except Exception as exc:
        logger.warning("chunk query encode failed: %s", exc)
        return None, meta

    scores = cosine_similarity(qvec, vectors_from_bytes([r["embedding"] for r in clean]))
    sep = "\n\n---\n\n"
    # Spend the budget on the best chunks first, then put them in reading order. Cutting after
    # sorting would drop the best chunk when it comes late in a long email.
    picked: list[dict] = []
    total = 0
    for i in np.argsort(scores)[::-1][:top_chunks]:
        row = clean[int(i)]
        size = len(sep) + len(row.get("text") or "")
        if picked and total + size > max_chars:
            continue
        picked.append(row)
        total += size
    picked.sort(key=lambda r: (r.get("start", 0), r.get("chunk_idx", 0)))

    parts: list[str] = []
    covered_to = 0  # body offset already included; overlapping chunks repeat some text
    for r in picked:
        t = r.get("text") or ""
        start, end = r.get("start", 0), r.get("end")
        if end is not None:
            if end <= covered_to:
                continue
            t = t[max(0, covered_to - start):]
            covered_to = end
        t = t.strip()
        if t:
            parts.append(t)

    if not parts:
        return None, meta

    out = sep.join(parts)[:max_chars]
    meta["chunks_used"] = len(parts)
    meta["used_chunk_rag"] = True
    return out, meta
