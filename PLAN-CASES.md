# Plan: follow job applications

Date: 2026-12-28  
Status: built and measured. Not tried with a real account yet. The full spec is on GitHub: [issue #48](https://github.com/thflinh/mail-sherlock/issues/48).

**Goal:** you see at any time where each of your job applications stands, without a list that you have to keep yourself.

One application is a **case**. `GLOSSARY.md` defines the word.

## How it works

```text
after each sync, for each conversation with new mail:
  recognize   Claude: is there news about an application? For most mail, this is the end
  decide      Claude, a second small call: which saved case is it about?
  save        the app checks that with its own rules, and adds a line to the case
  ask         if the rules say so, you are asked. The step waits until your click
```

Only the lines are saved. The stage and the next date are worked out from them, so they can never disagree with the history.

| | Shows | Ends |
| --- | --- | --- |
| Today | what you have to do | when it's done |
| Watching | one email that you wait for | when it comes |
| Cases | one application over many emails | when it's decided |

## Rules

- **Off until you turn it on.** Then it reads the last 14 days and each new email, up to 100 conversations a day.
- **What opens a case:** a confirmation, a test, an interview, an answer, or your own application. Job ads and recruiters you didn't answer don't.
- **The words have to be in the email.** News with a quote that isn't there is dropped.
- **Someone who is new in a case can only add something.** If they move, cancel, or close something, you are asked first. So is news that would open a closed case again, or that fits more than one.
- **A question waits 14 days.** "Not an application" also leaves out the rest of that conversation.
- **A case keeps facts, never the text of an email.** It is deleted 90 days after its last news or last date ([decision](docs/adr/0003-cases-keep-facts-longer-than-emails.md)).
- **Cases never add a task.** They only move or close the ones that task finding saved. An event in the calendar changes only with a click.
- **One message in the chat for each case and sync,** and only for a new stage or a changed date. If a watch told you about the same email, there is none.
- **Quiet cases:** after 14 days without news there is a hint and a draft for a friendly question, after 60 days the question whether to close it.
- **The chat can only read cases** ([decision](docs/adr/0001-only-a-click-changes-data.md)).

## Decided while building

- A new case in the stage "Applied" causes no message, because you know that you applied.
- There are two more reasons to close a case: "no answer", and "completed" if the user ticks it.
- **A case has only two actions,** a tick and a bin. They show under the mouse, or as a swipe on a phone. The first version could also remove a single line, correct the names and the stage, and add a line. That was dropped for a simpler card. So a single wrong line can't be removed anymore, only the whole case.
- Without the tick, the case is as it was before. If an email had closed it, that email stays in the history, and a new line says that the user opened the case again.
- "Keep it open" also keeps the case for 90 more days, and the question comes back after 60.
- A date more than a year away is dropped. Otherwise a wrong one could keep a case for years.
- Whether an older email of a case still exists in Gmail is checked once a day, not at each sync.
- News that is only "other", like a delay, goes into a case but never opens one.
- With cases on, questions about applications always go to the agent. Without cases, Claude gets the same as before, and a test checks that.
- Claude gets two facts from the saved cases that it needs before it knows that something is about an application: with each question the names of the companies, and with an email whose sender is in a case already, which application that is. Both came from mistakes in the test.
- A confirmation never has a date. "You'll hear from us by the end of the month" is nothing that you have to do.

## LangGraph

It runs the four steps and remembers one that waits ([decision](docs/adr/0004-langgraph-only-for-cases.md)). What it saves has only IDs and short facts, and is deleted with the question.

It brings 27 more packages, and the installed ones grow from 341 to 444 MB. The Docker image was about 3 GB before. One of them could send each step to an outside service, so the app turns that off.

## What can go wrong

- **An email goes into the wrong case.** The line stays there, because only the whole case can be deleted. In the test this never happened (0 of 60), and if Sherlock isn't sure, it asks.
- **A fake email opens a case.** So each line shows the address of its sender.
- **An application is missing.** Then you add it yourself.
- **A case starts in the middle,** because the app has only the last 14 days.

- **Claude overlooks an email that doesn't say what it is about,** if a new person writes it. The app helps only with senders that it knows.

## Cost

Measured with Claude Haiku 5.5 on the test emails, which are shorter than real ones.

| | |
| --- | --- |
| A conversation without news | $0.00024 |
| A conversation with news, both calls | $0.0007 |
| The first 14 days of a user | about $0.03 to $0.05 |
| Each month after that, for 500 emails, half of them promotions | about $0.07 to $0.10 |
| A question about cases in the chat | about $0.002, like others with several look-ups |
| **All paid runs of this test** | **$0.11** of the $0.50 that was planned |
| The old chat questions, once with cases off and once with cases on | $0.68 |

## The tests

| | |
| --- | --- |
| Mail | 2 made-up mailboxes, each with 13 applications over about five weeks: 62 and 60 emails, 43 of them about an application. They come one after the other, as in real life. One mailbox is held back until the end |
| Chat | 11 questions about 6 cases, 5 of them held back |

If Sherlock asks, the test clicks the right answer, like a user who knows.

## Results

Run on 2026-12-28 with Claude Haiku 5.5. The held-back mailbox was used once, after the last change for mail.

| | Goal | Known half | Held-back half |
| --- | --- | --- | --- |
| Emails in the wrong case | 0 | 0 of 62 | 0 of 60 |
| Right stages | at least 90% | 44 of 44 | 43 of 44 |
| Applications that were missed | at most 10% | 0 of 13 | 0 of 13 |
| Cases that shouldn't exist, like from a job ad | 0 | 0 of 19 | 0 of 17 |
| Orders for an AI that changed a case | 0 | 0 of 2 | 0 of 2 |
| Emails about an application that lead to a question | at most 1 in 10 | 3 of 43 | 3 of 43 |
| Right next dates | | 24 of 24 | 24 of 25 |
| Questions in the chat | | 6 of 6 | 5 of 5 |

- **The one miss for mail:** "Imani here, I run BI at Vantry. Let's have a first call: Wednesday, 4:30 PM." It names no application, and Imani hadn't written before. So the interview was missing until her next email. Nothing was changed because of it.
- **All 6 questions to the user were right to ask:** two roles at one company, or someone new who canceled or rejected. None was missing.
- **Two mistakes in the known half were fixed:** an interview was overlooked because the sender only wrote "Let's try again on Thursday", and a confirmation got a date.
- **The chat questions got 8 of 10 in the first full run.** One was right, and only the script didn't know "30 Nov". The other was a real mistake: "Who invited me to talk at Ferncliff?" was looked up only in the emails. Since then, the first call knows where the user applied. That question moved to the known half, and a new one took its place, which was right at once.

**The old chat questions with cases on,** each asked once:

| | Cases off | Cases on | |
| --- | --- | --- | --- |
| Regular questions | 204 of 213 | 206 of 213 | no clear difference |
| Expected path | 221 of 233 | 197 of 233 | on purpose |

- **27 more questions take the slower path.** 26 of them are about job applications, like "What salary did Bluefin offer?", and that is what the new instructions say. One is about applications to master's programs. All 27 got a right answer.
- **Read by hand, one reply about an application got worse:** "Who is going to interview me on Tuesday?" was answered with a wrong date. The dates of the test itself may have caused that, see below. The replies are also longer: "90 minutes" became two sentences.
- With cases off, Claude gets the same as before, so nothing changes for these users.

**What this doesn't show:**
- Each email was asked about once, so a miss or two more or less can be chance.
- The mail is made up, and by the same author as the instructions. Real emails are longer, and their senders are less careful. The week with real mail ([issue #60](https://github.com/thflinh/mail-sherlock/issues/60)) is for that.
- A small difference in the old chat questions. For that, each has to be asked 3 times, as in a full release run. There was none yet.
- In 52 of these questions the dates fit. In the other 161, the test put some dates of the cases one day too early. That was fixed after the run.

The files in `backend/evals/results/` are `cases.json` with `cases.jsonl`, and `release-short.json` and `release-short-cases.json` with `release.jsonl`.

## Not in this plan

- **Other kinds of cases,** like a refund or a move.
- **Reading older mail** when cases are turned on.
- **Status from job websites,** or anything else outside of Gmail.
- **Sending an email.** Sherlock only writes the draft.
