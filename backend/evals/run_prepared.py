"""Ask the prepared questions on the owner's real mail, so that the review reaches enough replies sooner.

Run from backend/, while the app's database runs (docker compose up -d mongo):
    python -m evals.run_prepared
    python -m evals.run_prepared --account you@example.com     if the database has more than one account

This calls Claude with the key in backend/.env, and sends the same parts of the owner's mail as the chat does. It costs about
$0.10 for all of it. It says the price first and waits for a yes, and it stops at --max-cost. A run that was stopped goes on
where it was.

It needs 30 marked replies to the owner's own questions first: those show what the owner really asks.

The questions go through the real chat, but on a copy of the mailbox in memory. So the app's database stays as it is, and the
chat shows nothing of them. The replies are only in review/prepared.json, for the review page.

prepared.jsonl has one chat per line: id, kind, and questions. Each question after the first follows up on the ones before.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import re
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import ServerSelectionTimeoutError

from evals import harness, review
from evals.run_task_eval import SavedAnswers

OWN_FIRST = 30  # marked replies to the owner's own questions
PRICE = 0.0025  # dollars for one question. The tests cost about 0.001, but real mail is longer
MAX_COST = 0.15  # dollars, for one run


def load_questions() -> list[dict]:
    return harness._load_lines("prepared.jsonl")


async def copy_mailbox(db, account: dict):
    """What the chat reads of this account, in a database in memory. Without the access to Gmail."""
    copy, mine = AsyncMongoMockClient()["prepared"], {"owner_session": account["owner_session"]}
    parts = {"gmail_accounts": {"_id": account["_id"]}, "emails": {**mine, "accountEmail": account["email"]},
             "email_chunks": {"ingest_key": account["owner_session"]}, "tasks": mine, "watches": mine}
    for name, query in parts.items():
        docs = await db[name].find(query).to_list(length=None)
        for doc in docs if name == "gmail_accounts" else []:
            doc.pop("token_json", None)
            doc.pop("agent_questions", None)  # what the owner asked today doesn't count here
        if docs:
            await copy[name].insert_many(docs)
    return copy


def _for_claude(text: str) -> str:
    """As in stripForApi() of useChat.ts."""
    for pattern, new in ((r"\[\^\d+\]", ""), (r"\*\*(.+?)\*\*", r"\1"), (r"<[^>]+>", ""), (r"[^\S\n]+", " ")):
        text = re.sub(pattern, new, text)
    return text.strip()


def as_message(events: list[dict]) -> dict:
    """The reply as the page saves it, see useChat.ts."""
    reply: dict = {"role": "ai", "content": "", "citations": [], "prepared": []}
    for e in harness.on_page(events):
        if e["type"] == "token":
            reply["content"] += e["text"]
        elif e["type"] == "citation":
            text, mark = reply["content"].rstrip(), f"[^{e['n']}]"
            if mark not in re.search(r"(\[\^\d+\])*$", text)[0]:
                reply["content"] = text + mark + reply["content"][len(text):]
            reply["citations"].append({k: e[k] for k in ("n", "id", "quote")})
        elif e["type"] == "prepared":
            reply["prepared"].append(e["item"])
        elif e["type"] == "meta":
            found = e["results"] if e["mode"] != "chitchat" else []
            reply |= {"mode": e["mode"], "results": [{"from": r.get("sender"), **{k: r.get(k) for k in ("id", "subject", "date")}} for r in found]}
        if "context" in e:
            reply["context"] = e["context"]
    return reply


async def ask(db, owner: str, messages: list[dict], question: str) -> list[dict]:
    """Ask as the page does, after `messages`. Returns the question and the reply as the page would save them."""
    chat, now = importlib.import_module("chat"), datetime.now().astimezone()
    earlier = messages[-review.REMEMBERED:]
    sent = [{"role": "user", "content": m["content"]} if m["role"] == "user" else {"role": "assistant", "content": _for_claude(m["content"])}
            for m in earlier]
    req = chat.ChatRequest(messages=[*sent, {"role": "user", "content": question}], top_k=harness.TOP_K, today=now.date(),
                           context=next((m["context"] for m in reversed(earlier) if m.get("context")), None),
                           utc_offset=now.utcoffset() // timedelta(minutes=1))
    events = [json.loads(chunk.removeprefix("data: ")) async for chunk in chat.chat_stream(db, req, owner)]
    if failed := next((e["detail"] for e in events if e["type"] == "error"), None):
        raise SystemExit(f"Stopped: {failed} The replies so far are saved. Run it again to go on.")
    return [{"id": str(uuid.uuid4()), "at": now.isoformat(), **m} for m in ({"role": "user", "content": question}, as_message(events))]


async def ask_all(db, account: dict, chats: list[dict]) -> None:
    """Ask what isn't asked yet. Each reply is saved at once."""
    copy = await copy_mailbox(db, account)
    for c in chats:
        prepared = review.load_prepared()
        messages = prepared.setdefault(c["id"], [])
        for question in c["questions"][len(messages) // 2:]:
            messages += await ask(copy, account["owner_session"], messages, question)
            review.write("prepared.json", json.dumps(prepared, indent=1, ensure_ascii=False))
            print(f"asked: {question}")


async def run(address: str | None, max_cost: float) -> None:
    db = review.local_database()
    try:
        account = await review.find_account(db, address)
    except ServerSelectionTimeoutError:
        raise SystemExit(review.NOT_RUNNING) from None
    own = sum(not m["prepared"] for m in review.marked(review.load()))
    if own < OWN_FIRST:
        raise SystemExit(f"{own} replies to your own questions are marked. The prepared questions need {OWN_FIRST} first.")
    chats, asked = load_questions(), review.load_prepared()
    left = sum(len(c["questions"]) - len(asked.get(c["id"], [])) // 2 for c in chats)
    if not left:
        print("All prepared questions are asked. Their replies are on the review page.")
        return
    # Only here, because it loads the search model. The app's own database is never opened by this.
    harness.import_main(live=True)
    parts = [importlib.import_module(name) for name in ("agent", "agent_search", "mail_agent")]
    if not parts[0]._client:
        raise SystemExit("There is no ANTHROPIC_API_KEY in backend/.env.")
    if not review.said_yes(f"Ask {left} questions about your mail? Claude gets the same parts of it as in the chat. "
                           f"This costs about ${left * PRICE:.2f}, and stops at ${max_cost:.2f}."):
        print("Nothing was asked.")
        return
    with tempfile.TemporaryDirectory() as folder:  # so no answer about real mail stays outside the review
        claude = SavedAnswers(parts[0]._client, Path(folder) / "answers.jsonl", max_cost)
        for part in parts:
            part._client = claude
        try:
            await ask_all(db, account, chats)
        finally:
            print(f"This run cost ${claude.cost:.4f}.")
    print("Their replies are on the review page: python -m evals.review")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account", help="your address, if the database has more than one account")
    parser.add_argument("--max-cost", type=float, default=MAX_COST, help="dollars, for one run")
    args = parser.parse_args()
    asyncio.run(run(args.account, args.max_cost))


if __name__ == "__main__":
    main()
