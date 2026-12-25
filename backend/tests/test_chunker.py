"""Structural chunking: exact spans, token budget, full coverage, sections, overlap, headers."""

import asyncio
from datetime import UTC, datetime

import chunk_index
import embeddings
from conftest import fake_count_tokens
from email_parser import mark_sections
from evals import harness
from mongomock_motor import AsyncMongoMockClient

main = harness.import_main()
BUDGET = 40


def _split(body: str) -> list[dict]:
    return chunk_index.split_body(body, mark_sections(body), BUDGET)


def _covered(body: str, chunks: list[dict]) -> bool:
    """Every non-whitespace character falls inside some chunk."""
    inside = [False] * len(body)
    for c in chunks:
        for i in range(c["start"], c["end"]):
            inside[i] = True
    return all(flag or ch.isspace() for flag, ch in zip(inside, body))


def _paragraphs(n: int, words: int = 12) -> str:
    return "\n\n".join(" ".join(f"p{i}w{j}" for j in range(words)) + "." for i in range(n))


def test_small_paragraphs_are_packed_and_never_cut():
    body = _paragraphs(6)  # 13 tokens each: three fit in a 40-token chunk
    chunks = _split(body)
    assert len(chunks) == 2
    for c in chunks:
        text = body[c["start"]:c["end"]]
        assert text.startswith("p") and text.endswith(".")  # whole paragraphs only
    assert _covered(body, chunks)


def test_every_chunk_fits_the_budget_and_round_trips():
    body = next(e["text"] for e in harness.load_emails() if e["id"] == "digest-01")  # 21,000 characters
    chunks = _split(body)
    assert len(chunks) > 80  # the old splitter stopped at 80
    assert all(fake_count_tokens(body[c["start"]:c["end"]]) <= BUDGET for c in chunks)
    assert _covered(body, chunks)


def test_oversized_paragraph_splits_at_sentences_with_overlap():
    sentences = [f"Sentence {i} has some words in it." for i in range(12)]  # 8 tokens each
    body = " ".join(sentences)
    chunks = _split(body)
    texts = [body[c["start"]:c["end"]] for c in chunks]
    assert all(t.startswith("Sentence") and t.endswith(".") for t in texts)  # cut between sentences
    assert all(a["end"] > b["start"] for a, b in zip(chunks, chunks[1:]))  # consecutive chunks overlap
    overlaps = [fake_count_tokens(body[b["start"]:a["end"]]) for a, b in zip(chunks, chunks[1:])]
    assert max(overlaps) <= chunk_index.OVERLAP_TOKENS
    assert _covered(body, chunks)


def test_a_single_huge_word_is_cut_to_fit():
    body = "See " + "-".join(["x"] * 200) + " for details."
    chunks = _split(body)
    assert all(fake_count_tokens(body[c["start"]:c["end"]]) <= BUDGET for c in chunks)
    assert _covered(body, chunks)


def test_chunks_stay_inside_one_section():
    body = "Perfect, see you then!\n\n--\nPriya\n\nOn Tue, Alex wrote:\n> Blue Door Cafe at 2 PM?"
    sections = mark_sections(body)
    chunks = chunk_index.split_body(body, sections, BUDGET)
    assert [c["section"] for c in chunks] == ["body", "signature", "quote"]
    for c in chunks:
        assert any(s["start"] <= c["start"] and c["end"] <= s["end"] for s in sections)


def test_embedding_sees_the_header_but_the_stored_text_does_not(monkeypatch):
    seen: list[str] = []

    def recording_encode(texts):
        seen.extend(texts)
        return embeddings.encode(texts)

    monkeypatch.setattr(chunk_index, "encode", recording_encode)
    doc = {"id": "e1", "owner_session": "s", "subject": "Fall program guide", "sender": "Riverside <p@r.example>",
           "message_timestamp": datetime(2026, 11, 1, tzinfo=UTC), "body": "Pottery Wheel Basics | $145"}
    [record] = chunk_index.build_chunk_documents([doc])
    assert record["text"] == "Pottery Wheel Basics | $145"
    assert seen == ["Subject: Fall program guide\nFrom: Riverside <p@r.example>\nDate: 2026-11-01\n\n"
                    "Pottery Wheel Basics | $145"]
    assert record["chunk_id"] == f"e1:{chunk_index.CHUNKER_VERSION}:0"


def test_chunk_ids_are_deterministic():
    doc = {"id": "e1", "owner_session": "s", "subject": "x", "body": _paragraphs(20)}
    first, second = (chunk_index.build_chunk_documents([doc]) for _ in range(2))
    assert [r["chunk_id"] for r in first] == [r["chunk_id"] for r in second]
    assert [r["chunk_idx"] for r in first] == list(range(len(first)))


def _merged(body: str, query: str, **limits) -> str:
    doc = {"id": "e1", "owner_session": "s", "subject": "x", "body": body}

    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await chunk_index.rebuild_chunks_for_emails(db, [doc])
        return await chunk_index.merged_chunk_body_for_query(db, doc, query, **limits)

    return asyncio.run(scenario())


def test_the_best_chunk_is_kept_when_the_budget_is_tight():
    def paragraph(i: int, start: str) -> str:
        return f"{start} " + " ".join(f"n{i}w{j}" for j in range(140))

    # One chunk of about 900 characters each, with the answer last. Two of the nine fit.
    answer = paragraph(8, "The invoice total due is $145.")
    body = "\n\n".join([*(paragraph(i, f"Note {i} about the invoice.") for i in range(8)), answer])
    text = _merged(body, "invoice total due", max_chars=2500)
    assert answer in text
    assert len(text) <= 2500
    kept = text.split("\n\n---\n\n")
    assert len(kept) > 1 and [body.index(k) for k in kept] == sorted(body.index(k) for k in kept)


def test_a_chunk_longer_than_the_budget_is_cut_not_dropped():
    assert _merged("x" * 9000, "x", max_chars=5200) == "x" * 5200  # one huge word is one token


def test_sync_stores_chunks_for_every_email_with_a_body():
    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await harness.ingest(main, db, harness.load_emails(), datetime.now(UTC))
        emails = await db["emails"].find({}, {"id": 1, "body": 1}).to_list(length=None)
        chunks = await db["email_chunks"].find({}).to_list(length=None)
        return emails, chunks

    emails, chunks = asyncio.run(scenario())
    with_body = {e["id"] for e in emails if e.get("body", "").strip()}
    assert {c["email_id"] for c in chunks} == with_body
    bodies = {e["id"]: e["body"] for e in emails}
    assert all(bodies[c["email_id"]][c["start"]:c["end"]] == c["text"] for c in chunks)
