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
import claude
import labels
import mail_agent
import pytest
import style
import tasks
import watch_mail
from anthropic import beta_async_tool
from evals import (harness, run_action_eval, run_everyday_eval, run_retrieval_eval, run_router_eval, run_style_eval, run_task_eval,
                   run_watch_eval)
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
        self.messages = self

    async def parse(self, **call):
        self.calls.append(call)
        wanted, asked = call["output_format"], call["messages"][-1]["content"]
        answer = {
            agent_search.Intent: lambda: {**agent_search._fallback(asked), "mode": "answer", "kind": "count" if len(asked) % 2 else "fact"},
            agent_search._Ranking: lambda: {"ids": []}, agent_search._Expected: lambda: {"expected": None},
            tasks._Answer: lambda: {"finished": [], "items": [TASK]}, tasks._Matches: lambda: {"same": []},
            watch_mail._Answer: lambda: {"matches": []},
            style._Note: lambda: {"lines": ["Short and friendly."]},
        }.get(wanted, lambda: {"yes": True, "why": "so"})()
        return SimpleNamespace(stop_reason="end_turn", parsed_output=wanted(**answer), usage=self.usage)

    @contextlib.asynccontextmanager
    async def stream(self, **call):
        self.calls.append(call)

        async def pieces():
            yield "It was moved."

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


@pytest.mark.parametrize("path", OLD_FILES, ids=lambda p: p.stem)
def test_the_answers_from_before_are_never_played(path):
    with pytest.raises(SystemExit, match=path.name):
        SavedAnswers(None, path, max_cost=1)


# ── The commands ──────────────────────────────────────────────────────────────

COMMANDS = {
    "everyday": (run_everyday_eval, []), "router": (run_router_eval, []), "tasks": (run_task_eval, []),
    "actions": (run_action_eval, []), "style": (run_style_eval, []), "watch": (run_watch_eval, ["mail", "chat"]),
}


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Runs a test as from the command line, with a stand-in for Claude, and returns the result it saves."""
    monkeypatch.setattr(harness, "RESULTS", tmp_path)

    def command(module, name: str, real, *args) -> dict:
        for app in (agent, agent_search, mail_agent, style, labels):
            monkeypatch.setattr(app, "_client", real)
        for app in (tasks, watch_mail):
            monkeypatch.setattr(app, "client", real)
        monkeypatch.setattr(sys, "argv", ["eval", *map(str, args)])
        module.main()
        return json.loads((tmp_path / f"{name}.json").read_text(encoding="utf-8"))

    def start(name: str, real, **files) -> dict:
        module, args = COMMANDS[name]
        if name == "style":  # it also needs the answers of the drafts without a note
            before = tmp_path / "actions.jsonl"
            if not before.exists():
                start("actions", Claude())
            args = ["--before", files.get("before", before)]
        return command(module, name, real, *args, "--split", "dev", "--answers", files.get("answers", tmp_path / f"{name}.jsonl"))

    start.command = command
    return start


@pytest.mark.parametrize("name", COMMANDS)
def test_a_second_run_is_free_and_a_new_model_gets_new_answers(monkeypatch, run, tmp_path, name):
    real = Claude()
    first = run(name, real)
    assert timedelta(0) <= datetime.now(UTC) - datetime.fromisoformat(first["run_at"]) < timedelta(minutes=5)
    assert {"git_commit", "uncommitted_changes"} < set(first) and first["options"]["split"] == "dev"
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


def test_the_facts_test_says_where_it_comes_from_too(monkeypatch, run, tmp_path):
    questions = [q for q in harness.load_questions() if "history" not in q][:20]
    monkeypatch.setattr(harness, "load_questions", lambda: questions)
    real = Claude()
    result = run.command(run_retrieval_eval, "facts", real, "--live", "--replies")
    assert result["mode"] == "live" and result["options"]["replies"] and result["claude"] == [LOW, MEDIUM]
    assert result["cost_usd"]["this_run"] == pytest.approx(len(real.calls) * 0.00015, abs=1e-4)
    assert [p.name for p in tmp_path.iterdir()] == ["facts.json"]  # it saves no answers yet

    # Without Claude it writes a file only if asked to, and never over the one above.
    run.command(run_retrieval_eval, "search", None, "--out", tmp_path / "search.json")
    free = json.loads((tmp_path / "search.json").read_text(encoding="utf-8"))
    assert free["mode"] == "offline" and "uncommitted_changes" in free and not {"claude", "cost_usd"} & set(free)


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
