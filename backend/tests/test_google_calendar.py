"""The user's Google Calendar: only after they allow it, only by their click, and only events that the app added."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import gmail
import google_calendar
import httpx2
import pytest
import test_actions
import test_gmail_draft
from evals import harness
from google.auth.exceptions import RefreshError
from googleapiclient import discovery
from googleapiclient.errors import HttpError
from googleapiclient.http import HttpMockSequence
from httplib2 import Response
from test_actions import BOB
from test_daily import ME

main = harness.import_main()
app, google = test_actions.app, test_gmail_draft.google
READ, DRAFTS, CALENDAR = gmail.SCOPES[0], gmail.DRAFTS_SCOPE, gmail.CALENDAR_SCOPE
DENTIST = {"title": "Dentist", "date": "2027-01-08", "time": "14:00", "description": "Bring <b>the card</b>", "time_zone": "America/New_York"}


def error(status: int, message: str = "") -> HttpError:
    return HttpError(Response({"status": status}), json.dumps({"error": {"code": status, "message": message}}).encode())


NO_PERMISSION = error(403, "Request had insufficient authentication scopes.")


class Calendar:
    """A Google calendar with Google's rules: an ID can be used only once, also after its event was deleted."""

    def __init__(self, *events: dict, problem: Exception | None = None):
        self.saved, self.problem, self.calls = {e["id"]: {"status": "confirmed", **e} for e in events}, problem, []

    def events(self):
        return self

    def shown(self) -> list[tuple]:
        return [(e["summary"], e["start"], e["end"]) for e in self.saved.values() if e["status"] != "cancelled"]

    def _call(self, name: str, value=None, wrong: Exception | None = None):
        self.calls.append(name)
        return harness._Call(value, self.problem or wrong)

    def _find(self, name: str, eventId: str, change: dict | None = None):
        event = self.saved.get(eventId)
        if not event or (name in ("patch", "delete") and event["status"] == "cancelled"):
            return self._call(name, wrong=error(410 if event else 404))
        if change and not self.problem:
            times = {k: {f: v for f, v in {**event[k], **change[k]}.items() if v is not None} for k in ("start", "end") if k in change}
            self.saved[eventId] = event = {**event, **change, **times}
        return self._call(name, event)

    def insert(self, calendarId, body):
        if body["id"] in self.saved:
            return self._call("insert", wrong=error(409))
        if not self.problem:
            self.saved[body["id"]] = body
        return self._call("insert", body)

    def get(self, calendarId, eventId):
        return self._find("get", eventId)

    def update(self, calendarId, eventId, body):
        return self._find("update", eventId, body)

    def patch(self, calendarId, eventId, body):
        return self._find("patch", eventId, body)

    def delete(self, calendarId, eventId):
        return self._find("delete", eventId, {"status": "cancelled"})

    def list(self, calendarId, timeMin, timeMax, **_):
        assert calendarId == "primary"
        since, until = datetime.fromisoformat(timeMin), datetime.fromisoformat(timeMax)

        def at(moment: dict) -> datetime:
            time = datetime.fromisoformat(moment.get("dateTime") or f"{moment['date']}T00:00:00")
            return time if time.tzinfo else time.replace(tzinfo=timezone(timedelta(hours=-5)))  # New York

        return self._call("list", {"items": [e for e in self.saved.values() if at(e["end"]) > since and at(e["start"]) < until and e["status"] != "cancelled"]})


def turn_on(app, address: str = ME, *scopes: str) -> None:
    app.run(app.db["gmail_accounts"].update_one(
        {"email": address}, {"$set": {"token_json": json.dumps({"scopes": scopes or (READ, CALENDAR)}), "google_calendar": "on"}}))


@pytest.fixture
def user(app):
    browser = app.user()
    turn_on(app)
    return browser


def with_google(calendar: Calendar, address: str = ME):
    return harness.fake_google(main, {address: calendar})


def state(browser) -> str:
    return browser.get("/status").json()["googleCalendar"]


def timed(name: str, start: str, end: str, **fields) -> dict:
    return {"id": name.lower().replace(" ", ""), "summary": name, "start": {"dateTime": f"2027-01-08T{start}:00-05:00"},
            "end": {"dateTime": f"2027-01-08T{end}:00-05:00"}, **fields}


# ── Adding ────────────────────────────────────────────────────────────────────


def test_a_click_adds_to_both_calendars(user):
    calendar = Calendar()
    with with_google(calendar):
        answer = user.post("/events", json=DENTIST).json()
    assert "googleProblem" not in answer
    at = {"timeZone": "America/New_York"}
    assert calendar.shown() == [("Dentist", {"dateTime": "2027-01-08T14:00:00", **at}, {"dateTime": "2027-01-08T15:00:00", **at})]
    [google] = calendar.saved.values()
    assert google["description"] == "Bring bthe card/b\n\nAdded by Mail Sherlock", "Google shows HTML there"
    [event] = user.get("/events").json()["events"]
    assert event["title"] == "Dentist" and event["google_id"] == answer["event"]["google_id"] == google["id"]


def test_without_a_time_it_takes_the_whole_day(user):
    calendar = Calendar()
    with with_google(calendar):
        user.post("/events", json={**DENTIST, "date": "2026-12-31", "time": None, "description": None})
    assert calendar.shown() == [("Dentist", {"date": "2026-12-31"}, {"date": "2027-01-01"})]


@pytest.mark.parametrize("origin", [{"proposal_id": "p1"}, {"task_id": "t1", "source_email_id": "e1"}], ids=["chat", "Today view"])
def test_two_devices_at_once_add_one_event(app, user, origin):
    calendar = Calendar()

    async def both():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=main.app), base_url="http://testserver", cookies=dict(user.cookies)) as page:
            return await asyncio.gather(*(page.post("/events", json={**DENTIST, **origin}) for _ in range(5)))

    with with_google(calendar):
        answers = app.run(both())
    assert {r.status_code for r in answers} == {200} and not [r for r in answers if "googleProblem" in r.json()]
    assert len(calendar.shown()) == len(user.get("/events").json()["events"]) == 1


def test_a_task_with_a_new_date_is_a_new_event(user):
    for date in ("2027-01-08", "2027-01-08", "2027-01-09"):
        user.post("/events", json={**DENTIST, "date": date, "task_id": "t1"})
    assert [e["date"] for e in user.get("/events").json()["events"]] == ["2027-01-08", "2027-01-09"]


def test_a_deleted_event_can_be_added_again(user):
    """Google never forgets the ID of a deleted event."""
    calendar = Calendar()
    with with_google(calendar):
        for _ in range(2):
            event = user.post("/events", json={**DENTIST, "proposal_id": "p1"}).json()["event"]
            assert len(calendar.shown()) == 1
            user.delete(f"/events/{event['id']}")
            assert calendar.shown() == []


def test_a_second_click_keeps_what_the_user_changed_in_google(app, user):
    calendar = Calendar()
    with with_google(calendar):
        user.post("/events", json={**DENTIST, "proposal_id": "p1"})
        [google] = calendar.saved.values()
        google["summary"] = "Dentist, with Mom"
        app.run(app.db["events"].update_many({}, {"$unset": {"google_id": ""}}))  # the first answer from Google got lost
        assert user.post("/events", json={**DENTIST, "proposal_id": "p1"}).json()["event"]["google_id"] == google["id"]
    assert calendar.shown()[0][0] == "Dentist, with Mom"


# ── Moving and deleting ───────────────────────────────────────────────────────


def test_a_move_and_a_delete_follow_in_google(user):
    calendar = Calendar(timed("Team lunch", "12:00", "13:00"))
    with with_google(calendar):
        event = user.post("/events", json={**DENTIST, "time": None}).json()["event"]
        moved = {"date": "2027-01-11", "time": "09:30", "time_zone": "Europe/Berlin"}
        assert user.patch(f"/events/{event['id']}", json=moved).json() == {"ok": True}
        at = {"timeZone": "Europe/Berlin"}
        assert calendar.shown()[1:] == [("Dentist", {"dateTime": "2027-01-11T09:30:00", **at}, {"dateTime": "2027-01-11T10:30:00", **at})]
        assert user.delete(f"/events/{event['id']}").json() == {"ok": True}
    assert [name for name, *_ in calendar.shown()] == ["Team lunch"] and user.get("/events").json()["events"] == []


def test_an_event_that_is_gone_in_google_is_no_problem(user):
    calendar = Calendar()
    with with_google(calendar):
        event = user.post("/events", json=DENTIST).json()["event"]
        calendar.delete("primary", event["google_id"])
        assert user.patch(f"/events/{event['id']}", json={"date": "2027-01-11"}).json() == {"ok": True}
        assert user.delete(f"/events/{event['id']}").json() == {"ok": True}


def test_an_event_that_is_only_in_the_app_never_touches_google(user):
    event = user.post("/events", json={"title": "Dentist", "date": "2027-01-08"}).json()["event"]  # from a page that was open before the update
    calendar = Calendar()
    with with_google(calendar):
        user.patch(f"/events/{event['id']}", json={"date": "2027-01-11"})
        user.put(f"/events/{event['id']}/done", json={"done": True})
        user.delete(f"/events/{event['id']}")
    assert calendar.calls == []


def test_nobody_changes_the_calendar_of_someone_else(app, user):
    calendar, bob = Calendar(), app.user(BOB)
    turn_on(app, BOB)
    with harness.fake_google(main, {ME: calendar, BOB: Calendar()}):
        event = user.post("/events", json=DENTIST).json()["event"]
        assert bob.patch(f"/events/{event['id']}", json={"date": "2027-01-11"}).status_code == 404
        bob.delete(f"/events/{event['id']}")
        bob.post("/events", json={**DENTIST, "title": "Bob's"})
        assert bob.get("/google-calendar", params={"start": "2027-01-08T14:00:00-05:00"}).json()["events"][0]["title"] == "Bob's"
    assert calendar.calls == ["insert"] and len(user.get("/events").json()["events"]) == 1


# ── Conflicts ─────────────────────────────────────────────────────────────────


def same_time(browser, start: str = "2027-01-08T14:00:00-05:00") -> dict:
    return browser.get("/google-calendar", params={"start": start}).json()


def test_only_what_takes_time_in_that_hour_counts(app, user):
    before = app.saved()
    calendar = Calendar(
        timed("Before", "13:00", "14:00"), timed("Overlaps", "13:30", "14:01"), timed("Inside", "14:15", "14:30"), timed("After", "15:00", "16:00"),
        timed("Free", "14:00", "15:00", transparency="transparent"),
        timed("Declined", "14:00", "15:00", attendees=[{"self": True, "responseStatus": "declined"}]),
        timed("Someone else declined", "14:00", "15:00", attendees=[{"responseStatus": "declined"}, {"self": True, "responseStatus": "accepted"}]),
        {"id": "birthday", "summary": "Birthday", "start": {"date": "2027-01-08"}, "end": {"date": "2027-01-09"}},
    )
    calendar.saved["inside"].pop("summary")
    with with_google(calendar):
        found = same_time(user)
    assert [e["title"] for e in found["events"]] == ["Overlaps", "(no title)", "Someone else declined"] and "googleProblem" not in found
    assert found["events"][0] == {"id": "overlaps", "title": "Overlaps", "start": "2027-01-08T13:30:00-05:00", "end": "2027-01-08T14:01:00-05:00"}
    assert app.saved() == before, "nothing of the calendar is saved"


def test_a_time_without_a_time_zone_is_refused(user):
    assert user.get("/google-calendar", params={"start": "2027-01-08T14:00:00"}).status_code == 422
    assert user.post("/events", json={**DENTIST, "time_zone": "x y"}).status_code == 422


# ── What can go wrong ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("wrong, says, after", [
    (NO_PERMISSION, "lost", "lost"), (RefreshError("revoked"), "lost", "on"), (error(403, "Rate Limit Exceeded"), "google", "on"),
    (error(403, "Google Calendar API has not been used in project 1 before or it is disabled."), "google", "on"), (TimeoutError(), "google", "on"),
], ids=["taken away", "signed out", "too many calls", "not enabled", "no answer"])
def test_the_app_goes_on_without_google(user, wrong, says, after):
    with with_google(Calendar()):
        old, other = [user.post("/events", json={**DENTIST, "title": title}).json()["event"] for title in ("Dentist", "Doctor")]
    with with_google(Calendar(problem=wrong)):
        assert user.post("/events", json={**DENTIST, "title": "Lunch"}).json()["googleProblem"] == says
        assert state(user) == after
        assert same_time(user) == {"events": [], "googleProblem": says}
        assert user.patch(f"/events/{old['id']}", json={"date": "2027-01-11"}).json() == {"ok": True, "googleProblem": says}
        assert user.delete(f"/events/{other['id']}").json() == {"ok": True, "googleProblem": says}
    # What Google missed doesn't count as a copy anymore.
    assert [(e["title"], e["date"], "google_id" in e) for e in user.get("/events").json()["events"]] == [("Lunch", "2027-01-08", False), ("Dentist", "2027-01-11", False)]


def test_an_event_that_google_missed_can_be_added_by_the_same_click(user):
    with with_google(Calendar(problem=TimeoutError())):
        user.post("/events", json={**DENTIST, "proposal_id": "p1"})
    calendar = Calendar()
    with with_google(calendar):
        assert "google_id" in user.post("/events", json={**DENTIST, "proposal_id": "p1"}).json()["event"]
    assert len(calendar.shown()) == len(user.get("/events").json()["events"]) == 1


# ── Turning it on and off ─────────────────────────────────────────────────────


def test_until_the_user_turns_it_on_nothing_goes_to_google(app):
    browser, calendar = app.user(), Calendar()
    with with_google(calendar):
        assert state(browser) == "off"
        assert "googleProblem" not in browser.post("/events", json=DENTIST).json()
        assert same_time(browser) == {"events": [], "googleProblem": "off"}
        assert browser.put("/google-calendar", json={"on": True}).json() == {"problem": "permission"}
    assert calendar.calls == [] and state(browser) == "off"


def test_turned_off_the_copies_in_google_stay(user):
    calendar = Calendar()
    with with_google(calendar):
        event = user.post("/events", json=DENTIST).json()["event"]
        assert user.put("/google-calendar", json={"on": False}).json() == {"problem": None}
        assert state(user) == "off"
        assert user.delete(f"/events/{event['id']}").json() == {"ok": True, "googleProblem": "off"}
        assert len(calendar.shown()) == 1 and calendar.calls == ["insert"]
        assert user.put("/google-calendar", json={"on": True}).json() == {"problem": None}  # the permission is still there
    assert state(user) == "on"


def test_a_lost_calendar_needs_google_again(app, user):
    turn_on(app, ME, READ)
    assert state(user) == "lost" and user.put("/google-calendar", json={"on": True}).json() == {"problem": "permission"}
    turn_on(app)
    with with_google(Calendar(problem=NO_PERMISSION)):
        same_time(user)
    assert user.put("/google-calendar", json={"on": True}).json() == {"problem": "permission"}, "Google says no, whatever the app has saved"
    assert user.put("/google-calendar", json={"on": False}).json() == {"problem": None} and state(user) == "off"


def test_google_asks_for_the_same_account_and_turns_it_on(app, google):
    browser = app.user()
    asked, _ = google(browser, "/auth/login?calendar=1", READ, CALENDAR)
    assert (asked["scope"].split(), asked["prompt"], asked["login_hint"]) == ([READ, CALENDAR], "consent", ME)
    assert state(browser) == "on"


def test_a_user_can_say_no(app, google):
    browser = app.user()
    _, response = google(browser, "/auth/login?calendar=1", READ)
    assert response.status_code == 200 and state(browser) == "off"


def test_signing_in_or_allowing_drafts_doesnt_turn_it_on(app, google):
    browser = app.user()
    for path in ("/auth/login", "/auth/login?drafts=1"):
        asked, _ = google(browser, path, READ, DRAFTS, CALENDAR)  # Google also gives what was allowed before
        assert CALENDAR not in asked["scope"] and state(browser) == "off"


def test_signing_in_again_keeps_it_on(app, user, google):
    """The access can end for all of it at once, and the page then only says "Reconnect Gmail"."""
    asked, _ = google(user, "/auth/login", READ, CALENDAR)
    assert asked["scope"].split() == [READ, CALENDAR] and asked["prompt"] == "select_account consent" and state(user) == "on"
    google(user, "/auth/login", READ)
    assert state(user) == "lost"
    google(user, "/auth/login", READ, CALENDAR)
    assert state(user) == "on"


# ── With Google's real library ────────────────────────────────────────────────


def test_googles_library_takes_every_call(app, user, monkeypatch):
    """It refuses a field or a parameter that Google doesn't know."""
    answers = HttpMockSequence([
        ({"status": 409}, "{}"), ({"status": 200}, '{"status": "cancelled"}'), ({"status": 200}, "{}"), ({"status": 200}, "{}"),
        ({"status": 200}, '{"items": []}'), ({"status": 204}, ""),
    ])

    async def credentials(row):
        return harness.FakeCredentials(row["email"])

    monkeypatch.setattr(gmail, "credentials_from_row", credentials)
    monkeypatch.setattr(gmail, "build", lambda name, version, credentials: discovery.build(name, version, http=answers))
    event = user.post("/events", json=DENTIST).json()["event"]
    assert user.patch(f"/events/{event['id']}", json={"date": "2027-01-11"}).json() == {"ok": True}
    assert same_time(user) == {"events": []}
    assert user.delete(f"/events/{event['id']}").json() == {"ok": True}
    one = f"/calendars/primary/events/{event['google_id']}"
    sent = [(method, uri.split("/v3")[1].split("?")[0]) for uri, method, *_ in answers.request_sequence]
    assert sent == [("POST", "/calendars/primary/events"), ("GET", one), ("PUT", one), ("PATCH", one), ("GET", "/calendars/primary/events"), ("DELETE", one)]
    assert set(event["google_id"]) <= set("abcdefghijklmnopqrstuv0123456789") and 5 <= len(event["google_id"]) <= 1024, "Google's rules for an ID"


def test_an_appointment_counts_as_one_hour():
    assert google_calendar.LENGTH == timedelta(hours=1)
