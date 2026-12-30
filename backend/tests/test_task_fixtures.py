"""Keep the hand-written task answers right: every quote is real, and every date fits its email."""

import calendar
import re
from collections import defaultdict
from datetime import date, timedelta

import pytest
from evals import harness

main = harness.import_main()
EMAILS = {e["id"]: e for e in harness.load_task_emails()}
ANSWERS = {a["thread"]: a for a in harness.load_tasks()}
ITEMS = [(a["thread"], item) for a in ANSWERS.values() for item in [*a["tasks"], *a["waiting"]]]
DATED = [item for _, item in ITEMS if any(item.get("due", []))]
MONTHS = {name: n for n, name in enumerate(calendar.month_name) if name}


def sent_on(email_id: str) -> date:
    return (harness.TASK_NOW - timedelta(days=EMAILS[email_id]["age_days"])).date()


def due_dates(item: dict) -> list[date]:
    return [date.fromisoformat(d) for d in item["due"] if d]


def test_every_conversation_the_app_would_store_has_one_answer():
    stored = {e["thread"] for e in EMAILS.values() if e["age_days"] <= harness.WINDOW_DAYS}
    assert len(ANSWERS) == len(harness.load_tasks())
    assert set(ANSWERS) == stored


def test_new_emails_are_complete_and_made_up():
    assert len(EMAILS) == len(harness.load_task_emails())
    for e in EMAILS.values():
        assert ("text" in e) != ("html" in e), e["id"]
        assert "to" in e or "SENT" not in e["labels"], e["id"]
        addresses = re.findall(r"[\w+-]@([\w.-]+)", f"{e['from']} {e.get('to', '')} {e.get('text') or e['html']}")
        assert all(re.search(r"(^|\.)example(\.com|\.net)?$", a.rstrip(".")) for a in addresses), e["id"]


def test_reminders_are_made_up_and_complete():
    cases = harness.load_reminders()
    ids = [e["id"] for c in cases for e in c["emails"]]
    assert len(ids) == len(set(ids)) and not set(ids) & set(EMAILS)
    for c in cases:
        assert sorted(i for item in c["items"] for i in item["emails"]) == sorted(e["id"] for e in c["emails"]), c["case"]
        assert [e["age_days"] for e in c["emails"]] == sorted((e["age_days"] for e in c["emails"]), reverse=True)
        assert all(re.search(r"@[\w.-]+\.example>$", e["from"]) for e in c["emails"])


def test_endings_are_made_up_and_complete():
    cases = harness.load_endings()
    ids = [e["id"] for c in cases for e in c["emails"]]
    others = {*EMAILS, *(e["id"] for c in harness.load_reminders() for e in c["emails"])}
    assert len(ids) == len(set(ids)) and not set(ids) & others
    half = defaultdict(lambda: defaultdict(int))
    for c in cases:
        ages = {e["id"]: e["age_days"] for e in c["emails"]}
        assert list(ages.values()) == sorted(ages.values(), reverse=True)
        assert all(re.search(r"@[\w.-]+\.example>$", e["from"]) or e["labels"] == ["SENT"] and e["to"] for e in c["emails"]), c["case"]
        for item in c["items"]:
            [end] = [item[k] for k in ("closed_by", "asked_by") if k in item] or [None]
            assert item["emails"][0] in ages and (end is None or ages[end] < ages[item["emails"][0]])
            half[c["split"]]["ends" if end else "stays open"] += 1
    assert set(half) == {"dev", "heldout", "fresh"} and all(half[s][k] >= 6 for s in ("dev", "heldout") for k in ("ends", "stays open")), half


def test_answers_use_known_fields():
    task = {"what", "kind", "quotes", "due", "time", "ended_by", "maybe_ended_by", "optional"}
    for a in ANSWERS.values():
        assert set(a) == {"thread", "split", "category", "tasks", "waiting"} and a["split"] in {"dev", "heldout", "fresh"}
        assert all({"what", "quotes"} <= set(t) <= task and t.get("kind", "event") == "event" for t in a["tasks"]), a
        assert all({"quotes"} <= set(w) <= {"quotes", "ended_by", "optional"} for w in a["waiting"]), a


@pytest.mark.parametrize("thread", ANSWERS)
def test_quotes_are_in_the_text_the_app_stores(thread):
    for item in [*ANSWERS[thread]["tasks"], *ANSWERS[thread]["waiting"]]:
        for email_id, quote in item["quotes"]:
            assert EMAILS[email_id]["thread"] == thread
            stored = main._raw_message_to_doc(harness.to_gmail_message(EMAILS[email_id], harness.TASK_NOW), "me")
            assert " ".join(quote.split()) in " ".join(stored["body"].split()), (email_id, quote)


def test_waiting_starts_with_a_sent_email():
    for a in ANSWERS.values():
        assert all("SENT" in EMAILS[w["quotes"][0][0]]["labels"] for w in a["waiting"]), a["thread"]


def test_things_end_after_they_start():
    for thread, item in ITEMS:
        for end in filter(None, (item.get("ended_by"), item.get("maybe_ended_by"))):
            assert EMAILS[end]["thread"] == thread
            assert EMAILS[end]["age_days"] < EMAILS[item["quotes"][0][0]]["age_days"], (thread, end)


def test_dates_fit_what_the_email_says():
    for item in DATED:
        email_id, quote = item["quotes"][0]
        due = due_dates(item)
        assert all(sent_on(email_id) <= d <= sent_on(email_id) + timedelta(days=120) for d in due), item["what"]
        days = set(re.findall("|".join(calendar.day_name), quote))
        assert not days or days & {f"{d:%A}" for d in due}, (item["what"], days)
        for month, day in re.findall(rf"({'|'.join(MONTHS)}) (\d+)", quote):
            assert (MONTHS[month], int(day)) in {(d.month, d.day) for d in due}, (item["what"], month, day)


def test_both_splits_have_enough_of_everything():
    count = defaultdict(int)
    for a in ANSWERS.values():
        needed = [t for t in a["tasks"] if "kind" not in t and not t.get("optional")]
        count[a["split"], "tasks"] += len(needed)
        count[a["split"], "ended"] += sum("ended_by" in t for t in needed)
        count[a["split"], "no task"] += not needed
        count[a["split"], "waiting"] += len(a["waiting"])
    for split in ("dev", "heldout"):
        assert count[split, "tasks"] >= 15 and count[split, "no task"] >= 10
        assert count[split, "ended"] >= 5 and count[split, "waiting"] >= 5


def test_a_conversation_is_in_the_same_split_as_its_questions():
    for q in harness.load_questions():
        for i in q["relevant_ids"]:
            assert ANSWERS[EMAILS[i]["thread"]]["split"] == q["split"], (q["id"], i)
