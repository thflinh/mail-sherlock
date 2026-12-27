"""The style note: Sherlock learns it, the user saves it, drafts follow it, and nothing else ever gets it."""

from datetime import UTC, datetime
from types import SimpleNamespace

import agent
import anthropic
import httpx2
import mail_agent
import pytest
import style
import test_actions
from evals import harness
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
from httplib2 import Response
from test_actions import BOB, WRITE, draft, with_lunch
from test_daily import ME
from test_mail_agent import text

main = harness.import_main()
app = test_actions.app  # the same app with a chat
NOTE = 'Starts with "Hey". One or two short sentences. Signs with "A.".'
LUNCH = "Tell Dana that Thursday works"


def note(browser) -> str:
    return browser.get("/status").json()["styleNote"]


def save(browser, words: str):
    return browser.put("/style", json={"note": words})


def asked(app, browser, question: str = LUNCH, **given) -> list[dict]:
    """What Claude got, for a request for a draft."""
    reply = app.ask(browser, question, *WRITE, draft(1, "Hey Dana, Thursday works. A."), [text("Here is a draft.")], **given)
    assert reply["claude"].calls
    return reply["claude"].calls


# ── The note ──────────────────────────────────────────────────────────────────


def test_a_user_writes_changes_and_deletes_a_note(app):
    browser, phone = app.user(), app.sign_in(ME)
    assert note(browser) == ""
    assert save(browser, f"  {NOTE}\n\nTo professors: \"Dear Professor\". 🙂\n").status_code == 200
    assert note(browser) == note(phone) == f"{NOTE}\n\nTo professors: \"Dear Professor\". 🙂"
    save(phone, "Short.")
    assert note(browser) == "Short."
    assert save(browser, " \n ").status_code == 200
    assert note(browser) == note(phone) == ""
    assert "style_note" not in app.account()


def test_a_note_has_up_to_1000_characters(app):
    browser = app.user()
    assert save(browser, f" {'é' * 1000} ").status_code == 200
    assert save(browser, "x" * 1001).status_code == 422
    assert note(browser) == "é" * 1000


def test_the_note_belongs_to_one_user(app):
    alex, bob = app.user(), app.user(BOB)
    save(alex, NOTE)
    assert note(bob) == ""
    save(bob, "")
    assert note(alex) == NOTE
    visitor = TestClient(alex.app)
    assert save(visitor, "Mine").status_code == 401
    assert note(visitor) == ""


def test_the_note_stays_after_signing_in_again_and_goes_with_the_account(app, monkeypatch):
    browser = app.user()
    save(browser, NOTE)
    browser.post("/auth/logout")
    assert note(app.sign_in(ME)) == NOTE
    monkeypatch.setattr("main._revoke_google_access", lambda _row: None)
    assert app.sign_in(ME).delete("/auth/account").status_code == 200
    assert note(app.sign_in(ME)) == ""


# ── Drafts ────────────────────────────────────────────────────────────────────


def test_claude_gets_the_note_for_a_draft(app):
    browser = with_lunch(app)
    save(browser, NOTE)
    for call in asked(app, browser):
        assert NOTE in call["system"]


def test_without_a_note_the_request_is_the_same_as_before(app):
    browser = with_lunch(app)
    never = asked(app, browser)
    save(browser, NOTE)
    assert asked(app, browser) != never
    save(browser, "")
    assert asked(app, browser) == never
    # The note adds something and changes nothing else.
    save(browser, NOTE)
    for with_note, without in zip(asked(app, browser), never, strict=True):
        start, end = without["system"].rsplit("\n\n", 1)
        assert with_note["system"].startswith(start) and with_note["system"].endswith(end)
        assert {**with_note, "system": ""} == {**without, "system": ""}


@pytest.mark.parametrize("kind", ["list", "summary", "to_do"])
def test_no_other_question_gets_the_note(app, kind):
    browser = with_lunch(app)
    before = asked(app, browser, "What did I miss?", kind=kind)
    save(browser, NOTE)
    assert asked(app, browser, "What did I miss?", kind=kind) == before


def test_a_quick_answer_does_not_get_the_note(app):
    browser = with_lunch(app)
    save(browser, NOTE)
    app.ask(browser, "When is lunch?", kind="fact")
    assert agent._client.calls and NOTE not in str(agent._client.calls)


def test_a_draft_never_gets_the_note_of_someone_else(app):
    browser = with_lunch(app)
    app.user(BOB)
    save(app.sign_in(BOB), NOTE)
    assert all(NOTE not in call["system"] for call in asked(app, browser))


# ── Learning it from sent emails ──────────────────────────────────────────────

LEARNED = 'Starts with "hey". Signs with "alex".'
BUSY = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.example"))


class Sent(harness.FakeGmail):
    """The Gmail of a user who has sent some emails. It counts what is downloaded, and can break."""

    def __init__(self, *texts: str, address: str = ME):
        super().__init__([])
        self.address, self.downloads, self.error = address, [], None
        for i, words in enumerate(texts):
            self.send(words, i + 1)

    def send(self, words: str, age_days: float = 1, to: str = "Dana Cole <dana@mail.example>", subject: str = "Re: Lunch",
             labels: tuple = ("SENT",), **fields):
        email_id = f"s{len(self._by_id)}"
        self._by_id[email_id] = harness.to_gmail_message(
            {"id": email_id, "thread": email_id, "account": self.address, "age_days": age_days, "from": f"Alex <{self.address}>",
             "to": to, "subject": subject, "labels": list(labels), "text": words, **fields}, datetime.now(UTC))

    def list(self, **query):
        return harness._Call(error=self.error) if self.error else super().list(**query)

    def get(self, id, **query):
        self.downloads.append(id)
        return super().get(id=id, **query)


class Writer:
    """A Claude that writes this note, or raises this error."""

    def __init__(self, answer=LEARNED, stop_reason: str = "end_turn"):
        self.answer, self.stop_reason, self.calls, self.messages = answer, stop_reason, [], self

    async def parse(self, **call):
        self.calls.append(call)
        if isinstance(self.answer, Exception):
            raise self.answer
        return SimpleNamespace(stop_reason=self.stop_reason, parsed_output=call["output_format"](lines=self.answer.split("\n")))

    @property
    def prompt(self) -> str:
        assert len(self.calls) == 1 and len(self.calls[0]["messages"]) == 1
        return self.calls[0]["messages"][0]["content"]


@pytest.fixture
def learn(monkeypatch):
    """Clicks "Learn from my sent emails", with these mailboxes at Google and this Claude."""
    def run(browser, *mailboxes: Sent, claude: Writer | None = None) -> dict:
        monkeypatch.setattr(style, "_client", claude or Writer())
        with harness.fake_google(main, {m.address: m for m in mailboxes}):
            response = browser.post("/style/learn")
        assert response.status_code == 200, response.text
        return response.json()

    return run


def lines(count: int, start: str = "hey dana, this is line") -> list[str]:
    return [f"{start} number {i:03}." for i in range(count)]


def everything(app) -> dict:
    names = app.run(app.db.list_collection_names())
    return {name: app.run(app.db[name].find({}).to_list(length=None)) for name in sorted(names)}


def test_learning_returns_a_note_and_saves_nothing(app, learn):
    browser = app.user()
    save(browser, NOTE)
    before = everything(app)
    assert learn(browser, Sent(*lines(8))) == {"note": LEARNED, "problem": None}
    after = everything(app)
    # It counts as one of today's questions.
    assert after["gmail_accounts"][0].pop("agent_questions")["used"] == 1
    assert after == before and note(browser) == NOTE


def test_claude_gets_only_what_the_user_wrote_themselves(app, learn):
    gmail, claude = Sent(*lines(5)), Writer()
    gmail.send("hey, see you at noon tomorrow!\n\nOn Fri, Dec 25, 2026 at 10:00 AM Dana Cole <dana@mail.example> wrote:\n> Quoted words from Dana")
    gmail.send("sounds good, i'll bring the snacks\n\n-- \nAlex Moore\nSignature Manager, 555-0100")
    gmail.send("look at this one, so funny\n\n---------- Forwarded message ---------\nFrom: Bob\nForwarded words", subject="Party")
    gmail.send("please have a look at this", subject="Fwd: Invoice")
    gmail.send("ok thanks see you")
    gmail.send("this is what someone else wrote to me", labels=("INBOX",))
    gmail.send("this is from more than a year ago", age_days=370)
    learn(app.user(), gmail, claude=claude)
    for words in (*lines(5), "see you at noon tomorrow!", "i'll bring the snacks"):
        assert words in claude.prompt
    for words in ("wrote:", "Quoted", "Signature", "555-0100", "so funny", "Forwarded", "have a look", "ok thanks", "someone else", "a year ago"):
        assert words not in claude.prompt
    assert claude.prompt.count("Dana Cole <dana@mail.example>") == 7, "the recipients tell friends from professors"
    assert "Re: Lunch" not in claude.prompt and "2026" not in claude.prompt


def test_claude_gets_the_newest_30_and_no_long_ones(app, learn):
    gmail, claude = Sent(*lines(45)), Writer()
    gmail.send("long " * 1000, age_days=0.5)
    learn(app.user(), gmail, claude=claude)
    assert [w for w in lines(45) if w in claude.prompt] == lines(29)
    assert claude.prompt.index("number 000") < claude.prompt.index("number 028")
    assert claude.prompt.count("long ") == 200
    assert len(gmail.downloads) == 30, "Gmail allows only about 100 downloads a minute"


def test_it_looks_further_back_for_usable_emails_but_not_forever(app, learn):
    gmail, claude = Sent(*(["ok"] * 28), *lines(10), *(["ok"] * 40)), Writer()
    learn(app.user(), gmail, claude=claude)
    assert all(words in claude.prompt for words in lines(10))
    assert len(gmail.downloads) == 60


def test_an_email_that_is_deleted_meanwhile_is_left_out(app, learn):
    class Changing(Sent):
        def get(self, id, **query):
            return harness._Call(error=harness._not_found()) if id == "s0" else super().get(id=id, **query)

    claude = Writer()
    assert learn(app.user(), Changing(*lines(6)), claude=claude)["note"] == LEARNED
    assert "number 000" not in claude.prompt and "number 005" in claude.prompt


@pytest.mark.parametrize("texts", [[], lines(4), [*lines(4), *(["ok"] * 20)]])
def test_too_few_emails(app, learn, texts):
    claude = Writer()
    assert learn(app.user(), Sent(*texts), claude=claude) == {"note": None, "problem": "few"}
    assert not claude.calls


@pytest.mark.parametrize("error, problem", [
    (RefreshError("invalid_grant"), "reconnect"),
    (RefreshError("try later", retryable=True), "gmail"),
    (HttpError(Response({"status": 503}), b"{}"), "gmail"),
    (TimeoutError(), "gmail"),
])
def test_gmail_does_not_answer(app, learn, error, problem):
    gmail, claude = Sent(*lines(8)), Writer()
    gmail.error = error
    assert learn(app.user(), gmail, claude=claude) == {"note": None, "problem": problem}
    assert not claude.calls


@pytest.mark.parametrize("claude", [Writer(BUSY), Writer(stop_reason="refusal"), Writer(stop_reason="max_tokens"), Writer("  ")])
def test_claude_does_not_answer(app, learn, claude):
    browser = app.user()
    assert learn(browser, Sent(*lines(8)), claude=claude) == {"note": None, "problem": "claude"}
    assert learn(browser, Sent(*lines(8))) == {"note": LEARNED, "problem": None}


def test_the_daily_limit(app, learn):
    browser = app.user(agent_questions={"day": "2026-12-26", "used": mail_agent.QUESTIONS_PER_DAY})
    gmail, claude = Sent(*lines(8)), Writer()
    assert learn(browser, gmail, claude=claude) == {"note": None, "problem": "limit"}
    assert not claude.calls and not gmail.downloads


@pytest.mark.parametrize("between", ["\n", " "], ids=["many lines", "one long line"])
def test_a_learned_note_can_always_be_saved(app, learn, between):
    """Claude can write more than there is room for. The end is left out, but never in the middle of a sentence."""
    browser = app.user()
    learned = learn(browser, Sent(*lines(8)), claude=Writer(between.join(["Uses short words, and no commas at all."] * 40)))["note"]
    assert 900 < len(learned) <= 1000 and learned.endswith("at all.")
    assert save(browser, learned).status_code == 200


def test_the_app_takes_names_of_other_people_out_of_quoted_words(app, learn):
    """Claude is told to write [name], but it doesn't always do that."""
    gmail = Sent(*lines(8))
    gmail.send("good morning, this is about your visit", to="Kenji Tanaka <k@mail.example>, Alex Moore <alex.moore@mail.example>")
    gmail.send("hello maria, this one has no name in it", to="maria.lopez@mail.example")
    gmail.send("hello everybody, this one can't be read", to='"Broken <<x@, , y')
    gmail.send("hello everybody, this one is long", to=", ".join([*(f"Person {i} <p{i}@mail.example>" for i in range(30)), "Zoe Quist <z@mail.example>"]))
    learned = 'Friends: "hey DANA!!" or "hi Maria,". Work: “Good morning Mr. Kenji Tanaka,” and "Dear Mr. Moore," with "Danasoft" and "hi zoe". Signs with "alex". Calls Dana first.'
    assert learn(app.user(), gmail, claude=Writer(learned))["note"] == (
        'Friends: "hey [name]!!" or "hi [name],". Work: “Good morning Mr. [name],” and "Dear Mr. [name]," with "Danasoft" and "hi [name]". Signs with "alex". Calls Dana first.')


def test_a_long_note_without_a_full_stop_is_cut(app, learn):
    assert learn(app.user(), Sent(*lines(8)), claude=Writer("x" * 1200))["note"] == "x" * 1000


def test_a_learned_note_has_no_empty_lines(app, learn):
    assert learn(app.user(), Sent(*lines(8)), claude=Writer("Friends: short.\n\n  \n Professors: long. "))["note"] == "Friends: short.\nProfessors: long."


def test_it_reads_only_the_users_own_gmail(app, learn):
    alex, bob = app.user(), app.user(BOB)
    mine, theirs, claude = Sent(*lines(8)), Sent(*lines(8, "Dear all, a line from Bob"), address=BOB), Writer()
    learn(alex, mine, theirs, claude=claude)
    assert "from Bob" not in claude.prompt and not theirs.downloads
    assert note(bob) == ""
    assert TestClient(alex.app).post("/style/learn").status_code == 401
