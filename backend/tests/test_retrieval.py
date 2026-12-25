"""Search ranks emails by their chunks, and only ever by the chunks this user may read now."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import agent_search
import numpy as np
import pytest
from evals import harness
from mongomock_motor import AsyncMongoMockClient
from retrieval import keyword_scores, query_words, rank_emails
from search import semantic_search

main = harness.import_main()
ME, MY_ADDRESS = "alice", "alice@example.com"
FILLER = "Nothing to do here, this is only an update about the team and the office plants. " * 30


# ── Scores ────────────────────────────────────────────────────────────────────


def test_query_words_keep_identifiers_whole_and_in_parts():
    assert query_words("What's my order #LO-58213?") == ["order", "lo-58213", "lo", "58213"]
    assert query_words("priya.shah@acme.example") == ["priya.shah@acme.example", "priya", "shah", "acme", "example"]
    assert query_words("Is it on the 5th?") == ["5th"]
    assert query_words("Email from Nguyễn Trãi") == ["email", "nguyễn", "trãi"]


def test_keyword_scores_say_how_much_of_the_query_a_text_has():
    order, other = "Your order LO-58213 has shipped", "Your order KD-11111 has shipped"
    both = keyword_scores("order LO-58213", [order, other, "Lunch on Friday?"])
    assert both[0] > 2 * both[1] > both[2] == 0
    # "order" is all that matches, and most of the query is missing: a weak match, even if it's the best one.
    assert keyword_scores("refund for order QQ-99999", [order, "Lunch on Friday?"]).max() < 0.2


def test_a_rare_word_counts_more_than_a_common_one():
    texts = ["parking news", "campus news", "campus map", "campus food"]
    parking, campus, *_ = keyword_scores("campus parking", texts)
    assert parking > 2 * campus


@pytest.mark.parametrize("texts", [["the same text"], ["the same text", "the same text"], [""]])
def test_keyword_scores_are_never_negative(texts):
    """Plain BM25 goes below zero for a word that most texts have, which a small filtered search hits."""
    assert (keyword_scores("same text", texts) >= 0).all()
    assert (keyword_scores("", texts) == 0).all()


def test_an_email_ranks_by_its_best_chunk():
    def pointing(x: float, y: float) -> np.ndarray:
        return np.array([x, y] + [0] * 382, dtype=np.float32)

    emails = [{"id": "a"}, {"id": "b"}, {"id": "c", "snippet": "not indexed yet"}]
    chunks = [{"email_id": "a", "text": "poor", "embedding": pointing(0.6, 0.8).tobytes()},
              {"email_id": "b", "text": "fair", "embedding": pointing(0.8, 0.6).tobytes()},
              {"email_id": "a", "text": "best", "embedding": pointing(1, 0).tobytes()}]
    ranked = rank_emails("query", pointing(1, 0), emails, chunks)
    # Similarities 0.6 to 1.0 are stretched to 0-1, so 0.8 is halfway.
    assert [(round(score, 2), text) for score, text in ranked] == [(1.0, "best"), (0.5, "fair"), (0.0, "not indexed yet")]


def test_the_senders_name_is_searched():
    emails = [{"id": "a", "sender": "Sam <sam@example.com>"}, {"id": "b", "sender": "Priya Shah <ps@example.com>"}]
    assert [score for score, _ in rank_emails("priya", np.ones(384), emails, [])] == [0, 1]


def test_ranking_nothing_that_matches_gives_zeros_not_an_error():
    assert rank_emails("zebra", np.ones(384), [{"id": "a", "subject": "Lunch"}], []) == [(0.0, "")]


# ── Search ────────────────────────────────────────────────────────────────────


@pytest.fixture
def db():
    db = AsyncMongoMockClient()["test"]
    asyncio.run(db["gmail_accounts"].insert_one({"email": MY_ADDRESS, "owner_session": ME, "token_json": "{}"}))
    return db


def store(db, email_id: str, subject: str, body: str, owner: str = ME, age_days: float = 1, **fields):
    doc = {"id": email_id, "owner_session": owner, "accountEmail": MY_ADDRESS, "subject": subject, "body": body,
           "snippet": body[:200], "sender": "Sam <sam@example.com>", "content_hash": "x",
           "message_timestamp": datetime.now(UTC) - timedelta(days=age_days), **fields}
    asyncio.run(main._store_emails(db, owner, [doc]))


def search(db, query: str, **options) -> list[dict]:
    result = asyncio.run(semantic_search(db, query, ME, 10, intent=agent_search._fallback(query), **options))
    return result["results"]


def test_search_finds_a_fact_deep_in_a_long_email(db):
    store(db, "long", "Monthly notes", f"{FILLER}\n\nThe garage door code is 7731.\n\n{FILLER}")
    store(db, "decoy", "Garage sale", "Come to the garage sale on Sunday.")
    store(db, "other", "Lunch", "Lunch on Friday?")
    best = search(db, "what is the garage door code")[0]
    assert best["id"] == "long" and "7731" in best["passage"]


@pytest.mark.parametrize("query", ["58213", "LO-58213", "#lo-58213"])
def test_search_finds_an_order_by_its_number(db, query):
    for number in (11111, 22222, 58213, 33333):
        store(db, f"order-{number}", f"Your order #LO-{number} has shipped", "It is on its way.")
    assert search(db, query)[0]["id"] == "order-58213"


def test_search_never_uses_chunks_the_user_may_not_read(db):
    secret = "The zebra password is swordfish."
    store(db, "mine", "Zoo trip", "We saw a zebra.")
    store(db, "old", "Password", secret, age_days=31)
    store(db, "shared-id", "Mine", "Nothing special.")
    store(db, "shared-id", "Password", secret, owner="bob")
    store(db, "bobs", "Password", secret, owner="bob")
    found = search(db, "zebra password swordfish")
    assert {e["id"] for e in found} == {"mine", "shared-id"}
    assert "swordfish" not in str(found)


def test_filters_apply_to_chunks(db):
    store(db, "read", "Garage", "The garage door code is 7731.", isUnread=False)
    store(db, "unread", "Lunch", "Lunch on Friday?", isUnread=True)
    assert [e["id"] for e in search(db, "garage door code", filters={"unread_only": True})] == ["unread"]


def test_mail_waiting_for_a_new_index_is_found_by_its_words(db, monkeypatch):
    """After a model change, old vectors would rank mail at random until the next sync replaces them."""
    store(db, "waiting", "Garage door code", "It is 7731.")
    asyncio.run(db["email_chunks"].update_many({}, {"$set": {"text": "from the old model"}}))
    for module in ("main", "search"):  # one stores mail with it, the other looks for it
        monkeypatch.setattr(f"{module}.INDEX_VERSION", "new-model/new-chunker")
    store(db, "ready", "Lunch", "Lunch on Friday?")
    found = {e["id"]: e["passage"] for e in search(db, "garage door code")}
    assert list(found) == ["waiting", "ready"] and found["waiting"] == "It is 7731."


def test_an_email_with_only_an_attachment_is_found_by_its_subject(db):
    store(db, "photos", "Photos from the zebra trip", "")
    store(db, "lunch", "Lunch", "Lunch on Friday?")
    asyncio.run(db["emails"].update_one({"id": "photos"}, {"$set": {"subject": ""}}))  # leaves only its vector
    assert asyncio.run(db["email_chunks"].count_documents({"email_id": "photos"})) == 1
    assert search(db, "zebra trip photos")[0]["id"] == "photos"


def test_a_sender_in_the_question_moves_their_mail_up(db):
    store(db, "about-maya", "Hello from Maya", "Maya says hello.")
    store(db, "from-maya", "Hi", "Hello! How are you?", sender="Maya Lin <maya@example.com>")
    assert [e["id"] for e in search(db, "a hello from maya")] == ["from-maya", "about-maya"]


def test_senders_are_matched_the_way_people_name_them(db):
    def first(sender: str) -> str:
        intent = {"search_query": "budget plan", "sender": sender}
        return asyncio.run(semantic_search(db, "budget plan", ME, 10, intent=intent))["results"][0]["id"]

    store(db, "sam", "Budget plan", "The budget plan: the budget plan is ready.")
    store(db, "mine", "Budget plan", "The budget plan looks fine.", sender=f"T <{MY_ADDRESS}>")
    store(db, "bluefin", "Budget plan", "We got the budget plan.", sender="Jobs <jobs@bluefinlabs.example>")
    # "What did I say about the budget?" is about the user's own mail.
    assert [first(s) for s in ("", "me", "Bluefin Labs")] == ["sam", "mine", "bluefin"]


@pytest.fixture
def reranker(monkeypatch):
    """Stands in for Claude and ranks candidate 1 first. Returns the prompts it got."""
    prompts = []

    async def parse(messages, **_):
        prompts.append(messages[0]["content"])
        return SimpleNamespace(stop_reason="end_turn", parsed_output=SimpleNamespace(ids=[1, 1, 99]))

    monkeypatch.setattr(agent_search, "_client", SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    return prompts


def test_the_reranker_reads_the_question_and_the_best_chunk(db, reranker):
    store(db, "long", "Monthly notes", f"{FILLER}\n\nThe garage door code is 7731.")
    store(db, "decoy", "Garage", "The garage is closed.")
    intent = {"question": "What did I say the code was?", "search_query": "garage door code"}
    result = asyncio.run(semantic_search(db, "And the code?", ME, intent=intent))
    assert len(reranker) == 1 and intent["question"] in reranker[0] and "7731" in reranker[0]
    assert [e["id"] for e in result["results"]] == ["decoy", "long"]  # Claude's order, without its slips


def test_the_reranker_knows_which_emails_the_user_wrote(db, reranker):
    store(db, "mine", "Trip", "The trip is on Friday.", sender=f"T <{MY_ADDRESS.title()}>")
    store(db, "theirs", "Re: Trip", "The trip is on Friday, great.", sender="Maya Lin <maya@example.com>")
    search(db, "trip friday")
    assert "From: you | Subject: Trip " in reranker[0] and "From: Maya Lin <maya@example.com> | " in reranker[0]


def test_the_reranker_sees_30_candidates(db, reranker):
    for n in range(35):
        store(db, f"trip-{n}", "Trip", f"The trip is on Friday, says number {n}.")
    search(db, "trip friday")
    assert "ID 29: " in reranker[0] and "ID 30: " not in reranker[0]


def test_a_clear_winner_needs_no_reranker(reranker):
    def first(lead: float, emails: int = 12) -> str:
        candidates = [{"id": str(n), "score": 1.0 if n == 0 else 1.0 - lead} for n in range(emails)]
        return asyncio.run(agent_search.rerank_async("trip", candidates))[0]["id"]

    assert first(lead=0.45) == "0" and not reranker
    assert first(lead=0.35) == "1" and len(reranker) == 1
    # Among a few emails, the scores are too stretched to trust.
    assert first(lead=0.45, emails=3) == "1" and len(reranker) == 2
