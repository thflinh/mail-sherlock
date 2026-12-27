"""A reply from the chat becomes a draft in the user's Gmail: only after a click, only with Google's permission, and never sent."""

import base64
import email
import email.policy
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import gmail
import pytest
import requests
import test_actions
from conftest import FakeProfile
from evals import harness
from google.auth.exceptions import RefreshError
from google_auth_oauthlib.flow import Flow
from googleapiclient.errors import HttpError
from httplib2 import Response
from test_actions import BOB
from test_daily import ME

main = harness.import_main()
app = test_actions.app  # the same app with a chat
READ, DRAFTS = gmail.SCOPES[0], gmail.DRAFTS_SCOPE
TEXT = "Hi Dana,\n\nThursday works. Übrigens: <b>bis dann</b> & thanks!\n\nAlex"


class Mailbox(harness.FakeGmail):
    """Alex's Gmail. It keeps the drafts that the app saves, and has no way to send."""

    def __init__(self, error: Exception | None = None, **fields):
        extra = fields.pop("headers", {"Message-ID": "<lunch@mail.example>"})
        message = harness.to_gmail_message(
            {"id": "lunch", "thread": "t-lunch", "account": ME, "age_days": 1, "from": "Dana Cole <dana@mail.example>", "to": ME,
             "subject": "Lunch", "labels": ["INBOX"], "text": "Thursday?", **fields}, datetime.now(UTC))
        message["payload"]["headers"] += [{"name": k, "value": v} for k, v in extra.items()]
        super().__init__([message])
        self.error, self.saved = error, []

    def drafts(self):
        return SimpleNamespace(create=self._create)

    def _create(self, userId, body):
        if not self.error:
            self.saved.append(body["message"])
        return harness._Call({"id": "r1"}, self.error)

    @property
    def draft(self):
        assert len(self.saved) == 1
        return email.message_from_bytes(base64.urlsafe_b64decode(self.saved[0]["raw"]), policy=email.policy.default)


def allow(app, *scopes: str) -> None:
    app.run(app.db["gmail_accounts"].update_one({"email": ME}, {"$set": {"token_json": json.dumps({"scopes": scopes})}}))


@pytest.fixture
def user(app):
    browser = app.user()
    allow(app, READ, DRAFTS)
    return browser


def click(browser, mailbox: Mailbox, **changes) -> str | None:
    """Clicks "Create draft in Gmail", and returns the problem."""
    with harness.fake_google(main, {ME: mailbox}):
        response = browser.post("/drafts", json={"id": "d1", "account": ME, "email_id": "lunch", "text": TEXT, **changes})
    assert response.status_code == 200, response.text
    return response.json()["problem"]


# ── The draft ─────────────────────────────────────────────────────────────────


def test_the_draft_is_a_reply_in_the_conversation(user):
    mailbox = Mailbox(headers={"Message-Id": "<lunch@mail.example>", "References": "<a@mail.example>\r\n <b@mail.example>"})
    assert click(user, mailbox) is None
    draft = mailbox.draft
    assert mailbox.saved[0]["threadId"] == "t-lunch"
    assert (draft["To"], draft["Subject"], draft["In-Reply-To"]) == ("Dana Cole <dana@mail.example>", "Re: Lunch", "<lunch@mail.example>")
    assert draft["References"].split() == ["<a@mail.example>", "<b@mail.example>", "<lunch@mail.example>"]
    assert draft.get_content_type() == "text/plain" and draft.get_content() == TEXT


def test_long_ids_stay_whole(user):
    """Python can encode a header that is too long for a line. Other mail programs then don't find the conversation."""
    long = f"<{'x' * 150}@mail.example>"
    mailbox = Mailbox(headers={"Message-ID": long, "References": long})
    click(user, mailbox)
    raw = base64.urlsafe_b64decode(mailbox.saved[0]["raw"]).decode()
    assert raw.count(long) == 3


@pytest.mark.parametrize("subject, expected", [("RE: Lunch", "RE: Lunch"), ("Regards", "Re: Regards"), ("Grüße aus\r\n Köln", "Re: Grüße aus Köln")])
def test_the_subject_fits_the_conversation(user, subject, expected):
    mailbox = Mailbox(subject=subject)
    click(user, mailbox)
    assert mailbox.draft["Subject"] == expected


def test_a_reminder_goes_to_the_person_the_user_wrote_to(user):
    mailbox = Mailbox(**{"from": f"Alex <{ME}>", "to": f"{ME}, Zoë Lind <zoe@mail.example>"})
    click(user, mailbox)
    assert mailbox.draft["To"] == "Zoë Lind <zoe@mail.example>"


def test_an_email_cannot_add_headers_or_people(user):
    mailbox = Mailbox(**{"from": '"Dana\r\nBcc: eve@mail.example" <dana@mail.example>', "subject": "Lunch\r\nBcc: eve@mail.example"})
    click(user, mailbox)
    assert "Bcc" not in mailbox.draft and [a.addr_spec for a in mailbox.draft["To"].addresses] == ["dana@mail.example"]


def test_an_email_without_an_id_still_gets_a_draft(user):
    mailbox = Mailbox(headers={})
    assert click(user, mailbox) is None
    assert "In-Reply-To" not in mailbox.draft and "References" not in mailbox.draft


@pytest.mark.parametrize("text", ["", "x" * 20_001])
def test_an_empty_or_huge_text_is_refused(user, text):
    assert user.post("/drafts", json={"id": "d1", "account": ME, "email_id": "lunch", "text": text}).status_code == 422


# ── The chat remembers it ─────────────────────────────────────────────────────


def in_gmail(browser) -> list[bool]:
    messages = browser.get("/chat/history").json()["messages"]
    return [p.get("in_gmail", False) for m in messages for p in m.get("prepared", [])]


def test_the_chat_knows_which_draft_is_in_gmail(app, user):
    message = {"id": "m1", "role": "ai", "content": "Here.", "prepared": [{"id": "d0", "kind": "draft"}, {"id": "d1", "kind": "draft"}]}
    user.post("/chat/history", json={"messages": [message]})
    assert click(user, Mailbox(error=HttpError(Response({"status": 500}), b"{}"))) == "gmail"
    assert in_gmail(user) == [False, False]
    assert click(user, Mailbox()) is None
    assert in_gmail(user) == in_gmail(app.sign_in(ME)) == [False, True]


# ── What can go wrong ─────────────────────────────────────────────────────────


def test_without_the_permission_nothing_is_saved(app, user):
    allow(app, READ)
    mailbox = Mailbox()
    assert click(user, mailbox) == "permission" and mailbox.saved == []


def test_nobody_gets_into_the_gmail_of_someone_else(app, user):
    app.user(BOB)
    mailbox = Mailbox()
    with harness.fake_google(main, {ME: mailbox, BOB: mailbox}):
        answer = user.post("/drafts", json={"id": "d1", "account": BOB, "email_id": "lunch", "text": TEXT})
    assert answer.json() == {"problem": "reconnect"} and mailbox.saved == []


def test_each_problem_has_its_name(user, monkeypatch):
    assert click(user, Mailbox(), email_id="deleted") == "gone"
    assert click(user, Mailbox(error=RefreshError("expired"))) == "reconnect"
    assert click(user, Mailbox(error=TimeoutError())) == "gmail"


# ── The permission. With Google's real library, because it is picky about permissions ─────────────────────────────────


@pytest.fixture
def google(monkeypatch):
    """Google's side of a sign-in. `grants` is what it allows, whatever the app asked for."""
    config = {"web": {"client_id": "app", "client_secret": "x", "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                      "token_uri": "https://oauth2.googleapis.com/token"}}

    def sign_in(browser, path: str, *grants: str):
        """Returns what the app asked Google for, and its last answer."""
        def answer(_session, _method, _url, **_):
            response = requests.Response()
            response.status_code, response.request = 200, requests.Request("POST", "https://oauth2.googleapis.com/token").prepare()
            response._content = json.dumps({"access_token": "a", "refresh_token": "r", "expires_in": 3599, "token_type": "Bearer",
                                            "scope": " ".join(grants)}).encode()
            return response

        for owner, name, value in [(main, "Flow", Flow), (main, "_load_credentials_config", lambda: config),
                                   (main, "build", lambda *_, **__: FakeProfile(ME)), (requests.Session, "request", answer)]:
            monkeypatch.setattr(owner, name, value)
        url = browser.get(path, follow_redirects=False).headers["location"]
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        return asked, browser.get("/auth/callback", params={"code": "c", "state": asked["state"]}, follow_redirects=False)

    return sign_in


def scopes(app) -> list[str]:
    return sorted(json.loads(app.account()["token_json"])["scopes"])


def test_signing_in_only_asks_to_read(app, google):
    asked, response = google(app.user(), "/auth/login", READ)
    assert (asked["scope"], asked["prompt"]) == (READ, "select_account consent") and "login_hint" not in asked
    assert response.status_code == 200 and scopes(app) == [READ]


def test_the_permission_for_drafts_is_asked_for_the_same_account(app, google):
    asked, response = google(app.user(), "/auth/login?drafts=1", READ, DRAFTS)
    assert (asked["scope"].split(), asked["prompt"], asked["login_hint"]) == ([READ, DRAFTS], "consent", ME)
    assert response.status_code == 200 and scopes(app) == sorted([READ, DRAFTS])


def test_a_later_sign_in_keeps_the_permission(app, google):
    """Google then gives more than the app asked for, and the library refuses that by default."""
    asked, response = google(app.user(), "/auth/login", READ, DRAFTS)
    assert asked["include_granted_scopes"] == "true"
    assert response.status_code == 200 and scopes(app) == sorted([READ, DRAFTS])


def test_a_new_token_keeps_the_permission(app, user):
    row = app.account()
    row["token_json"] = json.dumps({"scopes": [READ, DRAFTS], "refresh_token": "r", "client_id": "app", "client_secret": "x"})
    creds = app.run(gmail.credentials_from_row(row))
    assert creds.scopes == [READ, DRAFTS], "Google gives a new token only for these"
    assert json.loads(creds.to_json())["scopes"] == [READ, DRAFTS]


def test_a_user_can_say_no_to_drafts(app, google):
    browser = app.user()
    _, response = google(browser, "/auth/login?drafts=1", READ)
    assert response.status_code == 200 and scopes(app) == [READ]
    assert click(browser, Mailbox()) == "permission"


def test_drafts_without_reading_changes_nothing(app, google):
    browser = app.user()
    before = app.account()
    _, response = google(browser, "/auth/login?drafts=1", DRAFTS)
    assert response.status_code == 400 and "read access" in response.text
    assert app.account() == before


def test_cancel_goes_back_to_the_app(app):
    response = app.user().get("/auth/callback", params={"error": "access_denied", "state": "s"}, follow_redirects=False)
    assert response.headers["location"] == "/#/dashboard"
