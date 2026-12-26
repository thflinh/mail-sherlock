# Plan: better chat and search

Date: 2026-12-25  
Status: done. [PLAN-AGENT.md](PLAN-AGENT.md) replaced steps 3, 4, and 6. Its step 6, the last full test, is still open.

**Goal:** everyday questions about your mail get a complete, correct answer, on a screen that is easy to read.

## What is wrong now

The app is good at finding one fact in one email: 130 of 132 such replies were right in the last test. But every question takes that path. It finds the 5 emails closest in meaning and answers from those.

| Question | What happens now |
| --- | --- |
| "What emails did I get today?" | There is no filter for a day, only for last week, month, or year. On the test mail, 1 of the 5 results was from today. |
| "Show emails with attachments" | The server can filter attachments and unread mail, but the chat never asks it to. It showed 0 of 3. |
| "How many emails did I get this week?" | It can't count, because it sees only 5 emails. |
| "What do I have to do?" | It doesn't use the tasks that the Today tab already has. |
| "Find" something that isn't there | It still shows the 5 closest emails. |

These results are without Claude, but Claude can't fix them: it has no field to ask for a day, unread mail, attachments, or a count.

The test missed this. Of its 139 questions with an answer, 127 need one email and 12 need two. None needs more.

**On the screen:**

- Headings and tables show as symbols (`###`, `| --- |`), because only bold text is formatted.
- Summaries don't show which emails they used, and labels never show on the email cards.
- An extra empty bubble appears while a reply is being written.
- The same three buttons follow almost every reply, and a new chat gives no example questions.
- On a phone, dates run outside the cards.

## How it will work

```text
question
  -> Claude reads it (as now), and also says: which days, unread, attachments,
     sender, newest first or best match, and one of four kinds:
       fact       "When is my interview?"      best 5 emails, as now
       list       "Unread emails since Monday" filter in MongoDB, exact count, full list
       overview   "What happened this week?"   short parts of up to 30 emails
       to do      "What do I have to do?"      saved tasks, no search
  -> Claude writes the answer, with a source next to each claim
```

The first step is a call the app already makes, so it gets a few more fields, not another call.

## Rules

- **Code counts, not Claude.** Numbers and lists come from the database. Claude only writes the sentence around them.
- **Say when nothing matches.** Never fill the list with unrelated emails.
- **Every claim about an email has a source,** in summaries and overviews too.
- **"Today" is the user's day.** Mail is stored in UTC and the page sends only a date, so it has to send its offset from UTC too. (Python on Windows can't look up time zones by name.)
- **Email text is shown as React text, never HTML.** Anyone can send an email.
- **What works must keep working.** The old 161 test questions run again after each change to the answers.

## Cost

A question costs about $0.0009 now (three Claude calls). Facts, lists, and to-dos stay about the same. An overview reads more text, so about $0.002.

The paid tests for this plan come to about **$0.40**, and each one is asked for first.

## Steps

One commit each.

1. **Test everyday questions.** Add about 40: days, unread, attachments, senders, counts, overviews, to-dos, and things that aren't there. Code checks the counts and lists. Run them once to see where we start.
   - Done when: we have a score for the app as it is now. Paid run: about $0.04.
   - **Done on 2026-12-25: 5 of 40 right**, for $0.04. All 40 replies were also read by hand, and the score is fair.

     | Kind | Right |
     | --- | --- |
     | List | 0 of 16 |
     | Count | 1 of 6 |
     | Newest | 2 of 3 |
     | Overview | 2 of 7 |
     | To do | 0 of 4 |
     | Not there | 0 of 4 |

   - Claude often says why it can't answer: "the candidate emails don't include any read/unread status". It needs better data, not better instructions.
   - Two failed replies had the right content but no source, because summaries can't show one yet.
   - It also calls the user by name as if they were someone else ("Alex is driving everyone"). Fix this in step 3 of [PLAN-AGENT.md](PLAN-AGENT.md).
2. **Tidy the code, change nothing.** `main.py` has 1,660 lines and `Dashboard.tsx` has 1,476. Move search and chat to `search.py` and `chat.py`, and the chat screen to its own component.
   - Done when: all tests pass and the free search test gives the same scores.
   - **Done on 2026-12-25.** `main.py` went from 1,660 to 1,061 lines and `Dashboard.tsx` from 1,476 to 892.
   - Two more files than planned: `gmail.py` (accounts and Gmail access, which both sync and chat need) and `useChat.ts` (messages, sending, and history, apart from how they look).
   - Nothing changed: the same results for all 161 search questions, the same 126 prompts to Claude for the everyday test, and the same page in 36 steps through the chat.
3. **Search by facts.** (Replaced by [PLAN-AGENT.md](PLAN-AGENT.md).) Days, unread, attachments, and sender as real filters, with exact counts, newest first, and no limit of 5. "Find" keeps only emails that match.
   - Done when: every list and count question in the test is right. Paid run of all questions: about $0.18.
4. **Answers from many emails, and from tasks.** (Replaced by [PLAN-AGENT.md](PLAN-AGENT.md).) Overviews of up to 30 emails, summaries with sources, and to-do answers from the Today tab. If task finding is off, the reply says so.
   - Done when: at least 36 of the 40 new questions are right, and at least 153 of the old 161. Paid run: about $0.18.
5. **New chat screen.** First two pictures to choose from, then build one.
   - Replies are plain text on the page with headings and lists, not a big bubble. No new package.
   - Clicking a number opens its email. Sources are one line each, with the sentence they come from.
   - Lists have a heading with the real count ("8 unread emails since Monday") and filters for day, unread, and attachments. Changing a filter doesn't call Claude.
   - One line says what is happening ("Searching your mail", "Reading 5 emails"), with a Stop button.
   - A new chat shows four example questions. After a reply, buttons appear only when they fit it.
   - Done when: the browser check passes on desktop and phone.
   - **Done on 2026-12-26**, with no paid calls. Each reply is a letter with a postmark, written by Sherlock, an envelope with a hat. Both browser checks pass, for the chat and for the bar at the top, from 320 to 1400 px wide.
   - Different from the plan: a reply is a card after all, because that picture was chosen. Sources are only buttons that open the email, without numbers or quotes, because those made replies hard to read.
   - Also new: each step of the agent shows while it works, the history is grouped by day, the user's name comes from the mail they sent, and the bar at the top looks like the top of an envelope.
   - Not nice yet: the pages before signing in still have the old logo.
6. **Several searches for hard questions, only if needed.** (Replaced by [PLAN-AGENT.md](PLAN-AGENT.md).) If step 4 still misses questions that need more than one search, let Claude search again for those. Microsoft measured 2.6 to 7.8 times more tokens for this, and also sends only hard questions that way.

## Decisions

Decided on 2026-12-25.

1. **One box for chat and search.** A separate search page would make you choose first. Lists with filters inside the chat do the same job.
2. **Keep the cheap model (Claude Haiku 5.5).** The problem is which emails it gets, not how it writes. Claude Sonnet 5.6 costs 20 times more, so try it only if step 4 falls short.
3. **Keep the look of the Today tab:** the same fonts, round cards, and postmarks.

## Later

A "this answer is wrong" button that saves the question for the test, search in attachments, and mail older than 14 days.

## Sources

- [How Shortwave built its email assistant](https://www.shortwave.com/blog/deep-dive-into-worlds-smartest-email-ai/): first choose which data a question needs, then search by dates, names, and meaning.
- [AgenticRAG, Microsoft, 2026](https://arxiv.org/html/2605.05538): several searches find more but cost more, so easy questions take the short path.
- [Nielsen Norman Group on sources in AI answers](https://www.nngroup.com/articles/explainable-ai/) and [on chatbots](https://nngroup.com/articles/ai-chatbots-design-guidelines): sources next to claims, example questions as buttons.
