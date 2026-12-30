import type { CalendarEvent, NewEvent } from "./api/events";
import type { GoogleState } from "./api/google";
import type { TaskStatus } from "./api/tasks";
import type { Watch } from "./api/watches";
import { findEvent, type Dated } from "./calendar";
import { toLocalDateStr } from "./dates";

// What Sherlock prepared under a reply, as the server sent it. A saved message never changes, so nothing in it says what
// became of a proposal. The page works that out from the user's calendar, tasks, and watches, on every device and after every reload.
// Only a draft that the user saved in Gmail gets a mark, because the page can't look that up.

/** A reply that the user can save as a draft in Gmail, or copy. Sherlock never sends it. */
export interface DraftItem {
  kind: "draft";
  id: string;
  email_id: string; // the email it answers
  to: string; // a name and an address, from the app and not from Claude
  subject: string;
  text: string;
  emails: { id: string; from: string | null }[]; // what it is based on. No `from`: the user wrote it
  account: string; // the user's Gmail address that has the conversation
  thread_id: string;
  in_gmail?: boolean; // the user saved it there
}

export interface EventProposal extends Dated {
  kind: "event";
  id: string;
  notes: string | null;
  sender: string | null; // of the email it comes from
  stored: boolean; // the app still had this email, so it can be opened
}

export interface DoneProposal {
  kind: "done";
  id: string;
  task_id: string;
  what: string;
  waiting: boolean; // for an answer from someone, not something the user had to do
  due: string | null; // YYYY-MM-DD
  time: string | null; // HH:MM
  email_id: string;
  stored: boolean;
}

/** An email the user expects: a proposal to watch for it, or a watch that is already running, with the button to stop it. */
export type WatchItem =
  | { kind: "watch"; id: string; what: string; every: boolean; since: string }
  | { kind: "stop"; id: string; what: string; every: boolean; watch_id: string };

/** What a message about a watch says. over: its 30 days have passed. */
export interface WatchMessage {
  id: string; // of the watch
  what: string;
  fit: "clear" | "maybe" | "other" | "over";
}

/** What a message about a job application is about. */
export interface CaseMessage {
  id: string; // of the case
  company: string;
}

export type ProposalItem = EventProposal | DoneProposal;
export type Prepared = DraftItem | ProposalItem | WatchItem;

/** approved: it is in the calendar, or done. over: it can't be approved anymore. */
export type PreparedState = "waiting" | "approved" | "over";

/** What the user has saved, and how the chat changes it. Null until it is loaded. */
export interface Saved {
  events: CalendarEvent[] | null;
  tasks: Record<string, TaskStatus> | null;
  watches: Watch[] | null;
  google: GoogleState; // the user's Google Calendar
  reload: () => Promise<unknown>;
  openForm: (proposal: NewEvent) => void;
  inGmail: string[]; // the drafts that were saved there since the page loaded
  addInGmail: (id: string) => void;
  openStyle: (() => void) | null; // to the style note in the settings. Null if there is one
}

/** The event in the calendar for this proposal. `all` is everything under the same reply. */
export function eventOf(item: EventProposal, all: Prepared[], saved: Saved): CalendarEvent | undefined {
  return findEvent(item, all.filter((p) => p.kind === "event"), saved.events ?? []);
}

/** The user's watch for this. A proposal has none until the user starts it. */
export function watchOf(item: WatchItem | WatchMessage, saved: Saved): Watch | undefined {
  if ("since" in item) return saved.watches?.find((w) => w.proposal_id === item.id);
  const id = "watch_id" in item ? item.watch_id : item.id;
  return saved.watches?.find((w) => w.id === id);
}

/** Null if the page doesn't know it yet. */
export function stateOf(item: ProposalItem, all: Prepared[], saved: Saved): PreparedState | null {
  if (item.kind === "event") {
    if (!saved.events) return null;
    return eventOf(item, all, saved) ? "approved" : item.date < toLocalDateStr(new Date()) ? "over" : "waiting";
  }
  if (!saved.tasks) return null;
  const status = saved.tasks[item.task_id];
  return status === "open" ? "waiting" : status === "done" ? "approved" : "over";
}

/** For Claude, which doesn't see the page. The user can have changed an event before adding it. */
export function asSeen(item: Prepared, all: Prepared[], saved: Saved) {
  if (item.kind === "draft") return item;
  if (item.kind === "watch" || item.kind === "stop") {
    const running = watchOf(item, saved)?.status === "running";
    return { ...item, state: item.kind === "stop" ? (running ? "waiting" : "over") : running ? "approved" : watchOf(item, saved) ? "over" : "waiting" };
  }
  const state = stateOf(item, all, saved) ?? "waiting";
  const event = item.kind === "event" ? eventOf(item, all, saved) : undefined;
  return { ...item, ...(event && { title: event.title, date: event.date, time: event.time }), state };
}
