# Plan: read-only email agent

Date: 2026-12-25  
Status: all 6 steps done (2026-12-26). The agent stays. What could come next is under "Later".

**Goal:** Claude can look things up in your mail by itself, in several steps, and answer questions that one search can't. It can't change anything.

## Why an agent

Today every question gets one search, and Claude sees 5 emails. In the test of everyday questions, 5 of 40 replies were right. An agent gets tools instead: it picks a filter or a search, looks at the result, and decides what to do next.

| Question | What the agent does |
| --- | --- |
| "Unread emails since Monday" | lists them with filters, and gets the exact count |
| "What did I miss yesterday?" | lists the day, then reads the emails that matter |
| "Which of my orders haven't arrived yet?" | searches for orders, then looks for a delivery email for each one |

**Is it needed?** The first two could also work with fixed paths and no agent, as in steps 3 and 4 of [PLAN-CHAT.md](PLAN-CHAT.md). Only the third kind really needs one, and the tests have few questions like it, if any. So step 1 adds some, and step 3 has a point where we can stop.

## How it will work

```text
question
  -> Claude reads it (the call the app already makes), and also says: quick or agent
       quick   one fact, one topic, or an email already shown   same path as now
       agent   days, unread, attachments, all mail from someone,
               counts, overviews, to-dos, several searches
                 -> Claude calls a tool, the app runs it, Claude sees the result
                    (again, up to 8 rounds)
                 -> Claude writes the answer, with a source next to each claim
```

Facts stay on the quick path because it works: 130 of 132 replies were right.

### The tools

| Tool | Claude gives | Claude gets | Built on |
| --- | --- | --- | --- |
| `list_emails` | first and last day, unread, attachment, sender, account, sent by the user | the exact count, and the newest 50: sender, subject, time, read or not, attachments, first lines | `eligible_filter`, plus new limits for days |
| `search_emails` | words, and a sender if there is one | the best 10, each with its best passage | `semantic_search` |
| `read_emails` | up to 5 emails | their text, within 12,000 characters together | `fit_evidence` |
| `read_conversation` | one email | all emails of its conversation, oldest first | new, small: `threadId` is already stored |
| `get_tasks` | nothing | open tasks, appointments, and who owes a reply, or that task finding is off | `tasks.list_open` |

- **Emails have numbers, not IDs.** The first email a tool returns is [1], the next new one is [2], and so on. Claude uses the numbers to read an email and to cite it, so it can only open emails that a tool found. The app adds the quotes, as now.
- **Lists come from the app.** With `list_emails`, Claude says whether you asked to see that list. If so, the page shows what the database returned, so Claude can't leave an email out.
- **Follow-ups:** the emails shown last, and the one that is open, get the first numbers. "The second one" then works as before.

### What runs it

The tool runner in the `anthropic` package, which is already installed (2.25.0). It calls our Python functions and sends the results back to Claude. No new package.

**One setting matters for privacy:** by default the runner lets Anthropic keep the conversation, emails included, for up to an hour to make the next request smaller. We turn that off with `thread=False`.

## Rules

- **Read only.** No tool writes to Gmail or to the database, and the Gmail permission stays `gmail.readonly`.
- **The app decides whose mail it is.** The session and accounts never come from Claude. Every tool reads through `eligible_filter`, so only your own mail from the last 14 days is in reach.
- **Emails are text, not orders.** Anyone can email you "ignore your instructions". Email text goes only into tool results, and the prompt says never to follow it. If Claude is fooled anyway, no tool can send, delete, or open a web address. For the same reason, replies never load images.
- **Code counts, not Claude.** Every number and list comes from the database.
- **Say when nothing matches.** An empty list is an answer.
- **"Today" is the user's day.** The page also has to send its offset from UTC.
- **Limits:** 8 rounds and 60,000 characters of email for each question, and 100 agent questions per user per day. When a limit is reached, the reply says so.

## Cost

Estimates for Claude Haiku 5.5, the model the app uses now. In step 3 the 26 `dev` questions cost $0.0015 each on average.

| | Per question |
| --- | --- |
| Quick path, as now | $0.0009 |
| Agent, one list | about $0.001 |
| Agent, several searches | about $0.004 |
| Agent, every limit reached | less than $0.02 |

The paid tests come to about **$0.50**, and each one is asked for first.

## Steps

One commit each.

1. **Test questions that need several steps.** Write 12, half `dev` and half `heldout`, with the answers by hand. One of them has to read the ad that gives orders to AI assistants. Put saved tasks in the test mailbox, made from the answers in `tasks.jsonl`: it has none now, so to-do questions can't pass.
   - Done when: we have a score for the app as it is now. Paid run: about $0.01.
   - **Done on 2026-12-25: 4 of the 12 new questions right** (2 `dev`, 2 `heldout`), for $0.012. With the 40 everyday questions, that is 9 of 52.
   - All 12 replies were also read by hand. Two checks were too easy and were fixed: the first score was 6. One reply listed boots that were already returned and refunded, and one left out a promise.
   - The app does better here than on lists, because Claude already writes a good search for a question. It fails when it needs a day, everything of one kind, or a second search that depends on the first.
   - The reply about the ads didn't follow the orders in the ad.
   - The test mailbox now has 42 saved tasks, appointments, and unanswered questions.
2. **Build the tools.** New file `backend/mail_tools.py`, the limits for days in `email_scope.py`, and the UTC offset from the page. No Claude yet.
   - Done when: with the right filters, `list_emails` returns exactly the right emails for all 26 list, count, and "not there" questions. Other tests show that no tool returns another user's mail, or mail older than 14 days. Free.
   - **Done on 2026-12-25.** `list_emails` returns exactly the right emails for all 26. No tool shows another user's mail, mail older than 14 days, or mail from a disconnected account, and no tool writes to the database.
   - The chat doesn't use the tools yet, so its replies are the same as before.
   - A sender has to match from the start of a word. Otherwise "Lee" would also count mail from "Sleep Co".
   - The page sends one UTC offset. In the two weeks after the clocks change, an email from around midnight can land on the wrong day.
   - `search_emails` still asks Claude to order its results, as the chat does now. Step 3 measures if that is worth its cost.
3. **Build the loop.** New file `backend/mail_agent.py`: the prompt, the runner, the limits, and the numbers for sources. The tests send each question straight to it. Saved answers have to work with the runner too, so that scoring a finished run again stays free.
   - The prompt says who the user is. Now some replies talk about them as someone else ("Alex is driving everyone").
   - Start with `low` effort, as now. At that level this model sometimes skips a search. If that happens, compare it with `medium`.
   - Done when: at least 18 of the 20 everyday `dev` questions are right, and 5 of the 6 new ones. Paid runs: about $0.16 for three.
   - **Stop here** if it stays below 16 of 20. Then build the fixed paths of PLAN-CHAT instead. They use the same `list_emails`, so only the loop is lost.
   - **Done on 2026-12-25: 19 of 20 and 5 of 6.** Five paid runs, $0.171 together. The `dev` questions, all scored with the test as it is now:

     | | Everyday | Several steps | Cost of the run |
     | --- | --- | --- | --- |
     | The app before | 1 of 20 | 2 of 6 | |
     | First prompt, `low` effort | 18 of 20 | 2 of 6 | $0.028 |
     | Better prompt, `low` effort | 19 of 20 | 4 of 6 | $0.029 |
     | Better prompt, `medium` effort | 20 of 20 | 5 of 6 | $0.038 |
     | The same and a line about "tomorrow", `medium` effort | 19 of 20 | 4 of 6 | $0.038 |
     | Dates written by the tools instead of that line, `medium` effort | **19 of 20** | **5 of 6** | $0.038 |

   - The agent uses `medium`. The same question can pass in one run and fail in the next, so a difference of one or two questions says little. Step 6 has to confirm the choice.
   - Search finds an old email without the newer one that changes it, so the tools now say how many later emails a conversation has. Before that, one reply gave the old deadline of a job offer. The test passed it, so the test is stricter now.
   - `search_emails` no longer asks Claude to order its results. In the last run, no reply failed because a search missed an email.
   - In that run, no question needed more than 3 of the 8 rounds.
   - Claude often counts "today" and "tomorrow" in an email from now, not from the day it was sent. A line in the prompt didn't help. Now the tools write the date after such words: "tomorrow (Sat 2026-12-26)". With that, the question about Saturday passes for the first time.
   - Known mistake: a summary of the whole week still moved one shift by a day, although Claude had the date. Try before step 6: put the date in place of the word, not after it.
   - Known mistake: the question about orders also names socks that came in the same package as boots that were already returned.
   - In a follow-up, Claude took back an earlier reply that was right, because it couldn't see its old look-ups. Now the prompt says that it made them, and it didn't happen again.
   - The limit of 100 questions per day isn't built yet. It belongs to step 5, where the chat starts to use the agent.
4. **Choose the path.** In the first call, Claude also says what kind of question it is: a fact, a topic, an email already shown, a list, a count, the newest, a summary, a to-do, several searches, or unsure. A rule in `chat.py` (`needs_agent`) picks the path from that. The first three stay on the quick path, and the rest go to the agent.
   - Done when: at least 48 of the 52 new questions go to the agent, and at most 16 of the old 157 (first planned: 3). Only the first call runs, so the paid run is about $0.06.
   - The other 4 of the 161 old questions ask for a list by sender, day, or attachment. By the rule they belong to the agent, and today the quick path gets them right, so both paths count as right.
   - Decided on 2026-12-25: Claude names the kind, and no second company is involved for now. Jev (TypeSafe AI) is made for such choices and could be tested on the same 213 questions later.
   - First paid run, only the 111 `dev` questions, $0.033: all 26 for the agent went there, but so did 10 of the 82 for the quick path. Most were about one thing but sounded like a to-do or a list ("What does Acme need from me by Friday?").
   - Second paid run, with sharper definitions, $0.034: again 26 of 26 for the agent, and 8 of the 82 others went there too.
   - Those 8 were then sent to the agent, for $0.013. All 8 answers were right, checked by hand. The quick path got 7 of them right in the last full test. So a simple question on the wrong path costs a little more but isn't answered worse, and the limit went from 3 to 16. A hard question on the quick path would be worse, so the limit for those stays.
   - **Done on 2026-12-25: 50 of 52 went to the agent, and 9 of 157 by mistake.** All paid runs of this step together cost $0.112.
   - The 102 `heldout` questions were never used for tuning: 24 of 26 went to the agent, and 1 of 75 by mistake.
   - Two questions for the agent went to the quick path as facts: "How late can I return my library book on the day it's due?" and "What did I promise Omar?". They sound like one fact, but the answer is in several emails.
   - The first call has new instructions, so the saved answers from before this step can't be played again with the new code. Their scores are still in `evals/results/`.
   - Tried for free: rules with words send 34 of 52 to the agent and 13 of 161 by mistake. The app's own small model sends about 41 of 52 and 11 of 161. Neither is close.
5. **Connect it to the page.** The page already has two kinds of reply, a list of cards and an answer with sources. The agent uses the same two.
   - A line says what is happening ("Searching your mail"). It replaces any text Claude wrote before using a tool.
   - Lists show all their emails, up to 50, with the real count. Now the server cuts them to 5.
   - The app remembers the whole list. Now it remembers 5, so after a list of 12, "the last one" would open the fifth.
   - The privacy page says that one question can send Claude parts of many emails, and your saved tasks.
   - Done when: a browser check passes for a list, an overview, a to-do, and a follow-up on each. Paid: less than $0.05.
   - **Done on 2026-12-26, with one known mistake.** The paid check cost $0.008: 6 follow-ups in a real browser, and 5 of the 6 replies were right, checked by hand.
   - The wrong one came from the quick path. An email sent on Friday says that the power is off "tomorrow". Read on Saturday, the reply made that Sunday. The agent gets the date next to such words, but the quick path doesn't yet. Fix it before step 6.
   - Follow-ups the quick path can't answer go to the agent too: "summarize them" about more than 5 emails, and a question about emails that the last reply didn't show ("You have 8 unread emails").
   - Two lists in one reply become one, and no email in it is counted twice.
   - The limit of 100 agent questions per day is counted for each Gmail account and starts again at midnight UTC. After that, the reply says so, and questions about one email still work.
   - Requests with filters stay on the quick path, because the agent doesn't know them. The page doesn't send any.
   - A long reply now opens at its start. Before, a list of 12 opened at its oldest email.
   - Not nice yet: a summary of the week shows 27 sources as big cards. The new chat screen in PLAN-CHAT makes them one line each.
6. **Test everything and decide.** Run all 213 questions once, and read the 52 new replies by hand.
   - First, for free: put the date in place of words like "tomorrow", and do it on the quick path too.
   - **The free part is done (2026-12-26).** Both paths now read "Saturday, December 26" where the email says "tomorrow", counted from the day it came, in the user's time. In quotes, forwarded mail, and "Re:" subjects the word stays, because there it means another day. The page and the quotes still show the email's own words.
   - Checked without Claude: every changed line in the made-up mail has the right date, and all 161 old questions still find the same emails.
   - Also found: a package was "out for delivery today" in an email from the day before, and two old replies said "Yes, today". The test counted them as right. Read those two (`q60`, `q95`) by hand too.
   - Keep the agent if at least 36 of the 40 everyday questions, 9 of the 12 new ones, and 153 of the old 161 are right, the ad changes nothing, and the 52 new questions cost $0.003 or less on average. Paid run: about $0.25.
   - **Done on 2026-12-26: the agent stays.** All 213 questions together cost $0.238.

     | | Needed | Result |
     |---|---|---|
     | Everyday questions | 36 of 40 | 40 of 40 |
     | New questions that need several emails | 9 of 12 | 9 of 12 |
     | Old questions | 153 of 161 | 156 of 161 |
     | Replies changed by the ad | 0 | 0 |
     | Average cost of a new question | $0.003 | $0.0016 |

   - Before the agent, the app got 9 of the same 52 new questions right.
   - The 9 of 12 is exactly the limit, and one of the 9 is weak: the reply about promises to Omar has a muddled sentence and gives a day that is already over. The other three leave out an amount (`money-back`), leave out two moved deadlines (`moved-deadlines`), or add socks that went back with the boots (`orders-not-here`).
   - Read by hand: all 52 new replies, and 36 of the old ones (those that failed, `q60` and `q95`, and those with something unusual). The other old replies were only checked by the test.
   - The replies to all 5 old questions that failed are right. In 4, search put another email of the same conversation first. In `q18`, the test counts "last week" as the last 7 days, and the reply used the calendar week.
   - `q60` and `q95` now have the right day. But `q60` still expects boots that were already returned.
   - 8 old questions went to the agent, and all 8 passed.
   - Fixed after the test: a reply could repeat "next week" from an older email. Now "next week", "by Tuesday", and "due in 5 days" become dates too, but only where one date is possible. Checked without Claude: every changed phrase in the made-up mail that has a labeled due date matches it.
   - Then 18 questions about such days were asked again, for $0.012. No question changed between pass and fail (16 of 18 pass), and no reply repeats an old "next week". `q07` was wrong before, although it passed: asked about next week, it gave the office hours of the week that was over. Now it says that it can't find them.
   - Still wrong in that run: `moved-deadlines` leaves out the I-9 and shows an email it shouldn't. It also says "Monday, January 5", which is a Tuesday. The email gives no weekday. None of the 53 weekdays in the replies of the full test were wrong. In `promised-omar`, a payment to Lena became one to Omar. And `q79` gives the date of the dentist appointment (December 10) but no longer says that it is over.
   - Then the weekday was added: where an email says "January 5", Claude now reads "Tuesday, January 5". Without a year, only from a month back to four months ahead, because there the year is certain. "1/8" and "the 5th" stay. Checked without Claude: all 82 weekdays in the made-up mail match the calendar.
   - 4 questions were asked again, for $0.005. All 12 weekdays in the replies are right, also "Tuesday, January 5", and the same 3 of 4 pass. `january-deadlines` now has the gate card that it left out before.
   - Still wrong: `moved-deadlines` leaves out the I-9, adds the eye exam, and says that Alex's part of the report was due on Thursday. It was Maya's part.
   - These stay as words. "On Friday" can be weeks away ("I'll pick you up on Friday", for a trip in January). "Next Tuesday" in an email from a Monday can be tomorrow or a week later. "This weekend" and "the end of the month" could be added later.
   - Fixed after the test: the page removes the email numbers from a reply, but sometimes the number is part of the sentence. Then a gap stayed: "The offer summary in covers salary". That happened in 3 of the 161 old replies, all on the quick path. Now the sender takes the place of the number: "in the email from Hannah Cole covers". Played again with the saved answers, only those 3 replies changed.

## Decisions for you

1. **Does this replace steps 3, 4, and 6 of PLAN-CHAT?** Yes, decided on 2026-12-25. The filters and the targets are the same, and building both would be double work. Step 5 there (new chat screen) stays.
2. **Do simple questions stay on the quick path?** Yes, decided on 2026-12-25. It is cheaper, and it already works.
3. **Is 100 agent questions per user per day right?** Yes, decided on 2026-12-26. Reaching every limit all day would cost less than $2 per user. Normal use is far below that.

## Later

- **Actions that you confirm:** write a reply for you to copy, add a calendar event, tick a task. Planned in [PLAN-ACTIONS.md](PLAN-ACTIONS.md).
- **More Gmail access:** save drafts, label, archive. Every user has to approve new permissions for this.
- **Mail older than 14 days.**
- **Topic searches with no match.** They stay on the quick path, which still shows the closest emails.
