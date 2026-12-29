# Plan: tests that show if Sherlock got better

Date: 2026-12-28  
Status: the tools are built. No replies are marked yet, there are no hard questions yet, and the first full release run hasn't been done. The full spec is on GitHub: [issue #34](https://github.com/thflinh/mail-sherlock/issues/34).

**Goal:** after a change, one command says if Sherlock got better or worse, or if the difference can be chance. And the tests have questions that Sherlock still gets wrong.

## What was wrong with the old scores

- **A small difference said nothing.** Two runs of the everyday questions both had 48 of 52, and 6 questions still changed between them.
- **The script was too kind.** Of the 48 replies that passed, only 44 had no mistake when read by hand.
- **The tests were nearly full.** They caught old mistakes, but couldn't show progress.
- **Nobody had checked the replies to real mail** in a systematic way.

## How it works

```text
you use Sherlock as usual
  -> review page: you mark each reply as right or wrong, with a reason
  -> each mistake gets a kind, until no new kind shows up
  -> Claude writes a made-up version of each mistake: a hard question
  -> it counts if Sherlock makes the same mistake, and you approved it
  -> release run: all questions 3 times, compared with the last release
```

The [README](README.md#testing-the-answers) has the commands.

## Rules

- **Two runs are compared question by question,** never by their totals. "Better" and "worse" need 95% certainty. Questions about the same conversation count as one group.
- **An answer is used again only if everything sent to Claude is the same,** also the model and its settings.
- **A weekday next to a date has to be right.** "Thursday, January 8" passed before, although it is a Friday.
- **The review runs only on the owner's computer,** shows one account, and never changes the app's database. Claude reads a wrong reply only after a tick.
- **Tests use only made-up mail.** The reasons are in [the second decision record](docs/adr/0002-tests-use-only-made-up-mail.md).
- **Half of the hard questions are held back until a release,** so nobody can fit a change to them.
- **GitHub runs only the free search test.** The API key is never there.

## What can go wrong

- **The review misses a kind of mistake.** It shows only what one person asks about one mailbox. The prepared questions add some that the owner wouldn't ask.
- **The script passes a wrong reply.** So Claude reads all replies to the hard questions at a release, and the owner decides about the doubtful ones.
- **A held-back question gets known.** Then `python -m evals.hard known <id>` moves it, and the held-back score gets smaller but stays honest.
- **A "no clear difference" hides a small step back.** With 213 questions, only a clear difference shows. Each report also names the questions that got worse.

## Cost

For Claude Haiku 5.5, worked out from the saved answers of December.

| | |
| --- | --- |
| Everyday questions, once | about $0.09 |
| Facts and topics, once | about $0.16 |
| The two paths, once | about $0.09 |
| The prepared questions | about $0.10 (estimate) |
| Trying 40 hard questions, 3 times each | about $0.20 (estimate) |
| A release run | about $1.10 (estimate) |
| **Paid so far for this project** | **$0.32** for one short run |

At most $1.50 is planned, and the owner is asked before each paid run.

## Results

- **The search test without Claude:** 117 of 161, the same on Windows and on Linux as GitHub uses it.
- **The stricter rules** were tried on all 1,258 saved replies from December. They fail only replies with a real mistake.
- **The full release run** isn't done yet, so there is no starting point to compare with. A short run on 2026-12-28 asked each question once: 204 of 213 regular questions were right, and 221 of 233 took the expected path. A release uses its answers again. It was made to see what [cases](PLAN-CASES.md) change.

## What the numbers don't show

- How Sherlock does for other people. Every question comes from one owner or is made up.
- How good drafts, tasks, watches, and the style note are. They have their own tests, without repeats and comparisons.
- If a reply is pleasant to read. A mark is only right or wrong.
