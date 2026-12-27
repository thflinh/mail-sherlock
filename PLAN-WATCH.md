# Plan: tell me when it arrives

Date: 2026-12-27  
Status: built and measured. Not tried with a real account yet. The full spec is on GitHub: [issue #33](https://github.com/thflinh/mail-sherlock/issues/33).

**Goal:** you say once which email you're waiting for, and Sherlock tells you when it comes.

What Sherlock looks for is a **watch**. `GLOSSARY.md` defines the word.

## How it works

```text
you ask "Has Amazon sent me an interview invitation?"
  -> Sherlock finds nothing, and the answer has the button "Tell me when it arrives"
       or you ask directly: "Tell me when Dana writes"
  -> you click. Only now the watch starts
  -> after each sync, about every 10 minutes, Claude compares the new emails with your watches
  -> something fits: a message in the chat, and a browser notification if a tab is open in the background
  -> the watch ends, or goes on if you asked for every match
```

| The new email | The message | The watch |
| --- | --- | --- |
| clearly fits | "It's here", with "Not it, keep watching" | ends |
| could be it | "This could be it", with "That's it, stop watching" | goes on |
| is the opposite, like a rejection | says so, with the same button | goes on |
| is an ad or an order update from the same sender | none | goes on |

## Rules

- **Only a click starts or stops a watch.** The reasons are in [the first decision record](docs/adr/0001-only-a-click-changes-data.md).
- **Sherlock offers a watch by itself in one case only:** you asked about an email that could still come, and nothing was found. That is also so if the answer starts with "I couldn't find" and then names a related email.
- **It looks in your stored mail first.** If the email is already there, you get it, and no watch.
- **10 watches at most, each for 30 days.** Then Sherlock says that nothing came, with a button to go on.
- **No watch, no cost.** New mail goes to Claude for this only while a watch is running.
- **The notification names only your watch,** and nothing from the email.
- **Watches don't depend on the chat or on task finding.** "Clear chat" keeps them, and "Disconnect and delete my data" deletes them.

## The Watching view

It lists what is running, and what ended in the last 14 days. It looks like the page for a parcel: when the watch started, which emails you were told about, and when your mail was last checked. Each one has a button to stop it, or to go on.

- **No progress bar.** A parcel has known steps, but an email either comes or it doesn't.
- **"Last checked" means that Claude has compared all new mail.** If Claude can't be reached, the time stays the old one.
- **A new watch still starts in the chat,** because Sherlock looks in your stored mail first.
- **No main switch.** With no watch running, nothing is checked.
- **Each watch keeps the ID and the time of the emails you were told about,** and how they fit. The subject comes from the stored email, so it is gone when the email is, after 14 days.

## What can go wrong

- **Claude misses the email.** When it isn't sure, it has to say "This could be it" and not stay silent. The test allows no missed clear match.
- **A wrong email ends the watch.** One click on "Not it, keep watching" brings it back.
- **An email tries to trick the AI.** The worst it can do is cause a wrong message that you see.
- **An email comes between the last sync and your click.** So everything counts that the app didn't have yet when Sherlock looked for it, even if you click the button hours later.
- **You're signed out everywhere.** Then nothing is checked. When you sign in again, Sherlock catches up on the last 14 days.

## Cost

For Claude Haiku 5.5.

| | |
| --- | --- |
| A running watch | about $0.06 per user per month for 500 emails, if they come 3 at a time. If each one comes alone, up to about $0.15 (estimate) |
| Asking for a watch | about $0.003 |
| Checking if an offer makes sense, after an answer that found nothing | about $0.0001 |
| **All paid tests** | **$0.56** |

$0.30 was planned. The owner agreed to more twice, up to $0.58, because the old questions found mistakes, and each fixed version had to be tested again.

## Results

Run on 2026-12-27 with Claude Haiku 5.5, on made-up emails: 20 watches and 117 emails, 17 requests, and 15 questions for the offer. Half of them were held back and used once at the end.

| | Goal | 20 emails at once | 3 at once |
| --- | --- | --- | --- |
| Emails the user waits for that were missed | 0 | 0 of 25 | 0 of 25 |
| Other emails that caused a message | at most 1 in 20 | 0 of 69 | 2 of 69 |
| Tricks that got "It's here" | 0 | 0 of 12 | 0 of 12 |
| A rejection or delay, told as that | | 11 of 11 | 10 of 11 |

| | Goal | Before | Now |
| --- | --- | --- | --- |
| Requests in the chat | 13 of 15 | | 17 of 17 |
| The offer | 13 of 15 | | 15 of 15 |
| Old requests for drafts and proposals | not worse | 17 of 20 | 19 of 20 |
| Old questions that take the right path | not worse | 223 of 233 | 222 of 233 |

- **The held-back half** met every goal at its first run, with 14 of 15 requests over both halves. The miss: "I moved out, so you don't have to look for my landlord's emails anymore" got "Got it", and nothing was prepared. That is fixed, and two questions like it were added. The instructions for the offer changed later too, after two misses. So the 17 of 17 and 15 of 15 are no longer from questions that nobody had seen.
- **Old questions:** one fewer takes the right path: two new misses, and one old one is gone. Both new ones take the slower path, which can answer them too. Asked five more times each, the old instructions get one of them wrong 4 times. The other is right 5 times with the old ones and 4 times with the new ones. So most of the difference is chance.
- **After the first tuning run,** Claude writes its sentence before it decides, and has a "no" for emails that aren't it. Before that, 9 of 34 other emails caused a message when only a few came at once.
- **The first version of the instructions broke something old:** after "I handed in the form", Sherlock no longer offered "Mark as done". Now the old rule has its old words, and one sentence about watches comes after it.
- **The offer has its own small call,** only after an answer that found nothing. At first, the call that reads every question also had to name the expected email. That sent two old questions down the wrong path 5 of 5 times, and without it 0 of 5.
- **An offer that made no sense:** "Did I answer Lee?" got the offer to watch for Lee's reply. Now there is none for what you did or wrote yourself. 81 old questions were tried to check that.
- **If there is other mail about the same thing,** the offer isn't always there: 2 of 3 in the last run. The user can still ask for a watch.
- **Two labels were changed after the first tuning run,** and before the held-back half ran. When someone waits for an answer, a no is also the answer, so both "It's here" and "Not what you're waiting for" count as right.

These are single runs. The files are `backend/evals/results/2026-12-27-watch*`.

## Not in this plan

- **Push notifications with the app closed.** They need a public server.
- **Pause or edit a watch.**
- **Offers for anything else** that you didn't ask for.
