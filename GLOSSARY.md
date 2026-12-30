# Mail Sherlock

An assistant that answers questions about the user's last 7 days of Gmail, and keeps track of what they have to do.

## Language

**Task**:
Something the user has to do themselves, found in their mail, with or without a deadline.
_Avoid_: To-do, action item

**Appointment**:
Something at a set time that the user booked, agreed to, or is personally invited to. Once its day has passed it is over, never overdue.
_Avoid_: Event, meeting

**Waiting for a reply**:
Something the user asked for in an email they sent, and nobody has answered yet.
_Avoid_: Missing reply, follow-up, pending

**Watch**:
An email the user expects, described in plain words, which Sherlock looks for in new mail. The user does not have to have written to anyone. It ends with the first email that clearly fits, unless the user wants to hear about every one, or after 30 days.
_Avoid_: Alert, monitor, reminder, watchlist entry

**Task finding**:
Looking for tasks, appointments, and questions waiting for a reply in the user's new mail. It also closes a task or an appointment when a new email shows that it is over. It is off until the user turns it on.
_Avoid_: Task extraction, scanning

**Today view**:
The screen that lists every open task and appointment, and who the user is waiting for. Under "Closed" it has what the user or Sherlock closed in the last 7 days. If someone else's email says that something is over, its card asks the user. It is always up to date.
_Avoid_: Today tab, task list

**Watching view**:
The screen that lists every running watch and what happened to it so far, and the ones that ended in the last 14 days. Each can be stopped there, or go on. A new one starts in the chat.
_Avoid_: Watching tab, watchlist, tracking

**Case**:
One job application that Sherlock follows over many emails, from the first confirmation to the final answer. It keeps short facts about what happened, never the text of the emails.
_Avoid_: Application, project, workflow

**Cases view**:
The screen that lists every case with its stage, its history, and what comes next.
_Avoid_: Cases tab, pipeline, job tracker

**Calendar event**:
An entry in the app's own calendar, typed in by the user or added from a task or an appointment. If the user connected Google Calendar, it has a copy there, which moves and goes with it.
_Avoid_: Appointment

**Conflict**:
Another event in the user's main Google calendar during the hour of an appointment or a proposed calendar event. Sherlock only shows it.
_Avoid_: Clash, overlap, double booking

**Daily message**:
The one message a day that Sherlock writes first in the chat: the tasks and appointments that are overdue, due today, or due in the next 3 days, and what Sherlock closed or moved since the last one.
_Avoid_: Reminder, notification, digest, morning brief

**Draft**:
A reply to an email in the user's mailbox that Sherlock wrote. The user can save it as a draft in Gmail or copy it. Sherlock never sends it.
_Avoid_: Suggested reply, Gmail draft

**Proposal**:
A change that Sherlock prepared because the user asked for it: a new calendar event, a task or a "waiting for a reply" marked as done, or a watch that starts or stops. Nothing changes until the user approves it with a click. Sherlock offers only one kind without being asked: a new watch, when the user asked about an email that has not come yet.
_Avoid_: Suggestion, action, pending change

**Style note**:
A few lines that say how the user writes, learned from emails they sent. Sherlock uses it only to write drafts. There is none until the user asks for it.
_Avoid_: Writing profile, persona, tone of voice

### Testing the replies

**Review**:
Going through the replies to the owner's own questions and marking each as right or wrong, with a short reason. It covers only the mail of the person who runs the project, never that of other users.
_Avoid_: Feedback, rating, labeling

**Mistake**:
A reply with a wrong fact, something important missing, or a source that does not belong to it. A reply that is only too long or oddly worded is not one.
_Avoid_: Bug, failure, bad answer

**Test question**:
A made-up question about made-up mail, with a known right answer.
_Avoid_: Eval, case, sample

**Held-back question**:
A test question whose result nobody looks at until a release. Once a change was made because of it, it is no longer held back.
_Avoid_: Heldout, hidden question

**Release**:
The moment before a change to the chat's instructions, the Claude model, or the search is committed. Other changes to the app are not releases.
_Avoid_: Deploy, version, launch
