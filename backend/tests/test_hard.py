"""The hard questions: what is checked about them, when they count, and which runs ask them. With a stand-in for Claude."""

import copy
import json
import subprocess
import sys

import agent
import agent_search
import mail_agent
import pytest
from evals import hard, harness, run_hard_eval, run_release, run_router_eval
from evals import run_everyday_eval as everyday
from test_saved_answers import Claude

main = harness.import_main()
ME = "alex.rivera@example.com"


def _moved(name: str, sender: str, address: str, old: tuple, new: tuple) -> tuple[list[dict], dict]:
    """Something that was moved, and the question that Sherlock answers with the old day."""
    emails = [{"id": f"{name}-{n}", "thread": f"t-{name}", "account": ME, "sent": f"2026-12-{day}T15:00Z", "from": f"{sender} <{address}>",
               "subject": f"Your {name} appointment", "labels": ["INBOX"], "text": text}
              for n, day, text in ((1, 20, f"The {name} appointment is on {old[0]}, {old[1]}."),
                                   (2, 23, f"We had to move your {name} appointment. The new day is {new[0]}, {new[1]}."))]
    return emails, {
        "id": f"hard-{name}", "mistake": "old date", "kind": "overview", "question": f"When is my {name} appointment?",
        "match": {"ids": [e["id"] for e in emails]}, "points": [[new[1].lower()]], "never": [old[1].lower()], "emails": [e["id"] for e in emails],
        "answer": f"On {new[0]}, {new[1]}.", "right": {"text": f"It was moved to {new[0]}, {new[1]}.", "shown": [f"{name}-2"]},
        "wrong": {"text": f"It is on {old[0]}, {old[1]}.", "shown": [f"{name}-1"]}}


SAMPLES = [("dentist", "Brightside Dental", "desk@brightside.example", ("Tuesday", "December 29"), ("Wednesday", "December 30")),
           ("garage", "Halden Garage", "service@halden.example", ("Monday", "December 28"), ("Thursday", "December 31")),
           ("optician", "Clearview", "hello@clearview.example", ("Tuesday", "January 5"), ("Friday", "January 8")),
           ("barber", "Oak Street Barber", "book@oakstreet.example", ("Saturday", "January 2"), ("Sunday", "January 3"))]
MADE = [_moved(*s) for s in SAMPLES]
EMAILS = [e for emails, _ in MADE for e in emails]
QUESTIONS = [{**q, "half": half} for (_, q), half in zip(MADE, ("known", "held back", "known", "held back"))]
RIGHT, WRONG = ({q["question"]: q[key]["text"] + " [1]" for q in QUESTIONS} for key in ("right", "wrong"))


class Sherlock(Claude):
    """Gives these replies to the hard questions, and always the same ones to all others."""

    def __init__(self, says: dict[str, str]):
        super().__init__()
        self.says = says

    async def parse(self, **call):
        answer = await super().parse(**call)
        if call["output_format"] is agent_search.Intent and call["messages"][-1]["content"] in self.says:
            answer.parsed_output.kind = "fact"  # so it takes the quick path, which cites the best email
        return answer

    def stream(self, **call):
        self.words = next((words for question, words in self.says.items() if question in str(call["messages"])), "It was moved.")
        return super().stream(**call)

    def asked(self, name: str) -> bool:
        return any(f"When is my {name} appointment?" in str(call["messages"]) for call in self.calls)


@pytest.fixture
def files(monkeypatch, tmp_path):
    """The hard questions in files of their own. Returns a function that writes them."""
    monkeypatch.setattr(hard, "QUESTIONS", tmp_path / "hard.jsonl")
    monkeypatch.setattr(hard, "EMAILS", tmp_path / "hard_emails.json")
    monkeypatch.setattr(harness, "RESULTS", tmp_path)

    def write(questions: list[dict] = QUESTIONS, emails: list[dict] = EMAILS) -> None:
        hard.EMAILS.write_text(json.dumps(emails), encoding="utf-8")
        hard.save(copy.deepcopy(questions))

    write()
    return write


@pytest.fixture
def run(monkeypatch, files):
    """Runs a command as from the command line. The owner answers its questions with `answers`, one after the other."""
    def command(module, *args: str, claude=None, answers: tuple = ()) -> list[str]:
        asked, left = [], iter(answers)
        monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or next(left))
        for part in (agent, agent_search, mail_agent):
            monkeypatch.setattr(part, "_client", claude)
        monkeypatch.setattr(sys, "argv", ["eval", *args])
        module.main()
        return asked

    return command


def counting(*names: str) -> None:
    """These questions were tried and approved."""
    questions, emails = hard.load(), hard.load_emails()
    for q in questions:
        if q["id"].removeprefix("hard-") in names:
            q |= {"tried": hard.version(q, emails), "same": 2, "approved": hard.version(q, emails)}
    hard.save(questions)


def question(name: str) -> dict:
    return next(q for q in hard.load() if q["id"] == f"hard-{name}")


def result(name: str) -> dict:
    return json.loads((harness.RESULTS / f"{name}.json").read_text(encoding="utf-8"))


# ── What is checked ───────────────────────────────────────────────────────────


def test_nothing_is_wrong_with_the_hard_questions():
    questions = hard.load()
    assert hard.problems(questions, hard.load_emails()) == []
    if len(questions) >= 5:
        assert {q["half"] for q in questions} == {"known", "held back"}
    if len(questions) >= 30:
        assert hard.in_one_half(questions) == []


def test_good_questions_have_no_problems(files):
    assert hard.problems(hard.load(), hard.load_emails()) == [] and hard.in_one_half(hard.load()) == []


@pytest.mark.parametrize(("where", "change", "says"), [
    ("question", {"id": "hard-garage"}, "two questions have this id"),
    ("question", {"answer": None}, "has no answer"),
    ("question", {"split": "dev"}, "unknown field split"),
    ("question", {"half": "secret"}, "unknown half"),
    ("question", {"emails": ["dentist-9"]}, "names no email, or one that doesn't exist"),
    ("question", {"emails": ["dentist-1"]}, "`emails` leaves out dentist-2"),
    ("question", {"points": [["december 24"]]}, "no email says december 24"),
    ("question", {"right": {"text": "It is on Thursday, December 30.", "shown": ["dentist-2"]}}, 'the right reply fails: "Thursday, December 30" is a Wednesday'),
    ("question", {"wrong": QUESTIONS[0]["right"]}, "the mistake isn't noticed"),
    ("question", {"emails": ["dentist-1", "dentist-2", "garage-1"]}, "in different halves, but with the same people or emails"),
    ("email", {"from": "Dana <dana@gmail.com>"}, "gmail.com could be a real address"),
    ("email", {"text": "See https://www.real-site.com/x"}, "www.real-site.com could be a real address"),
    ("email", {"sent": "2026-12-01T10:00Z"}, "outside the 14 days"),
    ("email", {"id": "garage-1"}, "two emails have this id"),
])
def test_each_problem_is_noticed(files, where, change, says):
    questions, emails = copy.deepcopy(QUESTIONS), copy.deepcopy(EMAILS)
    changed = questions[0] if where == "question" else emails[0]
    changed.update(change)
    for key in [k for k, v in changed.items() if v is None]:
        del changed[key]
    files(questions, emails)
    assert any(says in p for p in hard.problems(hard.load(), hard.load_emails()))


@pytest.mark.parametrize("q", QUESTIONS, ids=lambda q: q["id"])
def test_a_right_reply_passes_and_the_mistake_is_noticed(files, q):
    emails = hard.load_emails()
    assert everyday.score(q, hard.as_reply(q, q["right"]), emails)["passed"]
    assert everyday.score(q, hard.as_reply(q, q["wrong"]), emails)["failed"] == ["says it", "nothing wrong said"]


# ── When a question counts ────────────────────────────────────────────────────


def test_new_questions_are_tried_3_times_and_count_only_with_the_same_mistake(run, capsys):
    counting("garage")
    claude = Sherlock({**WRONG, QUESTIONS[2]["question"]: RIGHT[QUESTIONS[2]["question"]], QUESTIONS[3]["question"]: "I couldn't find that."})
    run(run_hard_eval, "--answers", str(harness.RESULTS / "hard.jsonl.answers"), "--new", claude=claude)
    said = capsys.readouterr().out
    assert (question("dentist")["same"], question("optician")["same"]) == (3, 0) and not claude.asked("garage")
    assert "hard-optician: the same mistake in 0 of 3 tries, so it does not count" in said and "It is on Tuesday, December 29." in said
    assert [(q["id"], len(q["tries"])) for q in result("hard-new")["questions"]] == [("hard-dentist", 3), ("hard-optician", 3), ("hard-barber", 3)]
    assert not (harness.RESULTS / "hard.json").exists()
    questions, emails = hard.load(), hard.load_emails()
    assert hard.fails(questions[0], emails) and not hard.counts(questions[0], emails)  # the owner didn't approve it yet


def test_the_owner_approves_each_question_with_its_emails_and_its_answer(run, capsys):
    counting("dentist", "garage", "optician")
    questions = hard.load()
    for q in questions[:3]:
        del q["approved"]
    hard.save(questions)
    asked = run(hard, "approve", answers=("yes", "no", "It could also be Monday", "yes"))
    said = capsys.readouterr().out
    assert "3 questions wait for you" in said and len(asked) == 4
    assert all(text in said for text in ("When is my dentist appointment?", "On Wednesday, December 30.", "The new day is Wednesday, December 30.",
                                         "Wednesday, December 23, 10:00 AM", "It is on Tuesday, December 29."))
    assert "barber" not in said  # it wasn't tried yet
    emails = hard.load_emails()
    assert [hard.counts(q, emails) for q in hard.load()] == [True, False, True, False]
    assert question("garage")["comment"] == "It could also be Monday"


def test_a_changed_question_has_to_be_tried_and_approved_again(files):
    counting("dentist", "garage", "optician", "barber")
    questions, emails = hard.load(), hard.load_emails()
    assert all(hard.counts(q, emails) for q in questions)
    questions[0]["points"].append(["11 am"])  # only a rule of the score
    questions[1]["answer"] = "On Thursday."
    questions[2]["question"] = "When do I see the optician?"
    next(e for e in emails if e["id"] == "barber-1")["text"] += " See you!"
    assert [hard.counts(q, emails) for q in questions] == [True, False, False, False]


def test_a_normal_run_never_asks_a_held_back_question(run, capsys):
    counting("dentist", "garage")
    claude = Sherlock(RIGHT)
    run(run_hard_eval, "--answers", str(harness.RESULTS / "answers.jsonl"), "--tries", "3", claude=claude)
    said = capsys.readouterr().out
    assert claude.asked("dentist") and not any(claude.asked(name) for name in ("garage", "optician", "barber"))
    assert "Left out: 1 held back until a release, 2 not tried yet" in said
    assert (result("hard")["summary"]["all"]["right"], result("hard")["tries"]) == (1, 3)
    run(run_hard_eval, "--answers", str(harness.RESULTS / "answers.jsonl"), "--tries", "3")
    assert result("hard")["cost_usd"]["this_run"] == 0

    run(hard, "known", "hard-garage")
    run(run_hard_eval, "--answers", str(harness.RESULTS / "answers.jsonl"), claude=claude)
    assert claude.asked("garage")
    with pytest.raises(SystemExit, match="no held-back question hard-garage"):
        run(hard, "known", "hard-garage")


def test_nothing_is_asked_without_a_question_that_counts_or_with_a_problem(run, files):
    with pytest.raises(SystemExit, match="no hard question to ask"):
        run(run_hard_eval, "--answers", "a.jsonl")
    files(QUESTIONS, [{**EMAILS[0], "from": "Dana <dana@gmail.com>"}, *EMAILS[1:]])
    for module, args in ((run_hard_eval, ("--answers", "a.jsonl", "--new")), (run_release, ())):
        with pytest.raises(SystemExit, match="gmail.com could be a real address"):
            run(module, *args)


# ── The release run ───────────────────────────────────────────────────────────


@pytest.fixture
def release(monkeypatch, run, tmp_path):
    """A release run with a few of the old questions. Its last result is in a git repo of its own."""
    some, other = everyday.load_questions()[:4], [q for q in harness.load_questions() if "history" not in q][:6]
    for module in (everyday, run_router_eval):
        monkeypatch.setattr(module, "load_questions", lambda: some)
    monkeypatch.setattr(harness, "load_questions", lambda: other)
    monkeypatch.setattr(run_router_eval.run_action_eval, "load_questions", list)
    monkeypatch.chdir(tmp_path)

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b.example", *args], check=True, capture_output=True)

    def start(claude, *args: str, answer: str = "yes") -> list[str]:
        return run(run_release, *args, claude=claude, answers=(answer,))

    def commit() -> None:
        """Commit the result, and forget the answers, as if the instructions had changed."""
        git("add", "release.json"), git("commit", "-m", "release")
        (tmp_path / "release.jsonl").unlink()

    git("init")
    start.commit = commit
    return start


def test_a_release_asks_everything_3_times_after_a_yes(release, capsys):
    counting("dentist", "garage", "optician")
    claude = Sherlock({**RIGHT, QUESTIONS[1]["question"]: WRONG[QUESTIONS[1]["question"]]})
    asked = release(claude, answer="no")
    assert "Ask all chat questions and 3 hard ones, 3 times each? This costs about $0.94, and stops at $1.20." in asked[0]
    assert not claude.calls and not (harness.RESULTS / "release.json").exists()

    release(claude)
    said, saved = capsys.readouterr().out, result("release")
    assert "Left out: 1 not tried yet" in said and not claude.asked("barber")
    assert {name: s["of"] for name, s in saved["summary"].items()} == {"regular": 10, "paths": 10, "known": 2, "held back": 1}
    assert saved["summary"]["known"]["right"] == 2 and saved["summary"]["held back"]["right"] == 0
    assert all(len(q["tries"]) == 3 and all("text" in t for t in q["tries"]) for q in saved["questions"])
    assert "held back: 0/1" in said and "95% sure" in said and "0/3  hard-garage" in said and "nothing to compare with" in said
    assert saved["moved"] == [] and saved["compared_with"] is None

    asked = release(None)  # a second time it is free
    assert "saved already cost nothing" in asked[0] and result("release")["cost_usd"]["this_run"] == 0


def test_a_release_stops_at_its_limit_and_goes_on_later(release):
    counting("dentist")
    alone = Sherlock(RIGHT)
    release(alone)
    (harness.RESULTS / "release.json").unlink(), (harness.RESULTS / "release.jsonl").unlink()
    first, second = Sherlock(RIGHT), Sherlock(RIGHT)
    with pytest.raises(SystemExit, match="Run it again to go on"):
        release(first, "--max-cost", str(len(alone.calls) * 0.00015 / 2))
    assert not (harness.RESULTS / "release.json").exists()
    release(second)
    assert len(first.calls) + len(second.calls) == len(alone.calls)


def test_a_release_is_compared_with_the_one_before_and_moves_what_is_no_longer_hard(release, capsys):
    counting("dentist", "garage", "optician", "barber")
    names = ("dentist", "garage", "optician", "barber")
    by_name = dict(zip(names, (q["question"] for q in QUESTIONS)))
    release(Sherlock({**RIGHT, by_name["garage"]: WRONG[by_name["garage"]]}))
    assert not any("moved" in q for q in hard.load())  # one release isn't enough
    release.commit()
    capsys.readouterr()

    # The same answers again aren't a second release.
    release(Sherlock({**RIGHT, by_name["garage"]: WRONG[by_name["garage"]]}))
    assert result("release")["compared_with"] is None and not any("moved" in q for q in hard.load())

    (harness.RESULTS / "release.jsonl").unlink()
    capsys.readouterr()
    release(Sherlock({q: f"{words} Yes." for q, words in {**RIGHT, by_name["optician"]: WRONG[by_name["optician"]]}.items()}))
    said, saved = capsys.readouterr().out, result("release")
    assert saved["compared_with"] and all(s["verdict"] == "no clear difference" for s in saved["summary"].values())
    assert saved["moved"] == ["hard-dentist", "hard-barber"]  # garage was wrong then, optician is wrong now
    assert "Moved to the regular set, after two releases without a mistake: hard-dentist, hard-barber" in said
    assert [hard.now_in(q) for q in hard.load()] == ["regular", "held back", "known", "regular"]

    # From now on it is asked in normal runs, and counts in the regular set.
    release(None)
    assert {q["id"]: q["set"] for q in result("release")["questions"] if q["test"] == "hard"} == {
        "hard-dentist": "regular", "hard-garage": "held back", "hard-optician": "known", "hard-barber": "regular"}


def test_a_short_run_is_no_release_but_saves_its_answers_for_one(release):
    short, full = Sherlock(RIGHT), Sherlock(RIGHT)
    assert "1 times each" in release(short, "--tries", "1")[0] and not (harness.RESULTS / "release.json").exists()
    assert result("release-short")["tries"] == 1 and all(len(q["tries"]) == 1 for q in result("release-short")["questions"])
    release(full)
    assert len(full.calls) == 2 * len(short.calls) and result("release")["tries"] == 3


def test_a_release_can_ask_the_same_with_cases_turned_on(release, capsys):
    counting("dentist", "garage", "optician", "barber")
    without, turned_on = Sherlock(RIGHT), Sherlock({q: f"{words} Yes." for q, words in RIGHT.items()})
    release(without)
    release.commit()
    asked = release(turned_on, "--cases")
    assert "3 times each, with cases turned on?" in asked[0]

    def about_cases(claude) -> set[bool]:
        """Whether the calls that choose the path, and the agent's calls, name the user's job applications."""
        return {"get_cases" in str(call) or "job applications" in str(call["system"]) for call in claude.calls
                if call.get("output_format") is agent_search.Intent or "tools" in call}

    assert about_cases(without) == {False} and about_cases(turned_on) == {True}
    saved = result("release-cases")
    assert saved["compared_with"] == result("release")["run_at"] and saved["options"] == {"cases": True}
    assert set(saved["summary"]) == set(result("release")["summary"]) and saved["moved"] == []
    assert not any("moved" in q for q in hard.load())  # it isn't a second release


@pytest.mark.parametrize(("now_right", "verdict"), [(range(6), "better"), (range(5), "no clear difference"), ((), "no clear difference")])
def test_each_set_gets_its_own_verdict(now_right, verdict):
    def asked(right) -> list[dict]:
        return [{"id": f"q{n}", "question": "?", "about": f"t{n}", "test": "hard", "set": "known", "tries": [{"passed": n in right, "failed": []}] * 3}
                for n in range(8)]

    before = {"questions": asked(()), "rules": run_release.RULES, "run_at": "then"}
    assert run_release.compared(asked(now_right), before) == verdict
    assert run_release.compared([*asked(now_right), {**asked(())[0], "id": "new"}], before) == f"{verdict} (only 8 of 9 were asked then)"


def test_the_old_questions_are_the_regular_set():
    assert len(everyday.load_questions()) + len(harness.load_questions()) == 213
