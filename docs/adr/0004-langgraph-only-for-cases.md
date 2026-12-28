# LangGraph only for cases

For each new email, cases go through fixed steps: recognize it, find the case, decide, check, then save or ask the user. When Sherlock asks, the step pauses until the user's click, which can be days later. LangGraph runs these steps and remembers the pause.

The app could do this without LangGraph, as it does for tasks and watches. One reason to use it here is to learn it on a real feature. This is also the only part of the app that stops in the middle and goes on later.

## Considered options

- **No LangGraph, and save the open question in MongoDB.** It needs no new packages, and the app already does something similar for proposals.
- **LangGraph for the chat, tasks, and watches too.** Everything would work in the same way, but what works and is tested would be rewritten without a gain for the user.
- **One paused workflow per case that waits for weeks.** Then the state of a case would be hidden inside LangGraph. Instead, the case is saved in MongoDB, and each email starts a new, short run.

## Consequences

- A paused step saves only IDs and short facts, never the text of an email, because it can outlive the email.
- The ready-made way to save a pause in MongoDB is used. It brings many packages, and updates two that the app already uses.
- Don't move other parts of the app to LangGraph only to be consistent.
