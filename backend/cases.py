"""The user's cases: each is one job application, followed over many emails. case_mail.py finds the news in new mail.

A case keeps short facts and never the text of an email (docs/adr/0003-cases-keep-facts-longer-than-emails.md). Only its
lines are saved. The stage and the next date follow from them, so when a line is removed, what it said is gone too.
"""

import logging
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta

from pymongo.errors import PyMongoError

from tasks import KEEP_AFTER_DUE, closing, moved_from, taken_over

logger = logging.getLogger(__name__)

STAGES = ("applied", "assessment", "interview", "offer", "closed")
REASONS = ("rejected", "withdrawn", "accepted", "no_answer", "completed")  # why a case is closed. These are kinds of lines too
KEPT = timedelta(days=90)  # after the last news
QUIET = timedelta(days=14)  # without news, before the page offers to ask them
SILENT = timedelta(days=60)  # before it asks if the case should be closed
NAME_CHARS = 80
SAYS_CHARS = 160
COMPANIES = 50  # names that Claude gets with each question in the chat
_NEXT = {"assessment": "Assessment", "interview": "Interview", "offer": "Answer the offer"}
_NO_REPLY_RE = re.compile(r"no[-_.]?t?[-_.]?reply|notification|mailer|automat|system", re.IGNORECASE)
# Two collections of LangGraph, with the steps that wait for an answer of the user (see case_mail.py).
RUNS, RUN_WRITES = "case_runs", "case_run_writes"


def utc(at: datetime) -> datetime:
    """MongoDB gives times back without their time zone."""
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at


def one_line(text: str | None, most: int) -> str:
    return " ".join((text or "").split())[:most].strip()


# ── What follows from the lines ───────────────────────────────────────────────


def in_order(lines: list[dict]) -> list[dict]:
    """By the day the email was sent, not by when the app read it."""
    return sorted(lines, key=lambda line: utc(line["at"]))


def _step(line: dict) -> str | None:
    if line["kind"] in REASONS:
        return "closed"
    return line["kind"] if line["kind"] in STAGES else None


def stage_of(lines: list[dict]) -> tuple[str, str | None]:
    """The furthest stage that the lines reach, so a late confirmation can't move a case back, and why it is closed.
    What the user set counts as it is, until something newer comes."""
    stage, reason = STAGES[0], None
    for line in in_order(lines):
        step = _step(line)
        if step and (line["by_user"] or "closed" in (step, stage) or STAGES.index(step) > STAGES.index(stage)):
            stage, reason = step, line["kind"] if step == "closed" else None
    return stage, reason


def date_of(lines: list[dict]) -> tuple[str, str | None] | None:
    """The day and time that hold now for one thing, like an interview. `lines` are the ones about it, in order."""
    for line in reversed(lines):
        if line["change"] in ("canceled", "done"):
            return None
        if line["due"]:
            return line["due"], line["time"]
        if line["change"] == "moved":  # "we have to find a new date"
            return None
    return None


def _about(lines: list[dict], thing: str) -> list[dict]:
    return in_order([line for line in lines if line["thing"] == thing])


def line_about(lines: list[dict], news: dict, named: str | None) -> dict | None:
    """The line about the same test, interview, or paper as this news. `named` is the ID of the one that Claude gave, if any."""
    line = next((x for x in lines if x["id"] == named and x["kind"] == news["kind"]), None)
    for x in reversed(in_order(lines)):
        about = _about(lines, x["thing"])
        if line or x["kind"] != news["kind"] or about[-1]["change"] in ("canceled", "done"):
            continue
        known = date_of(about)
        same_day = known and known[0] == news["due"] and (known[1] == news["time"] or None in (known[1], news["time"]))
        if news["change"] or same_day:
            line = x
    return line


def new_line(lines: list[dict], news: dict, line: dict | None) -> dict | None:
    """What this news adds to the history, or None if it is there already. `line` is the one it is about, if any."""
    kind, change, due, clock, at = news["kind"], news["change"], news["due"], news["time"], utc(news["at"])
    if any(x["email_id"] == news["email_id"] and (x["kind"], x["due"], x["time"]) == (kind, due, clock) for x in lines):
        return None  # a sync that was cut off has saved it
    earlier = [x for x in in_order(lines) if utc(x["at"]) <= at]
    if kind == "applied" and any(x["kind"] == kind and not x["by_user"] for x in lines):
        return None
    if kind in REASONS and stage_of(earlier) == ("closed", kind):
        return None
    if line:
        same = [x for x in earlier if x["thing"] == line["thing"]]
        known = date_of(same)
        if change in ("canceled", "done"):
            if same and same[-1]["change"] == change:
                return None
        elif not due:
            if change != "moved" or (same and same[-1]["change"] == "moved" and not same[-1]["due"]):
                return None  # a reminder
        elif known:
            if known[0] == due and clock in (None, known[1]):
                return None
            if known[0] != due or known[1]:  # not only the time that was still open
                change = "moved"
    line_id = str(uuid.uuid4())
    return {
        "id": line_id,
        "thing": line["thing"] if line else line_id,  # all lines about the same interview, test, or paper have the same
        "kind": kind,
        "change": change,
        "says": one_line(news["says"], SAYS_CHARS),
        "at": at,
        "due": due,
        "time": clock if due else None,
        **{k: news[k] for k in ("email_id", "thread_id", "sender")},
        "by_user": False,
    }


def user_line(kind: str, says: str, at: datetime) -> dict:
    line_id = str(uuid.uuid4())
    return {"id": line_id, "thing": line_id, "kind": kind, "change": None, "says": one_line(says, SAYS_CHARS), "at": at, "due": None,
            "time": None, "email_id": None, "thread_id": None, "sender": None, "by_user": True}


def last_news(case: dict) -> datetime:
    return max([utc(case["created_at"]) if not case["lines"] else datetime.min.replace(tzinfo=UTC), *(utc(line["at"]) for line in case["lines"])])


def _dates(case: dict) -> dict[str, tuple[str, str | None]]:
    """What has a day now, by its ID (see `thing`)."""
    things = dict.fromkeys(line["thing"] for line in in_order(case["lines"]))
    return {t: known for t in things if (known := date_of(_about(case["lines"], t)))}


# ── Saving ────────────────────────────────────────────────────────────────────


async def of_owner(db, owner: str) -> list[dict]:
    """The one with the newest news first."""
    return sorted(await db["cases"].find({"owner_session": owner}).to_list(length=None), key=last_news, reverse=True)


async def companies(db, owner: str) -> list[str] | None:
    """Where the user applied, the newest news first, or None if cases are off."""
    if not await db["gmail_accounts"].find_one({"owner_session": owner, "cases_on": True}, {"_id": 1}):
        return None
    return list(dict.fromkeys(c["company"] for c in await of_owner(db, owner)))[:COMPANIES]


async def find(db, owner: str, case_id: str) -> dict | None:
    return await db["cases"].find_one({"_id": case_id, "owner_session": owner})


async def create(db, owner: str, company: str, role: str | None, now: datetime) -> str:
    case_id = str(uuid.uuid4())
    await db["cases"].insert_one({
        "_id": case_id,
        "owner_session": owner,
        "company": one_line(company, NAME_CHARS),
        "role": one_line(role, NAME_CHARS),
        "lines": [],
        "more_emails": [],  # that belong to the case but said nothing new, like a reminder
        "gone_emails": [],  # that the user deleted in Gmail
        "created_at": now,
        "expires_at": now + KEPT,
    })
    return case_id


async def add_lines(db, case_id: str, lines: list[dict], more_emails: list[dict] | None = None) -> None:
    await db["cases"].update_one({"_id": case_id}, {"$push": {"lines": {"$each": lines}, "more_emails": {"$each": more_emails or []}}})
    await _keep(db, case_id)


async def _keep(db, case_id: str) -> None:
    """MongoDB deletes a case 90 days after its last news, or after its last date if that is later."""
    case = await db["cases"].find_one({"_id": case_id})
    if case:
        days = [datetime.combine(date.fromisoformat(due), time(), UTC) for due, _ in _dates(case).values()]
        kept = [utc(case["kept_at"])] if case.get("kept_at") else []
        await db["cases"].update_one({"_id": case_id}, {"$set": {"expires_at": max([last_news(case), *days, *kept]) + KEPT}})


async def change(db, owner: str, case: dict, now: datetime, *, stage: str | None = None, keep_open: bool = False) -> None:
    """What the user clicks. `stage` is a reason to close the case, or "open" to take that back."""
    lines = in_order(case["lines"])
    is_closed = stage_of(lines)[0] == "closed"
    if keep_open:
        await db["cases"].update_one({"_id": case["_id"], "owner_session": owner}, {"$set": {"kept_at": now}})
    if stage in REASONS and not is_closed:
        await add_lines(db, case["_id"], [user_line(stage, "You marked this as completed" if stage == "completed" else "You closed this case", now)])
    elif stage == "open" and is_closed:
        closing = [x for x in lines if x["kind"] in REASONS][-1]
        if closing["by_user"]:
            lines.remove(closing)
            await db["cases"].update_one({"_id": case["_id"], "owner_session": owner}, {"$pull": {"lines": {"id": closing["id"]}}})
        if stage_of(lines)[0] == "closed":  # by an email, and what that said stays in the history
            before = stage_of([x for x in lines if x["kind"] not in REASONS])[0]
            await add_lines(db, case["_id"], [user_line(before, "You opened this case again", now)])
    await _keep(db, case["_id"])


async def delete_all(db, owner: str) -> None:
    await db["cases"].delete_many({"owner_session": owner})
    await db["case_questions"].delete_many({"owner_session": owner})
    for name in (RUNS, RUN_WRITES):
        await db[name].delete_many({"thread_id": {"$regex": f"^{re.escape(owner)}:"}})


# ── The emails behind the lines ───────────────────────────────────────────────


def emails_of(case: dict, thing: str | None = None) -> set[str]:
    return {x["email_id"] for x in [*case["lines"], *case["more_emails"]] if x["email_id"] and thing in (None, x["thing"])}


async def emails_in_cases(db, owner: str) -> set[str]:
    """Those that the user hasn't deleted in Gmail, as far as the app knows."""
    return {i for case in await of_owner(db, owner) for i in emails_of(case) - set(case["gone_emails"])}


async def forget_email(db, owner: str, email_id: str) -> None:
    """The user deleted it in Gmail. What it said stays, without the link."""
    await db["cases"].update_many({"owner_session": owner, "$or": [{"lines.email_id": email_id}, {"more_emails.email_id": email_id}]},
                                  {"$addToSet": {"gone_emails": email_id}})


# ── Tasks ─────────────────────────────────────────────────────────────────────


def _from_emails(task: dict) -> set[str]:
    return {task["email_id"], *(e["email_id"] for e in task.get("other_emails", []))}


async def _open_tasks(db, owner: str) -> list[dict]:
    return await db["tasks"].find({"owner_session": owner, "status": "open", "kind": {"$ne": "waiting"}}).to_list(length=None)


async def update_tasks(db, owner: str, case_id: str, line_id: str) -> None:
    """A line that cancels, moves, or confirms something changes the task that task finding saved for it. Cases never add one."""
    case = await find(db, owner, case_id)
    line = next((x for x in (case or {"lines": []})["lines"] if x["id"] == line_id), None)
    if not line or not line["change"]:
        return
    about = _about(case["lines"], line["thing"])
    was, now = date_of([x for x in about if x["id"] != line_id]), date_of(about)
    if about[-1]["id"] != line_id or (line["change"] == "moved" and not now):
        return  # an email that was read late, or a new date that isn't known yet
    emails = emails_of(case, line["thing"]) - {line["email_id"]}
    others = {x["email_id"] for x in case["lines"] if x["thing"] != line["thing"]}
    tasks = await _open_tasks(db, owner)
    # Task finding reads the same email, so it may have added the new date itself.
    there = [t for t in tasks if now and line["email_id"] in _from_emails(t) and t["due"] == now[0] and t["time"] in (now[1], None)]
    reason = {"email_id": line["email_id"], "sender": line["sender"]}
    for task in tasks:
        its_date = task["due"] == (was and was[0])
        # One email can ask for more than one thing, like an answer by Monday about the interview on Friday.
        means_it = its_date if now else its_date or not _from_emails(task) & others
        if not _from_emails(task) & emails or not means_it or (there and line["email_id"] in _from_emails(task)):
            continue
        if line["email_id"] in task.get("undone", []):
            continue
        if there:
            new = next((t for t in there if t["kind"] == task["kind"]), there[0])
            await db["tasks"].update_one({"_id": new["_id"]}, {"$set": taken_over(task, new, reason)})
            update = {"$set": {"status": "done"}}
        elif now:
            day = datetime.combine(date.fromisoformat(now[0]), time(), UTC)
            update = {"$set": {"due": now[0], "time": now[1], "expires_at": day + timedelta(days=1) + KEEP_AFTER_DUE, **moved_from(task, *now, reason)}}
        else:
            update = closing(reason)
        await db["tasks"].update_one({"_id": task["_id"], "status": "open"}, update)


async def of_tasks(db, owner: str) -> dict[str, dict]:
    """The case of each open task and appointment, for the Today view. They belong together if they share an email."""
    found = await of_owner(db, owner)
    tasks = await _open_tasks(db, owner) if found else []
    return {t["_id"]: {"id": c["_id"], "company": c["company"]} for t in tasks for c in found if _from_emails(t) & emails_of(c)}


# ── For the page ──────────────────────────────────────────────────────────────


def is_person(address: str) -> bool:
    return not _NO_REPLY_RE.search(address.split("@")[0])


def person_of(case: dict) -> dict | None:
    """The line with the last email from someone who can answer. The test comes from a service that doesn't decide anything."""
    return next((x for x in reversed(in_order(case["lines"])) if x["sender"] not in (None, "you") and x["kind"] != "assessment"
                 and x["email_id"] not in case["gone_emails"] and is_person(x["sender"])), None)


def quiet_days(case: dict, now: datetime) -> int | None:
    """How long an open case had no news. None if it had, or if something is still ahead."""
    days = (now - last_news(case)).days
    return days if stage_of(case["lines"])[0] != "closed" and days >= QUIET.days and not _ahead(case, now) else None


def _ahead(case: dict, now: datetime) -> dict[str, tuple[str, str | None]]:
    # The page's day can be the one before the server's: it is still Monday in America when it is Tuesday here.
    today = (now - timedelta(hours=12)).date().isoformat()
    return {thing: known for thing, known in _dates(case).items() if known[0] >= today}


def _next(case: dict, tasks: list[dict], now: datetime) -> dict | None:
    """The first date that is still ahead, or an open task."""
    if stage_of(case["lines"])[0] == "closed":
        return None
    coming = []
    for thing, (due, clock) in _ahead(case, now).items():
        first = _about(case["lines"], thing)[0]
        coming.append({"what": _NEXT.get(first["kind"], first["says"]), "due": due, "time": clock, "task_id": None})
    for t in tasks:
        same = next((c for c in coming if (c["due"], c["time"]) == (t["due"], t["time"]) and not c["task_id"]), None)
        if same:
            same |= {"what": t["what"], "task_id": t["_id"]}
        else:
            coming.append({"what": t["what"], "due": t["due"], "time": t["time"], "task_id": t["_id"]})
    return min(coming, key=lambda c: (c["due"] or "9", c["time"] or "99"), default=None)


def _lines_for_page(case: dict) -> list[dict]:
    """The newest first, each with the date it changed."""
    shown = []
    for line in in_order(case["lines"]):
        before = [x for x in _about(case["lines"], line["thing"]) if utc(x["at"]) <= utc(line["at"]) and x["id"] != line["id"]]
        was = date_of(before)
        shown.append({
            **{k: line[k] for k in ("id", "kind", "change", "says", "due", "time", "sender", "by_user")},
            "at": utc(line["at"]).isoformat(),
            "was": {"due": was[0], "time": was[1]} if was and line["change"] in ("moved", "canceled") else None,
            **{k: line[k] if line["email_id"] not in case["gone_emails"] else None for k in ("email_id", "thread_id")},
        })
    return shown[::-1]


def _outdated_events(case: dict, events: list[dict], now: datetime) -> list[dict]:
    """The events in the app's calendar that still have the old date of something that was moved."""
    outdated = []
    for thing, (due, clock) in _ahead(case, now).items():
        if any(line["change"] == "moved" for line in _about(case["lines"], thing)):
            dates = {(line["due"], line["time"]) for line in _about(case["lines"], thing)} - {(due, clock)}
            outdated += [{"id": e["_id"], "title": e["title"], "date": due, "time": clock} for e in events
                         if e.get("source_email_id") in emails_of(case, thing) and (e["date"], e.get("time")) in dates]
    return outdated


async def list_all(db, owner: str, now: datetime) -> list[dict]:
    tasks = await _open_tasks(db, owner)
    events = await db["events"].find({"owner_session": owner}).to_list(length=None)
    shown = []
    for case in await of_owner(db, owner):
        stage, reason = stage_of(case["lines"])
        quiet = quiet_days(case, now)
        person = person_of(case)
        kept = utc(case["kept_at"]) if case.get("kept_at") else None
        shown.append({
            "id": case["_id"],
            "company": case["company"],
            "role": case["role"],
            "stage": stage,
            "reason": reason,
            "lines": _lines_for_page(case),
            "next": _next(case, [t for t in tasks if _from_emails(t) & emails_of(case)], now),
            "events": _outdated_events(case, events, now),
            "quiet_days": quiet,
            "person": person["sender"] if quiet is not None and person else None,
            "ask_to_close": quiet is not None and quiet >= SILENT.days and (kept is None or now - kept >= SILENT),
        })
    return shown


async def ensure_case_indexes(db) -> None:
    try:
        for name in ("cases", "case_questions"):
            await db[name].create_index("expires_at", expireAfterSeconds=0)
            await db[name].create_index("owner_session")
    except PyMongoError as exc:
        logger.warning("cases index setup failed: %s", exc)
