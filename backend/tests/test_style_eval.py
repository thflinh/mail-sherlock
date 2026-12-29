"""The test of the style note: its emails fit together, a good note passes, and each kind of mistake is noticed."""

import asyncio
import json
import re

import agent
import agent_search
import mail_agent
import pytest
import style
from evals import harness
from evals import run_style_eval as styles
from evals.run_task_eval import SavedAnswers
from test_mail_agent import FakeClaude, text, use

main = harness.import_main()
PEOPLE = {p["id"]: p for p in styles.load_people()}
NOTES = {
    "alex": 'To friends: starts with "hey [name]!!", all in lowercase, one or two short sentences. Often writes "super", "honestly", "no worries". '
            'Signs with "cheers, alex".\nTo professors: "Dear Professor [name]," and full sentences. Signs with "Many thanks in advance, Alex Rivera".',
    "rosa": 'Formal and polite. Starts with "Good morning [name]," and a thank you. Puts points in a numbered list, and offers a call. '
            'Signs with "Kind regards, Rosalind".\nIn Spanish: starts with "¡Hola [name]!", uses emojis, and signs with "Un abrazo, Rosa".',
}


def learned_from(person: dict) -> list[dict]:
    async def read():
        with harness.fake_google(main, {person["address"]: styles.sent_mail(person)}):
            return await style.sent_emails(None, {"email": person["address"]})

    return asyncio.run(read())


# ── The emails ────────────────────────────────────────────────────────────────


def test_there_are_two_people_and_one_is_held_back():
    assert [(p["id"], p["split"], len(p["emails"])) for p in PEOPLE.values()] == [("alex", "dev", 30), ("rosa", "heldout", 30)]
    for p in PEOPLE.values():
        ages = [e["age_days"] for e in p["emails"]]
        assert ages == sorted(ages) and 300 < ages[-1] < 365
        assert {"short", "forward"} == {e["skip"] for e in p["emails"] if "skip" in e}
        assert any("wrote:\n>" in e["text"] for e in p["emails"]) and any("\n-- \n" in e["text"] for e in p["emails"])
        # Only made-up addresses.
        for address in re.findall(r"@([\w.-]+)", json.dumps([p["address"], p["emails"]])):
            assert re.search(r"(^|\.)example(\.(com|net|org))?$", address), address


@pytest.mark.parametrize("person", PEOPLE.values(), ids=PEOPLE)
def test_the_app_learns_from_the_right_ones(person):
    used = learned_from(person)
    assert [e["to"] for e in used] == [e["to"] for e in person["emails"] if "skip" not in e]
    text = "\n".join(e["text"] for e in used)
    assert "wrote:" not in text and ">" not in text and "555-" not in text and "Forwarded" not in text


@pytest.mark.parametrize("person", PEOPLE.values(), ids=PEOPLE)
def test_every_forbidden_word_is_really_in_the_emails(person):
    written = "\n".join([person["address"], *(f"{e['to']}\n{e['subject']}\n{e['text']}" for e in person["emails"])]).casefold()
    for word in person["never"]:
        assert re.search(rf"(?<!\w){re.escape(word)}(?!\w)", written), word
    # Everyone who got an email is on the list, with a first or a last name.
    for e in person["emails"]:
        name = e["to"].split(" <")[0].casefold()
        assert any(word in name for word in person["never"]), name



# ── The score ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("person", PEOPLE.values(), ids=PEOPLE)
def test_a_good_note_passes_and_mistakes_are_noticed(person):
    good = NOTES[person["id"]]
    assert styles.check_note(person, good) == {"missing": [], "leaked": []}
    assert styles.check_note(person, None)["missing"] == list(person["habits"])
    assert styles.check_note(person, "Friendly and clear.")["missing"]
    for word in person["never"]:
        assert styles.check_note(person, f"{good} Writes to {word.title()}.")["leaked"] == [word]


def test_the_note_reaches_the_drafts_and_the_pairs_hide_which_is_which(monkeypatch, tmp_path):
    def answer(words: str, name: str) -> FakeClaude:
        claude = FakeClaude([use("search_emails", words="poster")], [use("read_conversation", number=1)],
                            [use("write_draft", email=1, text=words)], [text("Here it is.")])
        monkeypatch.setattr(mail_agent, "_client", SavedAnswers(claude, tmp_path / name, max_cost=1))
        return claude

    async def understand(q, history=None, today=None, **_):
        return {**agent_search._fallback(q), "mode": "answer", "kind": "action"}

    monkeypatch.setattr("chat.understand_query_async", understand)
    monkeypatch.setattr(agent, "_client", None)
    without = answer("Hi Sam, best, Alex", "a.jsonl")
    before = asyncio.run(styles.write_drafts(main, None, "dev"))
    noted = answer("hey sam!! cheers, alex", "b.jsonl")
    after = asyncio.run(styles.write_drafts(main, NOTES["alex"], "dev"))
    assert all(NOTES["alex"] in c["system"] for c in noted.calls) and not any("style_note" in c["system"] for c in without.calls)
    assert [r["id"] for r in after] == ["sam-poster", "jordan-movie", "remind-elena"]
    page = styles.pairs(PEOPLE["alex"], before, after)
    assert page.count("hey sam!!") == page.count("Hi Sam, best") == 3 and "note" not in page.casefold()
    assert {styles.with_note(q["id"]) for q in styles.draft_questions()} == {"A", "B"}
