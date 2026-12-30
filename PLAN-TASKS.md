# Plan: tasks, waiting for a reply, calendar

Date: 2026-12-25  
Status: steps 1 to 5 done. Next: step 6.

**Goal:** open the app and see what you have to do, by when, and why, without asking.

A new **Today** tab next to the chat shows:

- **To do:** each task with its deadline, the reason, and the sentence from the email that says so. Click it to open the email, tick it when it's done, or remove it if it's wrong.
- **Appointments:** interviews, bookings, visits, and personal invitations, with their day and time. Not events that a newsletter tells everyone about.
- **Waiting for a reply:** people who owe you an answer. An answer *you* owe is a task ("Tell Lena whether you're in"), so it's under To do and isn't listed twice.
- **Add to calendar:** one click on any task with a date that hasn't passed.

## How it works

```text
sync finds new mail (every 10 minutes while signed in, as now)
  -> skip Gmail's Promotions and Social mail         no Claude
  -> one Claude call per conversation with new mail  the only cost
  -> check the answer, save it in MongoDB            no Claude
Today tab reads the saved tasks                      no Claude
```

**Why per conversation:** one email can't show that a task is finished. The insurance company asks for a receipt, and your reply sends it. Claude gets the conversation and its open tasks, and returns:

| Field | Meaning |
| --- | --- |
| New tasks | What, why, due date, the email's own words for the date ("next Wednesday"), and a quote |
| Finished tasks | Which open tasks the new mail shows are done |
| Waiting | What you asked for in a sent email and haven't got an answer to |

Saved tasks are never rewritten, so one you ticked doesn't come back. When a deadline moves, the old task is closed and a new one is added.

## Rules

- **No invented tasks:** a task is saved only if its quote is really in the email.
- **You decide:** the app never sends, pays, or deletes anything. A fake email can still create a fake task, so every task shows its sender.
- **Cost limit:** at most 100 calls per user per day, newest mail first. If some mail is still unchecked, the tab says so.
- **A failed call never stops the sync.** That mail is checked again next time.

## Cost

Measured in step 2: $0.0004 per conversation, so around **$0.10 per user per month** for 500 emails, half of them promotions. The first check, of the last 3 days of mail, costs about a cent.

## Steps

One commit each.

1. ~~**Test set (free).**~~ Done. 59 conversations, 26 of them new, with the answers written by hand: 41 tasks to find, 15 appointments, 11 replies the user is waiting for, and 24 conversations with no task or appointment. The hard cases include deadlines that move, tasks that a reply finishes, a request to someone else, ads that say "Action required", a phishing email, and an email that gives orders to AI assistants. Half is for tuning (`dev`), half only for reporting (`heldout`). Files: `backend/evals/tasks.jsonl` and `task_emails.json`; the format is explained in `harness.py`.
2. ~~**Find tasks.**~~ Done. `backend/tasks.py` runs after each sync, for users who turned it on. Emails now also keep To and Cc. "Delete my data" removes tasks, and the privacy page is updated. The first test on held-out mail missed the targets, so its mistakes were fixed and 21 new conversations were written to test the fixes:

   | Email by email | Target | New conversations | All 80 |
   | --- | --- | --- | --- |
   | Tasks found | 90% | 11 of 11 | 52 of 52 |
   | Dates right | 95% | 17 of 18 (94%) | 69 of 72 (96%) |
   | Shown tasks that are wrong | 10% or less | 0 of 18 | 2 of 75 (3%) |
   | Appointments found | none | 7 of 7 | 20 of 22 |

   - First sync, with a whole conversation at once: 10 of 11 tasks found, 13 of 13 dates right, 1 of 17 shown wrong.
   - Known gaps: "Friday" in an email about a later event can become this Friday, and one line in a long notice can be missed.
   - Run it again: `python -m evals.run_task_eval --answers evals/results/tasks.jsonl`. It costs about $0.10, and after that it's free until the model, a prompt, or the test mail changes. The answers of the runs above are in `2026-12-25-tasks.jsonl`, but they can't be used again, because they don't say which model they come from.
3. ~~**Today tab.**~~ Done. It has the button that turns task finding on or off, and lists what's overdue, due today, in the next 7 days, later, and without a date. You can tick a task, remove it, undo both, and open its email.
   - It fills the conversation area. The question box stays, and asking something goes back to the chat.
   - Once task finding is on, the app opens on this tab.
   - After turning it off, no more mail is sent to Claude, even if a sync is running. Tasks found so far stay.
   - Each task shows the sender's address, not their name, because a fake email can carry any name.
   - An appointment disappears the day after it. Only tasks can be overdue.
4. ~~**Waiting for a reply.**~~ Done. It's the last group in the same tab. Someone appears on it after 3 days without an answer, longest wait first, with the question you asked and the address you sent it to.
   - It disappears when an answer arrives. "We'll get back to you" isn't an answer. If they answered by phone, tick it.
   - In step 2's test, checking email by email, 12 of 12 were found, and 1 of 13 shown was wrong: it stayed open after the question was settled.
5. ~~**Calendar.**~~ Done. Each task or appointment from today on has a button that saves it to the app's calendar, and a link that opens Google Calendar with the event filled in. Neither needs more access to Google.
   - In Google Calendar, an event with a time lasts an hour, and one without a time lasts all day. You can change it there before saving.
   - Events saved from an email can now be deleted in the Calendar panel. Then the button comes back.
   - An event doesn't follow its task: if a deadline moves, delete the old event and add the new one.
6. **Try it on real mail** for a week, and turn each mistake into a test.

## Decisions

1. **Off until the user turns it on** (decided 2026-12-25). Today Claude sees a short preview of some new emails, and full text only when you ask a question. This feature sends it the text of most new mail automatically, so it needs a yes.
2. **A task is kept until a week after its deadline** (decided 2026-12-25). Emails are deleted after 15 days, but a deadline can be later. A task without a date goes when its email does. Deleting all of its emails in Gmail always deletes it.
3. **Appointments are shown too** (decided 2026-12-25). An interview or a dentist visit isn't a task, but you'd want to see it, and it's what a calendar button is most useful for.
4. **Only the last 3 days are checked** (decided 2026-12-25, was all 14). A full inbox took days to catch up at 100 conversations a day. An older email is read only when its conversation has newer mail. If the app is off for more than 3 days, what is older than that isn't checked.
5. **A reminder joins the task it repeats** (decided 2026-12-27). A reminder is often a new conversation, so the same task was listed several times.
   - When Claude finds something, a second, small call compares it with up to 50 items saved from other conversations. If it isn't sure, or the call fails, both stay.
   - One call for both was tried first. With the saved items in its prompt, Claude overlooked tasks: 10 of 12 found in conversations with one email, instead of 12 of 12.
   - Measured with 14 made-up mailboxes, 7 with a real reminder and 7 with a look-alike: all right, both step by step and as a first sync. In the 80 other test conversations nothing was joined by mistake, and what is found there didn't change.
   - The app decides what happens then. With the same date, the email is added to the task. A new date counts only from the sender of the task's first email, because anyone can send one. Otherwise both stay.
   - A reminder never opens a task again that you ticked or removed. A new date makes a new task.
   - Conversations are checked one after the other, oldest first, so reminders that arrive together find each other. This makes the first check slower.
   - A task now stays until all its emails are deleted in Gmail.
   - Vector search for the saved items was left out: a user has few of them, and it could miss the right one.
6. **What Sherlock changed is visible and can be undone** (decided 2026-12-29, [issue #62](https://github.com/thflinh/mail-sherlock/issues/62)). Before, a task that an email closed was simply gone.
   - "Closed" at the bottom of the tab has what was closed in the last 7 days, by the user or by Sherlock, with the email that was the reason. A task stays that long even if its deadline is long over.
   - A moved task shows only its new date. For 7 days, its details name the old one, with an undo. A case that moves a task does the same. Undo changes only the task, not the case.
   - After an undo, the same email can't close or move the task again. Another one can.
   - The daily message says in one line what Sherlock closed or moved since the last one.
   - Claude doesn't say which email closed a task. If several new ones came in one conversation between two checks, the newest is shown as the reason.
   - A reminder that joined the wrong task can't be taken out. In the test that never happened.
7. **An email in another conversation can close a task** (decided 2026-12-29, [issue #63](https://github.com/thflinh/mail-sherlock/issues/63)). "We received your payment" is often a new conversation, and then the task stayed open.
   - One more small call for each conversation with new mail gets the open tasks and appointments from other conversations, and says which ones are over. Without any, there is no call. It has a prompt of its own, for the reason in decision 5.
   - The same company closes a task: the same domain, or one that is part of the other. For free mail like Gmail, and at the user's own school or work, it has to be the same address. An email that the user wrote closes a task too.
   - Anyone else only causes a question on the task's card. "Yes" is the same as the tick. After "No", that email never asks again.
   - The sentence that Claude names has to be in the email, and the email has to be newer than the task's. If Claude isn't sure, nothing happens.
   - "Waiting for a reply" is left out. An answer in a new conversation needs its own rules.
   - Known gap: in a first check, a task that is found after the email that ended it stays open.
   - Known gap: if a visit is canceled, a task that belongs to it can stay open, like "Send us your shoe size".
   - Measured with 28 made-up mailboxes in `backend/evals/endings.json`: emails that end something, and look-alikes like a payment for another month. Each was checked step by step and as a first sync.
     - The 11 for tuning were all right at once. Of the 11 held back, 10 were right step by step and all as a first sync. The mistake: a canceled visit left "be at home for it" open.
     - After a small change of the prompt, all of these 22 were right. Of 6 new mailboxes, 5 were right. The other one is the gap above.
     - Nothing was closed or asked by mistake, also not in the 80 other test conversations.
   - Each of these calls cost $0.00017, so about $0.04 more per user per month for 500 emails, half of them promotions. With more than 15 open tasks, a call cost $0.00025 on average.

## Later

Unsubscribe suggestions, bills and subscriptions, job applications, and deliveries. Most of them can use the same Claude call.
