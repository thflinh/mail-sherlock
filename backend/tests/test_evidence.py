"""How much of each email goes into the text a reply is written from."""

import asyncio

import chunk_index
import evidence
from mongomock_motor import AsyncMongoMockClient

QUESTION = "How much is the invoice total?"
ANSWER = "The invoice total due is $145."


def fit(*bodies: str) -> list[str]:
    """The text each of these emails gets in the prompt, best email first."""
    docs = [{"id": f"e{i}", "owner_session": "s", "subject": "x", "body": b} for i, b in enumerate(bodies)]

    async def scenario():
        db = AsyncMongoMockClient()["test"]
        await chunk_index.rebuild_chunks_for_emails(db, docs)
        return await evidence.fit_evidence(db, QUESTION, docs)

    return [e["body"] for e in asyncio.run(scenario())]


def long_email(name: str) -> str:
    """About 13,000 characters, with the answer at the very end."""
    filler = [f"Note {i} " + " ".join(f"{name}{i}w{j}" for j in range(100)) for i in range(15)]
    return "\n\n".join([*filler, f"{ANSWER} Sent by {name}."])


# ── Space ─────────────────────────────────────────────────────────────────────


def test_five_long_emails_share_the_space_and_keep_their_answers():
    texts = fit(*(long_email(name) for name in "abcde"))
    assert sum(map(len, texts)) <= evidence.EVIDENCE_CHARS
    assert len(texts[0]) <= evidence.BEST_EMAIL_CHARS
    assert all(f"{ANSWER} Sent by {name}." in text for name, text in zip("abcde", texts))


def test_short_emails_stay_whole_and_leave_their_space_to_the_next():
    short = "\n\n".join(["Hi Alex,", "See you at noon.", "-- \nMaya"])
    texts = fit(short, short.replace("noon", "six"), long_email("c"))
    assert texts[:2] == [short, short.replace("noon", "six")]
    assert len(texts[2]) > evidence.EVIDENCE_CHARS / 2


# ── Quotes ────────────────────────────────────────────────────────────────────

FIRST = "Hi Denise,\n\nThe pipe under my kitchen sink has been leaking since Sunday, and the floor is wet."
REPLY = """Marcus can come on Friday.

On Tue, Dec 1, 2026 at 9:00 AM Alex Rivera <alex@example.com> wrote:

> Hi Denise,
>
> The pipe under my kitchen sink has been leaking
> since Sunday, and the floor is wet."""


def test_a_quote_of_an_email_already_included_is_dropped():
    [_, text] = fit(FIRST, REPLY)
    assert "Marcus can come on Friday." in text and "leaking" not in text


def test_a_quote_is_kept_when_the_email_it_repeats_is_not_included():
    [_, text] = fit("Something else.", REPLY)
    assert "leaking" in text and "Alex Rivera <alex@example.com> wrote:" in text


def test_a_short_quote_is_kept_because_it_can_match_by_accident():
    [_, text] = fit("Yes, the lab is open.", "Great!\n\nOn Tue, Maya <m@example.com> wrote:\n\n> Yes")
    assert text.endswith("> Yes")
