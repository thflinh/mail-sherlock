# Plan: write like me

Date: 2026-12-26  
Status: built and measured (2026-12-27). One thing is still open: the owner has to try it once with a real account. The full spec is [issue #27](https://github.com/thflinh/mail-sherlock/issues/27).

**Goal:** drafts sound like you wrote them, and you can see and change what Sherlock learned about your style.

What it learned is a **style note**, for example:

> Starts with "Hey" and the first name. Two or three short sentences, no small talk. Signs with "A.".
> To professors: "Dear Professor", full sentences, signs with "Best, Alex".

`GLOSSARY.md` defines the word.

## How it will work

```text
you click "Learn from my sent emails" in the settings
  -> the app reads the emails you sent in the last 12 months from Gmail, the newest first, and at most 60
       it leaves out quoted text, signature blocks, forwards, and emails under 5 words
  -> Claude gets up to 30 of them once, and writes the note
  -> the note is in a box. Nothing is saved yet
  -> you change it if you want, and click "Save"
  -> from then on, Claude gets the note when you ask for a draft
```

You can also write the note yourself. Then no old email is read.

## Rules

- **Off until you click.** There is no note at the start, and "Delete note" turns it off again.
- **Only the note is saved,** up to 1,000 characters. The emails it was learned from are not.
- **Sherlock never changes the note by itself.** Learning again fills the box, and the old note stays in use until you save.
- **At least 5 usable emails.** With fewer, Sherlock says so and writes no note.
- **The note says how you write, not what about.** No names of other people, no facts, no phone number or job title.
- **What you type comes first,** then the language of the email and how formal the conversation is, then the note. The note never changes the facts of a draft.
- **Only for drafts.** Sherlock's own answers stay as they are.
- **Without a note, Claude gets exactly the same request as today.**

## What can go wrong

- **A name or a fact ends up in the note.** The instructions forbid it. The code also puts `[name]` for everyone who got one of the emails, but only in the words that the note quotes. More it can't promise, so you read the note before it is used.
- **The draft copies the style and forgets the facts.** The 7 draft questions run again with the note and have to be as right as before.
- **"Hey" to a professor.** The conversation decides how formal a draft is, and the note can have a line for each kind of person.
- **It learns Sherlock's own style** from drafts you sent. We accept that: you approved these words, and you can fix the note.

## Cost

Estimates for Claude Haiku 5.5.

| | |
| --- | --- |
| Learning once | about $0.0005 (measured) |
| One draft | about $0.003, as now |
| **All paid tests** | **$0.051** (planned: less than $0.10) |

Gmail allows about 100 downloads a minute, and the sync can need 80 of them. That's why learning looks at 60 emails at most, and stops once it has 30 it can use.

Each paid run is asked for first. In the app, learning counts as one of the 100 agent questions a day.

## How we know it works

1. A script checks that the note names the habits of our made-up user, and has no names or facts.
2. The 7 draft questions have the right facts as often as without the note.
3. The owner reads 7 pairs, with and without the note, without knowing which is which. **The goal: at least 6 of 7 picked right.** If it is missed, the instructions are changed once, and then the owner decides.
4. The owner tries it with a real account.

## Results

Run on 2026-12-27 with Claude Haiku 5.5: two runs for tuning, then everything once.

| | Without a note | With a note |
| --- | --- | --- |
| Drafts with the right facts, address, and gaps | 5 of 7 | **7 of 7** |
| The owner picked it as the one that sounds like the user | 1 of 7 | **6 of 7** (goal: 6) |

- **The note of the made-up user** names all 8 habits, and has no names or facts.
- **The note of the second person,** who was held back, names 9 of 10 habits. It misses that she often offers a call. It also quoted the names of two people. That is fixed in the code, and the same answer scored again has no names. The instructions weren't changed for it.
- **The pair that the owner picked differently** is the email to a company. Both drafts there are plain and polite, so there is little to tell them apart.
- **After the first tuning run,** the note was one long block and got cut in the middle of a sentence. Now Claude writes one line for each kind of person, and the app only leaves out whole sentences.
- **After the second,** a draft to a friend ignored the note, because it followed the tone of the email instead. The instructions now say that the conversation decides which part of the note fits.
- **Seen while reading, and it stays:** casual drafts sometimes add a few friendly words that the user didn't give, like "super happy with the rest though". Drafts without a note do that too.

These are single runs, and the 7 questions are the same as in the test before. The files are `backend/evals/results/2026-12-27-style*`.

## Decisions

All decided on 2026-12-26.

1. **A note, not example emails.** Real emails copy the style more exactly, but a fact from one could slip into a reply to someone else, and you couldn't see what was learned.
2. **Up to 30 emails from 12 months.** The 14 days in the app can be only two or three sent emails. This changes a rule in `PLAN-ACTIONS.md`.
3. **Off by default.**
4. **You save it, not Sherlock.**
5. **You can edit it or write it yourself.**
6. **A small link below a draft** leads to the settings while there is no note.
7. **Tests go through the app's API,** with a fake Gmail and a fake Claude.

## Not in this plan

- **Your own ChatGPT or Claude,** also as a "Copy for my AI" button. First see if the note is good enough.
- **Real emails as examples** for each draft.
- **Learning by itself,** or from changes you make to a draft.
- **A note for each person.**
