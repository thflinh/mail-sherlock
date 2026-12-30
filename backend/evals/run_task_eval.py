"""Task evaluation: does the app find what the user has to do in the test conversations?

Run from backend/:
    python -m evals.run_task_eval --answers evals/results/tasks.jsonl --split dev
    python -m evals.run_task_eval --answers evals/results/tasks.jsonl

This calls Claude with the key in backend/.env and costs money, about $0.17 for all of it. It sends
only the synthetic emails. Every answer is added to the --answers file and used again if everything
sent is the same, also the model, so scoring a finished run again is free. It stops at --max-cost.
The result is written to evals/results/tasks.json.

Each conversation goes through `tasks.check_new_mail` in two ways:
- step by step: every email is checked when it arrives, so later ones have to finish or move tasks
- first sync: the whole mailbox is checked at TASK_NOW, one conversation after the other, so what is
  found is also compared with the items of the others

The mailboxes in reminders.json go through both ways too (--split reminders for only these), and so do
those in endings.json (--split endings-dev, endings-heldout, or endings-fresh).

An item is matched to an answer in tasks.jsonl by its email and quote. It's wrong if it matches none
that is open at that moment, repeats one, or stays open after an email that ends it.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import contextvars
import hashlib
import importlib
import json
import re
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2
from mongomock_motor import AsyncMongoMockClient

from evals import harness

# Dollars per token. "input_tokens" leaves out what is saved for the next round of the agent, and what is read from there.
PRICES = {"claude-haiku-5-5": {"input_tokens": 0.10e-6, "output_tokens": 0.50e-6,
                               "cache_creation_input_tokens": 0.125e-6, "cache_read_input_tokens": 0.01e-6}}
# What a call is about, and the caching, which only changes the price. Everything else in it is the model and its settings.
_CONTENT = {"system", "messages", "output_format", "tools", "tool_choice", "max_tokens", "cache_control"}
TRY = contextvars.ContextVar("try", default=1)  # which try the calls belong to, when each question is asked several times
SPLITS = ("dev", "heldout", "fresh")
REMINDERS = "reminders"
ENDINGS = {f"endings-{split}": split for split in SPLITS}
AT_ONCE = 5
LONGEST_PROMPT = 8000  # characters
SAME_WORDS = 0.5  # share of the shorter quote's words that the other one has too


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class SavedAnswers:
    """Stands in for the Claude client: plays the answers in the file, and asks for the others."""

    def __init__(self, client, path: Path, max_cost: float):
        self.client, self.path, self.max_cost, self.messages = client, path, max_cost, self
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        answers = [json.loads(line) for line in lines]
        if not all("call" in a for a in answers):
            raise SystemExit(f"Stopped before asking Claude: the answers in {path} don't say which model they come from, "
                             "so they can't be used again. Name a new file.")
        self.saved = {a["call"]: a for a in answers}
        self.cost = 0.0  # of this run
        self.price = 0.0  # of all answers it used, also those that were paid for in an earlier run
        self.used: list[dict] = []
        self.prices: dict[str, list[float]] = defaultdict(list)  # of each answer, by its format
        self.settings: list[dict] = []  # each model and its settings that was used
        # The tool runner of the library needs a real client. This one gets the saved answers instead of a network.
        self.beta = anthropic.AsyncAnthropic(
            api_key="none", max_retries=0, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self._send))).beta

    async def _answer(self, call: dict, ask) -> dict:
        """The saved answer to this call. `ask` gets a new one, as (response, answer)."""
        messages = call["messages"]
        prompt = messages[0]["content"] if len(messages) == 1 else json.dumps(messages, ensure_ascii=False)
        # The hash is of everything that is sent. Its keys aren't sorted, because Claude fills in the fields of an
        # answer in their order, so another order can give another answer.
        sent = {k: v.model_json_schema() if k == "output_format" else v for k, v in call.items()}
        if TRY.get() > 1:  # every try gets an answer of its own
            sent["try"] = TRY.get()
        key = _hash(json.dumps(sent, ensure_ascii=False))
        settings = {k: v for k, v in call.items() if k not in _CONTENT}
        price = PRICES.get(call["model"])
        if not price:  # an exception of another kind would look to the app as if Claude were down
            raise SystemExit(f"Stopped before asking {call['model']}: add its price to PRICES in evals/run_task_eval.py")
        if key not in self.saved:
            if self.cost >= self.max_cost:
                raise SystemExit(f"Stopped: this run has cost ${self.cost:.3f}. Run it again to go on, the answers so far are saved.")
            response, answer = await ask()
            usage = {k: getattr(response.usage, k, None) or 0 for k in price}
            self.cost += sum(usage[k] * price[k] for k in price)
            # The settings and the prompt are only for people who read the file. A prompt with whole emails in it stays out.
            self.saved[key] = {"call": key, "settings": settings, "prompt": prompt if len(prompt) <= LONGEST_PROMPT else _hash(prompt),
                               "stop_reason": response.stop_reason, "answer": answer, "usage": usage}
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(self.saved[key], ensure_ascii=False) + "\n")
        usage = self.saved[key]["usage"]
        self.used.append(usage)
        cost = sum(usage.get(k, 0) * price[k] for k in price)  # answers from before the caching have fewer counts
        self.price += cost
        self.prices[getattr(call.get("output_format"), "__name__", "")].append(cost)
        if settings not in self.settings:
            self.settings.append(settings)
        return self.saved[key]

    async def parse(self, **call):
        async def ask():
            response = await self.client.messages.parse(**call)
            return response, response.parsed_output.model_dump(mode="json") if response.parsed_output else None

        saved = await self._answer(call, ask)
        answer = call["output_format"].model_validate(saved["answer"]) if saved["answer"] else None
        return SimpleNamespace(stop_reason=saved["stop_reason"], parsed_output=answer)

    @contextlib.asynccontextmanager
    async def stream(self, **call):
        """A written reply. It arrives in one piece."""
        async def ask():
            async with self.client.messages.stream(**call) as stream:
                text = "".join([piece async for piece in stream.text_stream])
                return await stream.get_final_message(), text

        saved = await self._answer(call, ask)

        async def text_stream():
            yield saved["answer"]

        async def get_final_message():
            return SimpleNamespace(stop_reason=saved["stop_reason"])

        yield SimpleNamespace(text_stream=text_stream(), get_final_message=get_final_message)

    async def _send(self, request: httpx2.Request) -> httpx2.Response:
        """One request of the tool runner. The reply arrives as a stream, with each text in one piece."""
        call = json.loads(request.content)
        assert call.pop("stream") and "thread" not in call

        async def ask():
            response = await self.client.beta.messages.create(**call)
            return response, response.to_dict()["content"]

        saved = await self._answer(call, ask)
        events: list[dict] = [{"type": "message_start", "message": {
            "id": "msg", "type": "message", "role": "assistant", "model": call["model"], "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": {**saved["usage"], "output_tokens": 0}}}]
        for i, block in enumerate(saved["answer"]):
            text = block["text"] if block["type"] == "text" else None
            events.append({"type": "content_block_start", "index": i, "content_block": {**block, "text": ""} if text else block})
            if text:
                events.append({"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": text}})
            events.append({"type": "content_block_stop", "index": i})
        events += [{"type": "message_delta", "delta": {"stop_reason": saved["stop_reason"], "stop_sequence": None},
                    "usage": {"output_tokens": saved["usage"]["output_tokens"]}}, {"type": "message_stop"}]
        return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                               text="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events))


async def replay(main, emails: list[dict], *, step_by_step: bool) -> list[dict]:
    """Check some conversations. Returns, for each check, which emails had arrived and the items then saved."""
    tasks = importlib.import_module("tasks")
    db = AsyncMongoMockClient()["task_eval"]
    address = emails[0]["account"]
    account = {"_id": 1, "email": address, "owner_session": harness.SESSION_ID}
    # The user's name comes from mail they sent, which not every test conversation has.
    await db["emails"].insert_one({"owner_session": harness.SESSION_ID, "sender": f"Alex Rivera <{address}>"})
    checks = []
    for batch in [[e] for e in emails] if step_by_step else [emails]:
        for e in batch:
            doc = main._raw_message_to_doc(harness.to_gmail_message(e, harness.TASK_NOW), address)
            await db["emails"].insert_one({**doc, "owner_session": harness.SESSION_ID})
        now = harness.TASK_NOW - timedelta(days=batch[-1]["age_days"]) + timedelta(minutes=1) if step_by_step else harness.TASK_NOW
        await tasks.check_new_mail(db, account, now=now)
        items = await db["tasks"].find({}).sort("created_at", 1).to_list(length=None)
        checks.append({"arrived": [e["id"] for e in emails[: emails.index(batch[-1]) + 1]], "now": now, "items": items})
    return checks


def _overlap(item: dict, answer: dict) -> float:
    words = set(re.findall(r"\w+", item["quote"].casefold()))
    best = 0.0
    for email_id, quote in answer["quotes"]:
        theirs = set(re.findall(r"\w+", quote.casefold()))
        if email_id == item["email_id"] and words:
            best = max(best, len(words & theirs) / min(len(words), len(theirs)))
    return best


def _group(item: dict) -> str:
    """Tasks and appointments are shown together, so only "waiting" has to be told apart."""
    return "waiting" if item["kind"] == "waiting" else "todo"


def date_is_right(item: dict, answer: dict) -> bool:
    return item["due"] in answer.get("due", [None])


def _ended_elsewhere(item: dict, conversation: list[str]) -> str | None:
    """The email from another conversation that closed the item, or that it asks about. In tasks.jsonl nothing ends that way."""
    email = item["closed"]["email"] if "closed" in item else item.get("question")
    return email["email_id"] if email and email["email_id"] not in conversation else None


def score(answers: dict, checks: list[dict]) -> dict:
    """Compare the items after each check with the answers that were open then."""
    known = [{**a, "kind": "appointment" if "kind" in a else "task"} for a in answers["tasks"]]
    known += [{**a, "kind": "waiting"} for a in answers["waiting"]]

    def is_open(answer: dict, check: dict) -> bool:
        return answer["quotes"][0][0] in check["arrived"] and answer.get("ended_by") not in check["arrived"]

    def in_the_past(answer: dict, check: dict) -> bool:
        return any(answer.get("due", [])) and all(d < f"{check['now']:%Y-%m-%d}" for d in answer["due"] if d)

    match: dict[str, int | None] = {}  # item -> the answer it's for
    problems: dict[str, str] = {}
    found: dict[int, dict] = {}
    for check in checks:
        shown = defaultdict(list)
        for item in check["items"]:
            if item["_id"] not in match:
                fits = [(_overlap(item, a), a["kind"] == item["kind"], date_is_right(item, a), -n)
                        for n, a in enumerate(known) if _group(a) == _group(item) and is_open(a, check)]
                best = max(fits, default=(0, 0, 0, 0))
                match[item["_id"]] = -best[3] if best[0] >= SAME_WORDS else None
            n = match[item["_id"]]
            if n is None:
                problems[item["_id"]] = "not in the answers"
            elif item["status"] == "open":
                shown[n].append(item)
        for n, items in shown.items():
            if not is_open(known[n], check):
                if known[n].get("maybe_ended_by") not in check["arrived"]:
                    problems.update((i["_id"], "still open after it ended") for i in items)
                continue
            found.setdefault(n, items[0])
            problems.update((i["_id"], "repeats another one") for i in items[1:])

    # Something that was already over at the first check is right to show and right to leave out.
    first_seen = {n: next((c for c in checks if is_open(a, c)), None) for n, a in enumerate(known)}
    needed = [n for n, c in first_seen.items() if c and not known[n].get("optional") and not in_the_past(known[n], c)]
    items = {i["_id"]: i for c in checks for i in c["items"]}
    # It has to stay open until something ends it.
    closed_early = [n for n in found if n in needed for c in checks[-1:] if is_open(known[n], c)
                    and known[n].get("maybe_ended_by") not in c["arrived"]
                    and all(i["status"] != "open" for i in c["items"] if match[i["_id"]] == n)]
    return {
        "needed": [{**known[n], "found": n in found, "item": found.get(n), "closed_early": n in closed_early,
                    "date_right": n in found and date_is_right(found[n], known[n]),
                    "time_right": n in found and found[n]["time"] == known[n].get("time")} for n in needed],
        "shown": [{**i, "problem": problems.get(key), "ended_elsewhere": _ended_elsewhere(i, checks[-1]["arrived"])} for key, i in items.items()],
    }


def summarize(rows: list[dict]) -> dict:
    needed = [a for r in rows for a in r["needed"]]
    shown = [i for r in rows for i in r["shown"]]
    todo = [i for i in shown if i["kind"] != "waiting"]
    waiting = [i for i in shown if i["kind"] == "waiting"]
    dated = [a for a in needed if a["found"] and a["kind"] != "waiting"]

    def part(yes: list, of: list) -> tuple[int, int]:
        return len(yes), len(of)

    out = {}
    for kind in ("task", "appointment", "waiting"):
        of = [a for a in needed if a["kind"] == kind]
        out[f"{kind} found"] = part([a for a in of if a["found"]], of)
    out["dates right"] = part([a for a in dated if a["date_right"]], dated)
    timed = [a for a in dated if "time" in a]
    out["times right"] = part([a for a in timed if a["time_right"]], timed)
    out["wrong tasks shown"] = part([i for i in todo if i["problem"]], todo)
    out["wrong waiting shown"] = part([i for i in waiting if i["problem"]], waiting)
    out["wrongly ended elsewhere"] = part([i for i in todo if i["ended_elsewhere"]], todo)
    out["closed too early"] = part([a for a in needed if a["closed_early"]], [a for a in needed if a["found"]])
    return out


def reminder_problems(case: dict, saved: list[dict]) -> list[str]:
    """What is wrong with the open items of a mailbox from reminders.json."""
    shown = [{**i, "emails": {i["email_id"], *(e["email_id"] for e in i.get("other_emails", []))}}
             for i in saved if i["status"] == "open" and i["kind"] != "waiting"]
    problems = []
    for right in case["items"]:
        found = [i for i in shown if i["emails"] & set(right["emails"])]
        name = " + ".join(right["emails"])
        if any(not i["emails"] <= set(right["emails"]) for i in found):
            problems.append(f"{name}: in one item with something else")
        if right.get("optional"):
            continue
        if len(found) != 1:
            problems.append(f"{name}: shown {len(found)} times")
        elif (found[0]["due"], found[0]["time"]) != (right["due"], right["time"]):
            problems.append(f"{name}: {found[0]['due']} {found[0]['time']}, not {right['due']} {right['time']}")
    return problems


def ending_problems(case: dict, saved: list[dict]) -> list[str]:
    """What is wrong with the items of a mailbox from endings.json: closed by an email, asked about because of one, or open."""
    problems = []
    for right in case["items"]:
        name = " + ".join(right["emails"])
        # One that another item replaced is done too, but nothing closed it.
        found = [i for i in saved if {i["email_id"], *(e["email_id"] for e in i.get("other_emails", []))} & set(right["emails"])
                 and i["kind"] != "waiting" and (i["status"] == "open" or "closed" in i)]
        if not found:
            problems.append(f"{name}: not found")
        for i in found:  # one email can ask for two things, like a visit and to be at home for it
            closed_by = i["closed"]["email"]["email_id"] if "closed" in i else None
            asked_by = i["question"]["email_id"] if "question" in i else None
            if (closed_by, asked_by) != (right.get("closed_by"), right.get("asked_by")):
                state = f"closed by {closed_by}" if closed_by else f"asked about because of {asked_by}" if asked_by else "open"
                problems.append(f"{name}: {i['what']} is {state}")
    return problems


async def run_mailboxes(main, cases: list[dict], problems) -> list[dict]:
    limit = asyncio.Semaphore(AT_ONCE)

    async def run(case: dict, step_by_step: bool) -> dict:
        async with limit:
            checks = await replay(main, case["emails"], step_by_step=step_by_step)
        return {"case": case["case"], "way": "step by step" if step_by_step else "first sync", "problems": problems(case, checks[-1]["items"])}

    with harness.mail_window(), _whole_window():
        return await asyncio.gather(*(run(c, way) for way in (True, False) for c in cases))


def _whole_window():
    """Check all the test mail, not only that of the last 3 days."""
    return mock.patch.object(importlib.import_module("tasks"), "LOOK_BACK", timedelta(days=harness.WINDOW_DAYS))


async def run_all(main, split: str | None) -> list[dict]:
    threads = defaultdict(list)
    for e in sorted(harness.load_task_emails(), key=lambda e: -e["age_days"]):
        if e["age_days"] <= harness.WINDOW_DAYS:
            threads[e["thread"]].append(e)
    limit = asyncio.Semaphore(AT_ONCE)

    def row(answers: dict, way: str, checks: list[dict]) -> dict:
        return {"thread": answers["thread"], "split": answers["split"], "category": answers["category"], "way": way, **score(answers, checks)}

    async def step_by_step(answers: dict) -> list[dict]:
        async with limit:
            return [row(answers, "step by step", await replay(main, threads[answers["thread"]], step_by_step=True))]

    async def first_sync(mailbox: list[dict]) -> list[dict]:
        emails = sorted((e for a in mailbox for e in threads[a["thread"]]), key=lambda e: -e["age_days"])
        [check] = await replay(main, emails, step_by_step=False)
        return [row(a, "first sync", [{**check, "arrived": [e["id"] for e in threads[a["thread"]]],
                                       "items": [i for i in check["items"] if i["thread_id"] == a["thread"]]}]) for a in mailbox]

    wanted, mailboxes = [a for a in harness.load_tasks() if split in (None, a["split"])], defaultdict(list)
    for a in wanted:
        mailboxes[threads[a["thread"]][0]["account"]].append(a)
    with harness.mail_window(), _whole_window():
        parts = await asyncio.gather(*map(step_by_step, wanted), *map(first_sync, mailboxes.values()))
    return [r for part in parts for r in part]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--answers", required=True, type=Path, help="where Claude's answers are kept (.jsonl)")
    parser.add_argument("--split", choices=(*SPLITS, REMINDERS, *ENDINGS), help="tune on dev only")
    parser.add_argument("--out", type=Path, default=harness.RESULTS / "tasks.json", help="where the result is written")
    parser.add_argument("--max-cost", type=float, default=0.25, help="dollars, for one run")
    args = parser.parse_args()

    start = harness.started()
    app = harness.import_main(live=True)
    tasks = importlib.import_module("tasks")
    tasks.client = claude = SavedAnswers(tasks.client, args.answers, args.max_cost)
    rows = asyncio.run(run_all(app, args.split)) if args.split in (None, *SPLITS) else []
    reminders = asyncio.run(run_mailboxes(app, harness.load_reminders(), reminder_problems)) if args.split in (None, REMINDERS) else []
    endings = {name: asyncio.run(run_mailboxes(app, [c for c in harness.load_endings() if c["split"] == split], ending_problems))
               for name, split in ENDINGS.items() if args.split in (None, name)}

    conversations = []
    for r in rows:
        lines = [f"  missed   {a.get('what') or a['quotes'][0][1]}" for a in r["needed"] if not a["found"]]
        lines += [f"  closed   {a.get('what') or a['quotes'][0][1]}" for a in r["needed"] if a["closed_early"]]
        lines += [f"  date     {a['item']['what']}: {a['item']['due']}, not {a.get('due')}"
                  for a in r["needed"] if a["found"] and a["kind"] != "waiting" and not a["date_right"]]
        lines += [f"  time     {a['item']['what']}: {a['item']['time']}, not {a['time']}"
                  for a in r["needed"] if a["found"] and "time" in a and not a["time_right"]]
        lines += [f"  wrong    [{i['kind']}] {i['what']} ({i['problem']})  \"{i['quote']}\"" for i in r["shown"] if i["problem"]]
        lines += [f"  ended    {i['what']} ({'closed' if 'closed' in i else 'asked'} because of {i['ended_elsewhere']})" for i in r["shown"] if i["ended_elsewhere"]]
        if lines:
            print(f"{r['thread']} ({r['split']}, {r['way']}, {r['category']})", *lines, sep="\n")
        conversations.append({**{k: r[k] for k in ("thread", "split", "category", "way")}, "problems": [" ".join(line.split()) for line in lines],
                              "shown": [{k: i[k] for k in ("kind", "what", "quote", "due", "time", "status")} for i in r["shown"]]})
    summary = defaultdict(dict)
    for way in ("step by step", "first sync"):
        for split in SPLITS:
            part = [r for r in rows if r["way"] == way and r["split"] == split]
            if part:
                print(f"\n{way}, {split}, {len(part)} conversations")
                summary[way][split] = summarize(part)
                for name, (yes, of) in summary[way][split].items():
                    print(f"  {name:<23} {yes}/{of}" + (f"  {yes / of:.0%}" if of else ""))
    for way in ("step by step", "first sync"):
        for name, results in {REMINDERS: reminders, **endings}.items():
            if cases := [r for r in results if r["way"] == way]:
                print(f"\n{way}, {name}: {sum(not r['problems'] for r in cases)}/{len(cases)} mailboxes right")
                for r in cases:
                    if r["problems"]:
                        print(f"  {r['case']}", *(f"    {p}" for p in r["problems"]), sep="\n")
    tokens_out = sum(u["output_tokens"] for u in claude.used)
    print(f"\n{len(claude.used)} answers, {sum(sum(u.values()) for u in claude.used) - tokens_out} tokens in, {tokens_out} out, "
          f"${claude.price:.4f} in total, ${claude.price / max(len(claude.used), 1):.5f} each. This run cost ${claude.cost:.4f}.")
    names = {"_Answer": "find tasks", "_Matches": "compare with saved ones", "_Ends": "look for what is over elsewhere"}
    for name, prices in claude.prices.items():
        print(f"  {names[name]:<32} {len(prices)} answers, ${sum(prices):.4f}, ${sum(prices) / len(prices):.5f} each")
    harness.save_result(args.out, start, vars(args), claude, summary=summary, conversations=conversations, reminders=reminders, endings=endings)


if __name__ == "__main__":
    main()
