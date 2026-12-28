"""The task scorer: a Claude that knows the answers gets full marks, and each kind of mistake is counted."""

import asyncio
import json
from types import SimpleNamespace

import pytest
import tasks
from evals import harness, run_task_eval

main = harness.import_main()
ANSWERS = {a["thread"]: a for a in harness.load_tasks()}
THREADS = {e["id"]: e["thread"] for e in harness.load_task_emails()}


class Expert:
    """Answers from tasks.jsonl. `mistake` makes it get one thing wrong everywhere."""

    def __init__(self, mistake: str = ""):
        self.mistake, self.messages = mistake, self

    async def parse(self, **call):
        if call["output_format"] is tasks._Matches:
            return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Matches(same=[]))
        seen = json.loads(call["messages"][0]["content"])
        here, new = seen["emails"], seen["new"]
        known = ANSWERS[THREADS[here[0]]]
        known = [(a, "appointment" if "kind" in a else "task") for a in known["tasks"]] + [(a, "waiting") for a in known["waiting"]]
        items = []
        for a, kind in known:
            email, quote = a["quotes"][0]
            if email in new and a.get("ended_by") not in here and self.mistake != "finds nothing":
                due = next((d for d in a.get("due", []) if d), None)
                items.append({"kind": kind, "email": here.index(email) + 1, "quote": quote, "what": quote, "why": None,
                              "date_words": None, "due": "2027-02-02" if self.mistake == "guesses dates" else due,
                              "time": a.get("time"), "replaces": None})
        ended = [a["quotes"][0][1] for a, _ in known if a.get("ended_by") in here]
        finished = [n for n, what in enumerate(seen["saved"], 1) if what in ended or self.mistake == "closes everything"]
        if self.mistake == "invents tasks":
            items.append({"kind": "task", "email": len(here), "quote": seen["subject"], "what": "Do it", "why": None,
                          "date_words": None, "due": None, "time": None, "replaces": None})
        return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Answer(
            finished=[] if self.mistake == "never finishes" else finished,
            items=items * (2 if self.mistake == "repeats itself" else 1)))


def evaluate(monkeypatch, mistake: str = "") -> dict:
    def prompt(emails, still_open, *_):
        return json.dumps({"emails": [e["id"] for e in emails], "new": [e["id"] for e in emails if not e.get("tasks_checked")],
                           "saved": [s["what"] for s in still_open], "subject": emails[-1]["subject"]})

    monkeypatch.setattr(tasks, "_prompt", prompt)
    monkeypatch.setattr(tasks, "client", Expert(mistake))
    rows = asyncio.run(run_task_eval.run_all(main, None))
    return {way: run_task_eval.summarize([r for r in rows if r["way"] == way]) for way in ("step by step", "first sync")}


def test_the_right_answers_get_full_marks(monkeypatch):
    results = evaluate(monkeypatch)
    for result in results.values():
        assert all(yes == of > 0 for name, (yes, of) in result.items() if "found" in name or "right" in name), result
        assert not any(yes for name, (yes, _) in result.items() if "wrong" in name or "closed" in name), result


@pytest.mark.parametrize(("mistake", "measure", "share"), [
    ("finds nothing", "task found", 0), ("guesses dates", "dates right", 0), ("repeats itself", "wrong tasks shown", 0.5),
    ("invents tasks", "wrong tasks shown", 0.5), ("never finishes", "wrong tasks shown", 0.2),
    ("closes everything", "closed too early", 0.05),  # few tasks get later mail and stay open
])
def test_each_mistake_is_counted(monkeypatch, mistake, measure, share):
    yes, of = evaluate(monkeypatch, mistake)["step by step"][measure]
    assert yes == 0 if share == 0 else yes / of >= share, (yes, of)


def reminders(monkeypatch, same: bool) -> dict[str, list[str]]:
    """A Claude that finds every item, and says for each whether it was saved before: rightly, or always."""
    cases = {c["case"]: c for c in harness.load_reminders()}
    right = {i: item for c in cases.values() for item in c["items"] for i in item["emails"]}
    sent = {e["id"]: e for c in cases.values() for e in c["emails"]}

    class Reader:
        messages = property(lambda self: self)

        async def parse(self, **call):
            seen = json.loads(call["messages"][0]["content"])
            if call["output_format"] is tasks._Matches:
                known = [n for n, i in enumerate(seen["saved"], 1) if same or i in right[seen["new"]]["emails"]]
                return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Matches(same=[{"new": 1, "saved": n} for n in known[-1:]]))
            item = right[seen["id"]]
            first = item["emails"][0] == seen["id"] and seen["id"] in ("pr-1", "he-1")  # before the date is moved
            return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Answer(finished=[], items=[{
                "kind": "task", "email": 1, "quote": sent[seen["id"]]["subject"], "what": "Do it", "why": None, "date_words": None,
                "due": "2026-12-28" if first else item["due"], "time": item["time"], "replaces": None}]))

    monkeypatch.setattr(tasks, "_prompt", lambda emails, *_: json.dumps({"id": emails[0]["id"]}))
    monkeypatch.setattr(tasks, "_compare_prompt", lambda new, saved: json.dumps(
        {"new": new[0]["email_id"], "saved": [s["email_id"] for s in saved]}))
    monkeypatch.setattr(tasks, "client", Reader())
    return {f"{r['case']}, {r['way']}": r["problems"] for r in asyncio.run(run_task_eval.run_reminders(main))}


def test_reminders_are_scored(monkeypatch):
    results = reminders(monkeypatch, same=False)
    assert len(results) == 28 and not any(results.values()), results
    mixed_up = reminders(monkeypatch, same=True)
    assert mixed_up["two bills of one company, due the same day, first sync"] == [
        "cu-1: in one item with something else", "cu-2: in one item with something else"]
    assert mixed_up["someone else names a later deadline, first sync"] == []  # the app doesn't let them move it


def test_saved_answers_are_not_paid_for_again(tmp_path):
    asked = []

    async def parse(**call):
        asked.append(call)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Answer(finished=[1], items=[]),
                               usage=SimpleNamespace(input_tokens=1_000_000, output_tokens=0))

    def client(max_cost=1.0):
        return run_task_eval.SavedAnswers(SimpleNamespace(messages=SimpleNamespace(parse=parse)), tmp_path / "a.jsonl", max_cost)

    def ask(claude, prompt):
        return asyncio.run(claude.parse(model="claude-haiku-5-5", system="s", messages=[{"role": "user", "content": prompt}], output_format=tasks._Answer))

    first = client()
    assert ask(first, "one").parsed_output.finished == ask(client(), "one").parsed_output.finished == [1]
    assert len(asked) == 1 and first.cost == pytest.approx(0.10)
    limited = client(max_cost=0.05)
    ask(limited, "two")
    with pytest.raises(SystemExit):
        ask(limited, "three")
    assert ask(limited, "one").stop_reason == "end_turn"  # a saved one is still free
