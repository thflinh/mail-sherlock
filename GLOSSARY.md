# Mail Sherlock

An assistant that answers questions about the user's last 14 days of Gmail, and keeps track of what they have to do.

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
Looking for tasks, appointments, and questions waiting for a reply in the user's new mail. It is off until the user turns it on.
_Avoid_: Task extraction, scanning

**Today view**:
The screen that lists every open task and appointment, and who the user is waiting for. It is always up to date.
_Avoid_: Today tab, task list

**Watching view**:
The screen that lists every running watch and what happened to it so far, and the ones that ended in the last 14 days. Each can be stopped there, or go on. A new one starts in the chat.
_Avoid_: Watching tab, watchlist, tracking

**Calendar event**:
An entry in the app's own calendar, typed in by the user or added from a task or an appointment.
_Avoid_: Appointment

**Daily message**:
The one message a day that Sherlock writes first in the chat: the tasks and appointments that are overdue, due today, or due in the next 3 days.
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
