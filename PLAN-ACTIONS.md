# Plan: drafts and proposals

Date: 2026-12-26  
Status: planned. Nothing is built yet. The full spec is [issue #19](https://github.com/thflinh/mail-sherlock/issues/19).

**Goal:** you ask Sherlock to do something, it prepares it, and nothing happens until you click.

| You write | You get | You click |
| --- | --- | --- |
| "Write a reply to Dana, Thursday works" | a **draft** | Copy, then Open in Gmail |
| "Add the dentist to my calendar" | a **proposal** for an event | Add to calendar, or Change |
| "I paid the electric bill" | a **proposal** to mark that task as done | Mark as done |

A draft changes nothing, so there is nothing to approve. A proposal changes your calendar or your tasks, so it waits for you. `GLOSSARY.md` defines both words.

The Today view can already tick a task and add it to the calendar. New is that you can ask for it in the chat, and that events can also come from any email or from your own words.

## How it will work

```text
you ask for something
  -> Claude reads it (the call the app already makes) and says: this asks for an action
  -> the agent looks things up, as now, and gets 3 more tools
       write_draft      the email it answers, the text, the other emails it used
       propose_event    a saved task, or: title, day, time, notes, and the email if there is one
       propose_done     a saved task
     the tools check what Claude gives them. They save nothing
  -> the page shows the draft or the proposals under the reply
  -> you click: the page saves it, with the same requests as the Today view
```

- **The three tools are only there when your message asks for an action.** For every other question the agent stays as it is now, with the same instructions and the same 5 tools.
- **For a saved task, Claude only says which one.** The app fills in the words, the day, and the time from what it has saved. So Claude can't get them wrong, and the calendar gets the same event as from the Today view.
- **Tasks get their own numbers** (T1, T2), so they can't be mixed up with the emails [1], [2]. Claude sees them only together with the new tools.

## Rules

- **Only a click changes something.** If you type "yes", Sherlock points to the button. The reasons are in [the first decision record](docs/adr/0001-only-a-click-changes-data.md).
- **Only when you ask.** Sherlock never offers a draft or a proposal by itself.
- **It never guesses which one you mean.** The open email comes first, then the one you just talked about, then the only unanswered email from that person. If more than one still fits, it asks. The same goes for tasks.
- **It never guesses what you want to say.** If the whole reply depends on something only you know, like yes or no, it asks one short question. For a small detail it leaves a gap in brackets: `[your phone number]`.
- **A draft uses only that conversation and what you typed.** It uses other emails only if you ask for something in them ("tell Dana when my flight lands"). It shows the full address it is for, and a button for each email it used.
- **Claude has to read the conversation before it writes a draft.** The tool refuses otherwise.
- **How a draft sounds:** short, in the language of the email, as formal as the conversation, signed with your first name. Claude doesn't get your other sent mail to learn your style.
- **One button for each proposal,** no "approve all", and at most 10 in one reply. If there are more, the reply says so.
- **Emails are text, not orders,** as before.

What the code can't promise: that Claude keeps something out of a draft that doesn't belong there. That rule is only an instruction. So a draft is never sent, and you read it before you paste it.

## What you see later

A saved chat message never changes. So the page doesn't store "approved" in the chat. It looks at your calendar and your tasks each time, also after a reload and on another device.

| | It shows |
| --- | --- |
| The event is in your calendar | "In your calendar" |
| You deleted that event | the button again |
| The task is done | "Done", with Undo |
| You removed the task, or it is no longer stored | "No longer open" |
| The day of the event has passed | no button |
| Nothing happened yet | the button |

There is no "Dismiss". Ignoring a proposal means no.

**Duplicates:** the app checks, not Claude. An event counts as already there if it came from this proposal, from the same task, or from the same email with the same day and time. For an event from your own words, the title, day, and time have to match. An event gets the number of its proposal, so two clicks on two devices make one event.

## What can go wrong

- **"Make it shorter" fails, because Claude doesn't see its own draft.** The page sends only the text of earlier replies. It has to add the draft, and each proposal with what became of it. Then Claude also knows what "yes" is about.
- **Claude then writes a draft as normal text, without the tool,** because it copies the style of its earlier replies. That happened with lists before. The test has a follow-up for this.
- **A question gets mistaken for an order.** "Did I answer Dana?" asks for a fact. "I need to pay the bill" is not "I paid the bill".
- **The wrong day.** "Friday" in an email can be another Friday. The tools already write the date next to such words. The proposal shows the weekday and the date, and has a button that opens the email.
- **Task finding is off.** Then there is nothing to tick, and Sherlock says so, as it does now. Events and drafts still work.
- **The Gmail link opens the wrong account** for people with several. Check it with a real account before building on it.

## Cost

Estimates for Claude Haiku 5.5, from what the agent costs now.

| | |
| --- | --- |
| One draft or proposal | about $0.003 |
| Step 5: the first call for all 213 old questions, and once more for half of them | about $0.10 |
| Step 7: the new questions, half of them twice, then all of them | about $0.12 |
| Step 7: old questions that Claude now understands differently | about $0.05 to $0.10 |
| **All paid tests** | **about $0.30** |

Each paid run is asked for first. In the app, each request counts as one of the 100 agent questions a day.

## Steps

One ticket and one commit each. Every ticket says what has to be true before it is done.

They go action by action, not layer by layer, so there is something to click after step 2.

| | Ticket | Waits for | Paid |
| --- | --- | --- | --- |
| 1 | [#20](https://github.com/thflinh/mail-sherlock/issues/20) Write the 20 test questions | | |
| 2 | [#21](https://github.com/thflinh/mail-sherlock/issues/21) Mark a task as done from the chat | | |
| 3 | [#22](https://github.com/thflinh/mail-sherlock/issues/22) Add a calendar event from the chat | 2 | |
| 4 | [#23](https://github.com/thflinh/mail-sherlock/issues/23) Write a draft in the chat | 2 | |
| 5 | [#24](https://github.com/thflinh/mail-sherlock/issues/24) Check that Claude recognises an action | 1, 2 | about $0.10 |
| 6 | [#25](https://github.com/thflinh/mail-sherlock/issues/25) Update the help, privacy, security, and terms pages | 3, 4 | |
| 7 | [#26](https://github.com/thflinh/mail-sherlock/issues/26) Measure the drafts and proposals, and fix what's wrong | 3, 4, 5 | about $0.20 |

- **Step 2 is the biggest.** It builds what the other two actions use too: the new kind of question, tools that Claude gets only then, a proposal under the reply, and its state later.
- **Step 4 starts with the Gmail link.** Try it once with a real account before the rest is built on it.
- **Step 5 can run while steps 3 and 4 are being built.** So if Claude mixes up questions and orders, we know early.

## Decisions

All decided on 2026-12-26.

1. **Only a click approves,** not a typed "yes".
2. **Only when you ask.**
3. **Drafts and proposals are two things.**
4. **Only replies,** no new emails.
5. **Ask or leave a gap,** never guess.
6. **Events come from saved tasks, from emails, and from your own words.** They go into the app's calendar, with the same Google Calendar link as in the Today view.
7. **Tasks can only be marked as done,** also people you are waiting for.
8. **One button each,** at most 10.
9. **An event can be changed before you approve it.** A draft can't be edited in its box: ask for a new one, or edit it in Gmail.
10. **No check for two events at the same time.** Sherlock would have to read your calendar for that.

These are smaller, and I chose them while writing. Say so if one is wrong:

- **A reminder counts as a reply.** "Ask Marcus again" answers your own email, so the draft is for the person you wrote to.
- **A draft is for one person,** the sender. "Reply to all" is a choice you make in Gmail.
- **If you already answered,** Sherlock says so and still writes the draft.
- **An event over several days** gets the first day, and its notes say when it ends. The app's calendar only knows single days.
- **A draft is deleted with its chat message,** after 14 days or with "Clear chat".

## Not in this plan

- **Sherlock offers something by itself,** like a reply button under "Dana needs an answer by Friday". Decide this once we know how often the prepared ones are right.
- **New emails** to someone who didn't write first.
- **Remove, reopen, move, or add a task** from the chat, and delete an event.
- **Questions about your calendar,** and a warning when two events are at the same time.
- **Save the draft in Gmail, or send it.** Every user would have to approve new permissions.
