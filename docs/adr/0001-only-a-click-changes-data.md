# In the chat, only a click changes data

Sherlock can prepare a calendar event or mark a task as done, but Claude has no tool that saves anything. Its tools only describe the change, the page shows it as a proposal, and the user's click sends it to the same addresses that the Today view uses. Anyone can send the user an email with orders for an AI, so a tool that writes would let a stranger try to change the user's data.

This is about the chat. Task finding, which the user turns on, still saves and closes tasks by itself after a sync. A watch, which the user also starts, ends by itself after a sync in the same way. An email could trick it into ending, so the message about it is always shown and has a button to go on.

Cases, which the user also turns on, are saved after a sync too: news about a job application opens a case, adds a line to one, or moves the date of a task that is about the same thing. An email could trick them into that. So each line shows its sender, removing it undoes everything it changed, and someone who is new in a case can't move, cancel, or close anything without the user's click. In the chat, Claude can only read cases.

## Considered options

- **Tools that write, after the user types "yes".** It feels more natural in a chat, but then Claude decides what counts as a yes, and an email can try to talk it into one.
- **Tools that write at once, with an undo.** Fewer clicks, but the user only finds a wrong change if they look for it.

## Consequences

- A typed "yes" doesn't approve a proposal. Sherlock points to the button.
- A new tool for Claude must not write to the database. The tests of the tools check this.
