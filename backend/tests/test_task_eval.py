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
    def prompt(emails, still_open, _over, _name, _today):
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


def test_saved_answers_are_not_paid_for_again(tmp_path):
    asked = []

    async def parse(**call):
        asked.append(call)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=tasks._Answer(finished=[1], items=[]),
                               usage=SimpleNamespace(input_tokens=1_000_000, output_tokens=0))

    def client(max_cost=1.0):
        return run_task_eval.SavedAnswers(SimpleNamespace(messages=SimpleNamespace(parse=parse)), tmp_path / "a.jsonl", max_cost)

    def ask(claude, prompt):
        return asyncio.run(claude.parse(system="s", messages=[{"role": "user", "content": prompt}], output_format=tasks._Answer))

    first = client()
    assert ask(first, "one").parsed_output.finished == ask(client(), "one").parsed_output.finished == [1]
    assert len(asked) == 1 and first.cost == pytest.approx(0.10)
    limited = client(max_cost=0.05)
    ask(limited, "two")
    with pytest.raises(SystemExit):
        ask(limited, "three")
    assert ask(limited, "one").stop_reason == "end_turn"  # a saved one is still free
