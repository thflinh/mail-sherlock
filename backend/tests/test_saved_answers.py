"""A saved answer belongs to one model and its settings, and every result says where it comes from."""

import asyncio
import contextlib
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import agent
import agent_search
import case_mail
import claude
import labels
import mail_agent
import pytest
import style
import tasks
import watch_mail
from anthropic import beta_async_tool
from evals import (compare_results, harness, run_action_eval, run_case_eval, run_everyday_eval, run_facts_eval, run_retrieval_eval,
                   run_router_eval, run_style_eval, run_task_eval, run_watch_eval)
from evals.run_task_eval import SavedAnswers
from pydantic import create_model
from test_mail_agent import FakeClaude, text

harness.import_main()
LOW, MEDIUM = ({"model": "claude-haiku-5-5", "output_config": {"effort": effort}} for effort in ("low", "medium"))
TASK = {"kind": "task", "email": 1, "quote": "Hi Alex", "what": "Answer them", "why": None, "date_words": None, "due": "2026-12-28", "time": None, "replaces": None}
OLD_FILES = sorted((harness.EVALS_DIR / "results").glob("2026-*.jsonl"))


class Claude(FakeClaude):
    """Answers every call of the app. Half of the questions take the quick path, and the others go to the agent."""

    usage = SimpleNamespace(input_tokens=1000, output_tokens=100)

    def __init__(self):
        super().__init__([text("I found 6 emails.")])
        self.messages, self.words = self, "It was moved."

    async def parse(self, **call):
        self.calls.append(call)
        wanted, asked = call["output_format"], call["messages"][-1]["content"]
        answer = {
            agent_search.Intent: lambda: {**agent_search._fallback(asked), "mode": "answer", "kind": "count" if len(asked) % 2 else "fact"},
            agent_search._Ranking: lambda: {"ids": []}, agent_search._Expected: lambda: {"expected": None},
            tasks._Answer: lambda: {"finished": [], "items": [TASK]}, tasks._Matches: lambda: {"same": []}, tasks._Ends: lambda: {"over": []},
            watch_mail._Answer: lambda: {"matches": []}, case_mail._Answer: lambda: {"news": []},
            style._Note: lambda: {"lines": ["Short and friendly."]},
        }.get(wanted, lambda: {"yes": True, "why": "so"})()
        return SimpleNamespace(stop_reason="end_turn", parsed_output=wanted(**answer), usage=self.usage)

    @contextlib.asynccontextmanager
    async def stream(self, **call):
        self.calls.append(call)

        async def pieces():
            yield self.words

        async def final():
            return SimpleNamespace(stop_reason="end_turn", usage=self.usage)

        yield SimpleNamespace(text_stream=pieces(), get_final_message=final)


# ── When an answer is used again ──────────────────────────────────────────────


@beta_async_tool
async def list_emails(day: str) -> str:
    """The emails of a day."""


@beta_async_tool
async def list_all_emails(day: str) -> str:
    """The emails of a day."""


YES, WHY = {"yes": (bool, True)}, {"why": (str, "")}
FORMAT = create_model("Reply", **YES, **WHY)
CALL = {**LOW, "max_tokens": 100, "system": "Be brief.", "messages": [{"role": "user", "content": "Did it come?"}]}
WAYS = {"parse": {**CALL, "output_format": FORMAT}, "stream": CALL, "tools": {**CALL, "tools": [list_emails]}}


async def _ask(saved: SavedAnswers, way: str, call: dict):
    if way == "parse":
        return await saved.messages.parse(**call)
    if way == "stream":
        async with saved.messages.stream(**call) as stream:
            return [piece async for piece in stream.text_stream]
    runner = saved.beta.messages.tool_runner(**call, max_iterations=1, thread=False, stream=True)
    return [(await stream.get_final_message()).content async for stream in runner]


@pytest.mark.parametrize(("way", "change"), [
    *((way, change) for way in WAYS for change in (
        {"model": "claude-new"}, {"output_config": {"effort": "medium"}}, {"max_tokens": 200}, {"system": "Be kind."},
        {"messages": [{"role": "user", "content": "Did it come today?"}]})),
    ("parse", {"output_format": create_model("Reply", **YES)}),
    ("parse", {"output_format": create_model("Reply", **WHY, **YES)}),  # Claude fills in the fields in their order
    ("tools", {"tools": [list_all_emails]}),
    ("tools", {"tool_choice": {"type": "none"}}),
], ids=lambda v: v if isinstance(v, str) else next(iter(v)))
def test_an_answer_is_used_again_only_if_everything_sent_is_the_same(monkeypatch, tmp_path, way, change):
    monkeypatch.setitem(run_task_eval.PRICES, "claude-new", run_task_eval.PRICES[LOW["model"]])

    def ask(call: dict) -> int:
        """How many times Claude is asked, in a run of its own."""
        real = Claude()
        asyncio.run(_ask(SavedAnswers(real, tmp_path / "answers.jsonl", max_cost=1), way, call))
        return len(real.calls)

    changed = {**WAYS[way], **change}
    assert [ask(WAYS[way]), ask(WAYS[way]), ask(changed), ask(changed), ask(WAYS[way])] == [1, 0, 1, 0, 0]


def test_a_model_without_a_price_is_never_asked(tmp_path):
    """Otherwise the cost limit would count with the price of another model."""
    real = Claude()
    with pytest.raises(SystemExit, match="claude-new"):
        asyncio.run(_ask(SavedAnswers(real, tmp_path / "answers.jsonl", max_cost=1), "stream", {**CALL, "model": "claude-new"}))
    assert not real.calls


def test_cached_tokens_count_with_their_own_price(tmp_path):
    real = Claude()
    real.usage = SimpleNamespace(input_tokens=0, output_tokens=0, cache_creation_input_tokens=1_000_000, cache_read_input_tokens=10_000_000)
    saved = SavedAnswers(real, tmp_path / "answers.jsonl", max_cost=1)
    asyncio.run(_ask(saved, "stream", CALL))
    assert saved.cost == saved.price == pytest.approx(0.125 + 0.10)


@pytest.mark.parametrize("path", OLD_FILES, ids=lambda p: p.stem)
def test_the_answers_from_before_are_never_played(path):
    with pytest.raises(SystemExit, match=path.name):
        SavedAnswers(None, path, max_cost=1)


# ── The commands ──────────────────────────────────────────────────────────────

DEV = ["--split", "dev"]
COMMANDS = {
    "everyday": (run_everyday_eval, DEV), "router": (run_router_eval, DEV), "facts": (run_facts_eval, []), "tasks": (run_task_eval, DEV),
    "actions": (run_action_eval, DEV), "style": (run_style_eval, DEV), "watch": (run_watch_eval, ["mail", "chat", *DEV]),
    "cases": (run_case_eval, ["mail", "chat", *DEV]),
}
CHAT_TESTS = ("everyday", "router", "facts")


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Runs a test as from the command line, with a stand-in for Claude, and returns the result it saves."""
    monkeypatch.setattr(harness, "RESULTS", tmp_path)
    # Some of the questions about facts. The stand-in finds no list, so there are no follow-ups on one.
    facts = [q for q in harness.load_questions() if "history" not in q][:30]
    monkeypatch.setattr(run_facts_eval.harness, "load_questions", lambda: facts)

    def command(module, name: str, real, *args) -> dict:
        for app in (agent, agent_search, mail_agent, style, labels):
            monkeypatch.setattr(app, "_client", real)
        for app in (tasks, watch_mail, case_mail):
            monkeypatch.setattr(app, "client", real)
        monkeypatch.setattr(sys, "argv", ["eval", *map(str, args)])
        module.main()
        return json.loads((tmp_path / f"{name}.json").read_text(encoding="utf-8"))

    def start(name: str, real, extra: tuple = (), **files) -> dict:
        module, args = COMMANDS[name]
        if name == "style":  # it also needs the answers of the drafts without a note
            before = tmp_path / "actions.jsonl"
            if not before.exists():
                start("actions", Claude())
            args = ["--before", files.get("before", before), *args]
        return command(module, name, real, *args, *extra, "--answers", files.get("answers", tmp_path / f"{name}.jsonl"))

    start.command = command
    return start


@pytest.mark.parametrize("name", COMMANDS)
def test_a_second_run_is_free_and_a_new_model_gets_new_answers(monkeypatch, run, tmp_path, name):
    real = Claude()
    first = run(name, real)
    assert timedelta(0) <= datetime.now(UTC) - datetime.fromisoformat(first["run_at"]) < timedelta(minutes=5)
    assert {"git_commit", "uncommitted_changes"} < set(first) and first["options"].get("split", "dev") == "dev"
    assert first["claude"] == ([LOW] if name in ("router", "tasks") else [LOW, MEDIUM])
    # 1000 tokens in and 100 out for each call. An answer that is used twice in a run is paid for once.
    price = first["cost_usd"]
    assert price["this_run"] == pytest.approx(len(real.calls) * 0.00015, abs=1e-4) and price["this_run"] <= price["all_answers"] < 1.1 * price["this_run"]

    if name == "tasks":
        shown = [i for c in first["conversations"] for i in c["shown"]]
        assert shown and all((i["what"], i["due"]) == ("Answer them", "2026-12-28") for i in shown)

    second = run(name, None)
    assert second["cost_usd"] == {"all_answers": price["all_answers"], "this_run": 0}
    where_from = {"run_at": "", "cost_usd": ""}
    assert {**second, **where_from} == {**first, **where_from}

    monkeypatch.setitem(run_task_eval.PRICES, "claude-new", {"input_tokens": 0.20e-6, "output_tokens": 1.00e-6})  # twice as much
    for settings in (claude.SETTINGS, mail_agent._SETTINGS):
        monkeypatch.setitem(settings, "model", "claude-new")
    if name == "style":
        run("actions", Claude())
    new = Claude()
    third = run(name, new)
    assert len(new.calls) == len(real.calls) and [c["model"] for c in third["claude"]] == ["claude-new"] * len(first["claude"])
    assert third["cost_usd"] == {k: pytest.approx(2 * n, abs=2e-4) for k, n in price.items()}
    assert {p.name for p in tmp_path.glob("*.json")} == {f"{name}.json", *(["actions.json"] if name == "style" else [])}


@pytest.mark.parametrize("name", CHAT_TESTS)
def test_each_try_gets_its_own_answer_and_a_stopped_run_goes_on(run, tmp_path, capsys, name):
    class Counting(Claude):
        def stream(self, **call):
            self.words = f"Reply {len(self.calls)}."
            return super().stream(**call)

    alone = Claude()
    run(name, alone)
    (tmp_path / f"{name}.jsonl").unlink()

    # It stops at the limit, and has saved what it paid for.
    started, limit = Counting(), len(alone.calls) * 1.5 * 0.00015
    with pytest.raises(SystemExit, match=r"this run has cost \$0\.0\d+\. Run it again to go on"):
        run(name, started, extra=("--tries", 3, "--max-cost", limit))
    saved = (tmp_path / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(saved) == len(started.calls) and limit <= len(saved) * 0.00015 < 1.1 * limit
    went_on = Counting()
    result = run(name, went_on, extra=("--tries", 3))
    assert len(started.calls) + len(went_on.calls) == 3 * len(alone.calls)
    assert f"This run cost ${len(went_on.calls) * 0.00015:.4f}" in capsys.readouterr().out

    assert (result["test"], result["tries"], result["rules"]) == (name, 3, COMMANDS[name][0].RULES) and result["summary"]["all"]["of"] == len(result["questions"])
    for q in result["questions"]:
        assert len(q["tries"]) == 3 and {"id", "question", "about"} < set(q) and all({"passed", "failed", "text"} < set(t) for t in q["tries"])
    if name != "router":
        written = [{t["text"] for t in q["tries"]} for q in result["questions"] if q["tries"][0]["text"].startswith("Reply")]
        assert written and all(len(texts) == 3 for texts in written)

    again = run(name, None, extra=("--tries", 3))
    assert again["questions"] == result["questions"] and again["cost_usd"]["this_run"] == 0
    assert run(name, None)["tries"] == 1  # the first try is the same as a single one


def test_a_result_can_be_compared_with_one_of_the_same_test(monkeypatch, run, tmp_path, capsys):
    for name in ("router", "facts"):
        run(name, Claude())
    for other, says in (("facts", "0 better, 0 worse, 30 the same: no clear difference"), ("router", None)):
        monkeypatch.setattr(sys, "argv", ["compare", str(tmp_path / f"{other}.json"), str(tmp_path / "facts.json")])
        if says:
            compare_results.main()
            assert says in capsys.readouterr().out
        else:
            with pytest.raises(SystemExit, match="two different tests"):
                compare_results.main()


@pytest.mark.parametrize(("name", "option"), [*((name, "answers") for name in COMMANDS), ("style", "before")])
def test_a_run_with_old_answers_stops_before_it_asks(run, name, option):
    old = OLD_FILES[0]
    content, real = old.read_bytes(), Claude()
    with pytest.raises(SystemExit, match=old.name):
        run(name, real, **{option: old})
    assert not real.calls and old.read_bytes() == content


def test_the_router_test_compares_with_old_and_new_results(run, tmp_path, capsys):
    run("router", Claude())
    old = next((harness.EVALS_DIR / "results").glob("2026-*-watch-router.json"))
    for before, different in ((tmp_path / "router.json", "0\n"), (old, "")):  # the old one is only a list, without a head
        run.command(run_router_eval, "router", None, "--split", "dev", "--answers", tmp_path / "router.jsonl", "--before", before)
        assert f"understood differently than in {before.name}: {different}" in capsys.readouterr().out


def test_the_search_test_asks_nothing_and_writes_only_if_asked_to(run, tmp_path):
    run.command(run_retrieval_eval, "search", None, "--out", tmp_path / "search.json")
    free = json.loads((tmp_path / "search.json").read_text(encoding="utf-8"))
    assert "uncommitted_changes" in free and not {"claude", "cost_usd"} & set(free)
    assert "=" in "\n".join(compare_results.compare(free, free))
    assert [p.name for p in tmp_path.iterdir()] == ["search.json"]


def test_the_check_fails_only_if_a_right_question_is_now_wrong(monkeypatch, run, tmp_path, capsys):
    saved = tmp_path / "search.json"
    with pytest.raises(SystemExit, match="There is no saved result"):
        run.command(run_retrieval_eval, "search", None, "--check")
    run.command(run_retrieval_eval, "search", None, "--out", saved)
    right = json.loads(saved.read_text(encoding="utf-8"))
    wrong_now, right_now = ([q["id"] for q in right["questions"] if q["passed"] == passed] for passed in (False, True))
    capsys.readouterr()

    def check_against(**changed: bool) -> str:
        """As if these questions had another outcome when the result was saved."""
        questions = [{**q, "passed": changed.get(q["id"], q["passed"])} for q in right["questions"]]
        saved.write_text(json.dumps({**right, "questions": questions}), encoding="utf-8")
        run.command(run_retrieval_eval, "search", None, "--check")
        return capsys.readouterr().out

    assert wrong_now and "right in the saved result: 0" in check_against()  # those that were wrong before don't matter
    assert f"Newly right: 1\n  {right_now[0]}" in check_against(**{right_now[0]: False})
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(SystemExit) as stopped:
        check_against(**{wrong_now[0]: True, right_now[0]: False})
    said = capsys.readouterr().out
    assert stopped.value.code == 1 and f"Now wrong, but right in the saved result: 1\n  {wrong_now[0]}" in said
    assert f"::error title=Now wrong, but right in the saved result::{wrong_now[0]}" in said and f"::notice title=Newly right::{right_now[0]}" in said


# ── The version of the code ───────────────────────────────────────────────────


def test_a_result_says_if_the_code_had_changes(monkeypatch, tmp_path):
    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b.example", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    results = tmp_path / "backend" / "evals" / "results"
    results.mkdir(parents=True)
    monkeypatch.setattr(harness, "EVALS_DIR", results.parent)
    assert (harness.started()["git_commit"], harness.started()["uncommitted_changes"]) == (None, None)  # not known without git

    code = tmp_path / "backend" / "chat.py"
    code.write_text("one")
    git("init"), git("add", "."), git("commit", "-m", "one")
    commit = git("rev-parse", "--short", "HEAD").strip()
    assert (harness.started()["git_commit"], harness.started()["uncommitted_changes"]) == (commit, False)
    # The answers that the run itself saves, and files that the server doesn't use, change no score.
    (results / "everyday.jsonl").write_text("{}")
    (tmp_path / "README.md").write_text("new")
    assert harness.started()["uncommitted_changes"] is False
    code.write_text("two")
    assert harness.started()["uncommitted_changes"] is True
    git("checkout", "."), (tmp_path / "backend" / "new.py").write_text("three")
    assert harness.started()["uncommitted_changes"] is True
