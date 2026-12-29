# Plan: one chat

Date: 2026-12-26  
Status: all steps are built. Claude remembers 6 messages, not 10. The script of step 5 has run on the local database. Left: the server, if its database is from before December 26, 2026.

**Goal:** one chat that goes on, like in WhatsApp or Messenger. You can scroll back 14 days, but Claude remembers only the last messages.

## What changes

| | Now | After |
| --- | --- | --- |
| Chats | many, the newest 20 are kept | one |
| You can scroll back | as far as a chat goes | 14 days, up to the newest 200 messages |
| Claude remembers | the whole open chat, however old and long | the last 6 messages from today |
| "The second one" | the last list in the chat, even from last week | the last list Claude still remembers |
| Chats are deleted | when you delete them | 14 days after each message, or with "Clear chat" |
| On the page | New chat button, History panel | Clear chat, a line for each day |

There is still no long-term memory: nothing is learned about you and kept.

## How it will work

```text
you ask a question
  -> the page takes the messages before it: the last 6, only from today
  -> Claude gets those and the question                     as now, only fewer
  -> the reply ends (finished, stopped, or failed)
  -> the page sends only the new question and its reply
  -> the server adds them to the chat                       it never replaces older ones
MongoDB deletes each message 14 days after it was written
```

- **Each message is its own record,** in a new collection, `chat_messages`. MongoDB can then delete old ones by itself, as it already does with mail. Now the page sends the whole chat after every reply, and the server replaces what it had.
- **The limits for Claude are in one place,** in `useChat.ts`. The page already knows when each message was written.

## What can go wrong

- **Mixed topics.** You ask about a job, then about shoes, and Claude connects the two. In one long chat this happens more often, so step 1 tests it before anything is built.
- **"Tomorrow" from yesterday.** A reply from last night says "your interview is tomorrow", and this morning that would be the wrong day. Claude starts fresh every day, so it never sees yesterday's messages and this can't happen. The price: a chat that goes past midnight loses its memory once.
- **Two devices.** Now the phone can erase messages from the laptop, because each saves its own copy of the whole chat. Adding instead of replacing fixes that. The page also loads new messages when you come back to its tab.
- **You see more than Claude remembers.** If you ask about a reply from three days ago, Claude doesn't know it. On each new day the page shows the greeting and the example questions again, below the old messages, so you can see that it starts fresh.
- **The logo clears the chat.** A click on "Mail Sherlock" starts a new chat now. With one chat, that would delete everything. From now on it only goes back to the chat.

## Cost

- **Each question:** 6 earlier messages add about $0.0001 for the agent, and less on the quick path. Long chats get cheaper than now, because the amount no longer grows.
- **Paid tests:** about **$0.20**, and each one is asked for first.

## Steps

One commit each. Deploy steps 3 to 5 together, or the old chats are missing until step 5.

1. **Test mixed topics first.** A new option for the everyday test puts 5 other questions and their replies in front of each question. They come from the saved replies of the last full test, so no new answers have to be written by hand. Also ask 30 of the old questions this way that were right last time, because they take the quick path.
   - Done when: at least 47 of the 52 everyday and new questions are right (49 without the extra messages), and 28 of the 30 old ones. Read the replies by hand too: none may use an email from the other topics by mistake.
   - If it falls short, try 6 messages instead of 10.
   - Paid runs: about $0.05 for the 26 `dev` questions, then about $0.13 for all 82.
   - **The test is built (2026-12-26):** `--earlier 5` in `run_everyday_eval.py`, and `--earlier 3` for 6 messages. The 5 questions share no email with the one that is asked, so no earlier reply gives the answer away. The list of the last reply comes along too, as the page sends it. The 30 old questions include all 12 follow-ups that were right, like "the second one", because a long chat can confuse those the most.
   - The 49 without extra messages is from before the last three fixes (gaps, dates, weekdays), so it's a fair comparison but not an exact one.
   - **First paid run (2026-12-26), the 26 `dev` questions after 10 messages, $0.045:** 25 of 26 pass, as many as without the messages. All 26 replies were read by hand: none mixes up two topics. In two of them, an email also belongs to an earlier topic, but it is right there.
   - One reply passes but is wrong: `marcus` says that Marcus still waits for the wifi password, although he got it. So by hand it is 24 of 26, and 25 without the messages.
   - Claude looks up less in a long chat: 43 look-ups instead of 51, fewer for 8 questions and more for 1. That is why `final-round-news` misses the news and `marcus` misses the reply.
   - 3 replies lost their list and became one block of text. The page sends earlier replies without their line breaks, and Claude probably copies that style.
   - After that run, two changes: the agent's instructions say that a new question needs as many look-ups as the first one, and the page and the test keep the line breaks of earlier replies.
   - **Second paid run (2026-12-26), all 82 questions after 10 messages, $0.122:** 44 of 52, so it **falls short** (needed: 47), and 29 of the 30 old ones (needed: 28). All 82 replies were read by hand: none uses an email from another topic by mistake.
   - Seven questions are right without the messages and wrong with them, two are the other way around, and `moved-deadlines` is wrong both times:
     - `today-university`: the agent mistyped the user's address, and the tool answered "0 emails" instead of saying that this account doesn't exist. So the reply says that nothing came, which is false. **Fixed after the run:** the tool now says so and names the right accounts.
     - `from-maintenance`: found all 3 emails, but didn't show the list.
     - `final-round-news`: misses the news about Acme, as in the first run.
     - `unanswered`: names 2 people instead of 7.
     - `applications`: right, but also mentions the I-9, which isn't about an application.
     - `library-closing` and `promised-omar`: the quick path had the missing fact in its prompt and left it out. The earlier messages are never in that prompt, so they can't be the direct cause.
   - Three replies pass with a mistake in them: `overview-week` says "Sunday, Dec 28" (it's a Monday), `overview-yesterday` calls today "tomorrow", and `q22` says that the email calls the interview the final round.
   - The new sentence helped little: 82 look-ups instead of 94, over the 50 questions that can be compared. The lists are mostly back, in 2 of the 3 replies.
   - **Third paid run (2026-12-26), the 52 questions without earlier messages on the same code, $0.085:** 48 of 52. So the date changes aren't the reason, and 10 messages probably cost about 3 or 4 questions. One run each isn't proof: 6 questions are right only without them, and 2 only with them.
     - Claude looks up less with them: 85 look-ups instead of 104, over the 51 questions that can be compared. The next run shows that this alone doesn't explain the lower score. `final-round-news` found the news both times without messages, and missed it both times with them.
     - `library-closing` is right here, and the messages can't have caused that miss, so some of the difference is chance.
     - `promised-omar` misses the hike photos here too. It was right before the date changes: the email now says "by Tuesday, December 22", which has passed. That may be why Claude leaves the promise out, but it isn't tested.
   - **Fourth paid run (2026-12-26), the 52 questions after 6 messages, $0.086:** 48 of 52, as many as without messages, so **step 1 passes with 6**. All 52 replies were read by hand, and none mixes up two topics. The 30 old questions ran only after 10 messages, where 29 were right.
     - Wrong: `file-this-week` adds a file from last weekend, `overview-yesterday` leaves out the heating and the HDMI cable, `library-closing` leaves out 10 PM, and `moved-deadlines` is wrong in every run.
     - Four replies pass with a mistake in them: `ski-weekend` says January 15 to 17 (the email says 16 to 18), `january-deadlines` says "Thursday, January 8" (it's a Friday), `promised-omar` says that you never answered about the photos (the search missed your reply), and `marcus` has holes in its text, because Claude used the emails' numbers as words: "three emails: [1], [2], and [3]" (fixed after the run: the page now shows their subjects there). So by hand it is 44. In the same way it is 42 after 10 messages, and 47 without any (`unanswered` puts an email from this week "earlier in the month").
     - Claude looks up as little as after 10 messages (87 instead of 105), and still gets 48. So fewer look-ups don't explain the 44, and part of the difference between 6 and 10 can be chance. 6 is the safer choice, and the cheaper one.
   - The four paid runs cost $0.34, more than the $0.20 planned for all tests.
2. **Limit what Claude remembers.** The page sends the last 6 messages from today, by the user's own clock, and only a list from one of those.
   - Done when: in a browser, the page sends 6 messages of a long chat, and none from the day before. Free.
   - **Done (2026-12-26):** checked in a browser, in New York and in Tokyo time. Of a chat with 4 messages from yesterday and 10 from today, the page sends the last 6 and the new question. A message from 11:55 PM yesterday isn't sent, and neither is a list from before the last 6. The whole chat stays on the page and is still saved.
3. **Store one chat.** `GET`, `POST`, and `DELETE /chat/history` read, add to, and clear the one chat. The two addresses for a single old chat go away, and so do the History panel and the list of chats.
   - "New chat" becomes "Clear chat" in the account menu. It asks first, because the messages are deleted.
   - The logo only goes back to the chat.
   - The side panel keeps only the calendar.
   - The privacy page says 14 days instead of "your 20 most recent chats". It also says that a question is sent with "the messages in that chat", but now it is at most the last 6 from today.
   - Done when: tests show that messages from two browsers are both kept, that nobody can read or clear another user's chat, that messages older than 14 days don't come back, and that "Disconnect and delete my data" removes the chat. Free.
   - **Done (2026-12-26):** all of these are tests now, and a real MongoDB kept all of 20 saves at the same moment and deleted expired messages by itself.
     - Checked in a browser with two devices: a finished, a stopped, and a failed reply are each saved once. If a save fails, those messages go with the next reply. Coming back to the tab brings the messages of the other device, and an empty chat after a clear. A reply that is being written while you clear the chat isn't saved.
     - On a phone, the column with the icons is gone, because only the calendar was left in it.
     - Until step 5 has run, the old chats are still stored but no longer shown. "Disconnect and delete my data" deletes them too.
4. **Show the days.** A small line, "Today", "Yesterday", or "Wed, Dec 23", before the first message of each day. The greeting and the example questions come back on each new day.
   - Done when: a browser check passes on desktop and phone, for an empty chat, a chat over several days, and the first question of a new day. Free.
   - **Done (2026-12-26):** checked on a desktop in New York time and on a phone in Tokyo time. The greeting is there when the newest message isn't from today, and then Claude gets only the new question. If the tab stays open until the next day, it moves down to the new greeting when you come back.
   - Also new: Chat, Today, and Calendar are icons in one column on the left, and on a phone in the top bar. The calendar opens as a glass bubble over the page, so the chat keeps its full width.
5. **Move the old chats.** A script that runs once, `scripts/keep_newest_chat.py`. For each user it moves the messages of the newest chat that are not older than 14 days, and deletes everything else in `chat_history`. A message without a time gets the time its chat was last saved.
   - It has a dry run that only counts, like `migrate_accounts.py`. If that script hasn't run yet, it goes first, because it still moves old chats.
   - Done when: tests pass, and you have seen the numbers of the dry run. **The real run deletes chats for good, so it is asked for first.**
   - **Done on the local database (2026-12-26), not on the server yet.** `migrate_accounts.py` had to run first. Before that, chats written with the last version before step 3 were moved with the real command in an empty MongoDB, and then opened in the new page. The dry run gives the same numbers as the real run, and a second run changes nothing.
     - The newest chat is the newest one with a question in it. Old versions also saved chats with only a greeting, and those would have won.
     - In a chat from before and after December 26, the messages without a time get the time of the next message that has one. With the time of the last save, they would come after it.
     - The commands are at the end of `DEPLOYMENT.md`. Until the script has run, old chats are stored but not shown.

## Decisions

1. **One chat instead of many.** Decided on 2026-12-26.
2. **Keep the newest chat and delete the others.** Decided on 2026-12-26.
3. **The logo doesn't start a new chat.** Decided on 2026-12-26.
4. **No date fix for old chat messages.** Decided on 2026-12-26. Claude starts fresh every day instead.
5. **14 days and 6 messages.** 14 days is what the app keeps of your mail. 6 messages are 3 questions with their replies. The plan began with 10, but too many answers were wrong with them in step 1 (2026-12-26).
6. **The daily message comes later.** Decided on 2026-12-26. It isn't part of steps 1 to 5.

## Not in this plan

- **The daily message.** A future feature, described below.
- **Long-term memory,** such as "Maya is my sister".
- **Search in old messages.**
- **Seeing a reply on two devices while it is being written.** The other device shows it when you come back to it.

---

## Future feature: a daily message from Sherlock

**Not now.** This is the idea, so that nothing gets lost. It needs the one chat first. The days, the deadlines, and all start values in the settings are suggestions.

Once a day, Sherlock writes first: what you have to do, and by when.

```text
Good morning, Alex.

Overdue
- Pay the electric bill (Thu, Dec 24)

Today
- 10:00 Final interview at Acme
- Send Dana the signed lease

Next 3 days
- Mon, Dec 28: Return the library book

2 more in the Today tab.
```

- **Free.** The app writes it from the tasks it has already saved, the same ones as in the Today tab. Claude isn't asked.
- **Short.** At most 7 lines, the most urgent first. If nothing is due, it is one line: "Nothing is due in the next 3 days."
- **Every line has its source.** A click opens the email, as in other replies. A fake email can create a fake task, so the sender is shown too.
- **It is a snapshot.** It doesn't change when you tick a task later. The Today tab is always up to date.
- **It takes the place of the greeting.** The example questions stay below it.

### Its settings

"Daily message" in the account menu opens them, and so does a small "Change" link under the message.

| Setting | Choices | At the start |
| --- | --- | --- |
| Daily message | on or off | on, for people who use task finding |
| Time | any time of the day | 8:00 |
| Days | every day, or Monday to Friday | every day |
| Deadlines | today, the next 3 days, or the next 7 days | the next 3 days |

- **It needs task finding,** which is off until the user turns it on. Without it there are no tasks, so the settings say so and offer to turn it on.
- **What the time means:** from 8:00 on, the message is there. If the app is open, it appears at 8:00. If not, it is there when you open the app later that day. The app can't notify you while it is closed (see the end).
- **A new time counts right away,** but there is never a second message on the same day. A day on which you don't open the app gets no message.

### What to watch out for

- **Claude doesn't know the daily message.** Claude needs a user message first, so the app drops everything before it, and "tell me more about the first one" would fail. The app has to add the question that the message answers: "What do I have to do?" It also saves one email for each line, so "the third one" is the third line, even if two lines come from the same email.
- **Two daily messages.** The phone and the laptop can ask at the same time, and after "Clear chat" the message would come back. The server saves the day of the last message with the settings, so there is one per day.
- **Tasks are missing.** If new mail is still being checked, the message waits until that is done.
- **Nobody sees it.** For people who use task finding, the app now opens on the Today tab. With a new daily message it should open on the chat, and on the Today tab for the rest of the day. Not decided yet.

### Steps, when we build it

1. **Write the daily message.** New file `backend/daily.py`. The page asks for the message when it opens, when you come back to its tab, and at the set time if it stays open. It sends its offset from UTC, so the server knows the user's day and time. The settings already count, with the values from the table above.
   - Done when: with the tasks of the test mailbox, the message has the right lines in the right order, for a normal day, a day with nothing due, and more than 7 lines. Other tests show one message per day with two browsers and after "Clear chat", none before the set time or on a day that is off, and none without task finding. "The third one" opens the email of the third line. Free, except two follow-ups in a browser for less than $0.01.
2. **Add the settings.** The form in the account menu, and the "Change" link. They are stored with the Gmail account, so "Disconnect and delete my data" removes them too. The privacy page mentions the daily message.
   - Done when: a browser check passes on desktop and phone: turn it off and on, change the time, the days, and how far it looks ahead, and see that each one counts. Free.

Deploy both together, so that nobody gets a message they can't turn off.

**Even later: a notification while the app is closed,** on the phone or by email. The set time would then be a real reminder. It needs its own plan: the browser's permission or a service that sends email, and a job on the server that runs at each user's time.
