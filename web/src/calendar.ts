import type { CalendarEvent } from "./api/events";
import { parseLocalDate, toLocalDateStr } from "./dates";

/** Something that can go in the calendar: a proposal in the chat, or a task in the Today view. */
export interface Dated {
  id?: string; // of a proposal
  title: string;
  date: string; // YYYY-MM-DD
  time: string | null; // HH:MM
  email_id: string | null;
}

/** The address, because a fake email can carry any name. */
export function addressOf(sender: string): string {
  return /<([^<>]+)>\s*$/.exec(sender)?.[1] ?? sender;
}

/** Same day and time, and from the same email. Without an email, the title has to be the same. */
function fits(e: CalendarEvent, d: Dated): boolean {
  if (e.date !== d.date || (e.time ?? "") !== (d.time ?? "")) return false;
  return e.source_email_id && d.email_id ? e.source_email_id === d.email_id : e.title === d.title;
}

/** The event in the user's calendar for this one, wherever it was added. `all` are the ones next to it: one email can have
    several things on the same day, and adding one of them doesn't add the others. */
export function findEvent(d: Dated, all: Dated[], events: CalendarEvent[]): CalendarEvent | undefined {
  const isFor = (e: CalendarEvent, x: Dated) => !!e.proposal_id && e.proposal_id === x.id;
  const isAnother = (e: CalendarEvent) => e.title !== d.title && all.some((x) => x !== d && (isFor(e, x) || (fits(e, x) && e.title === x.title)));
  return events.find((e) => isFor(e, d)) ?? events.find((e) => fits(e, d) && !isAnother(e));
}

/** The event of a task from before its date changed. `emails` are the ones of the task. An event of another task isn't it: one email
    can have two with the same name. */
export function outdatedEvent(d: Dated, emails: string[], all: Dated[], events: CalendarEvent[]): CalendarEvent | undefined {
  return events.find((e) => !e.done && e.title === d.title && emails.includes(e.source_email_id ?? "") && !all.some((x) => x.title === e.title && fits(e, x)));
}

/** Opens Google Calendar with the event filled in. The user saves it there, so this app needs no access. */
export function googleLink({ title, date, time, notes, sender }: { title: string; date: string; time: string | null; notes?: string | null; sender: string | null }): string {
  const start = parseLocalDate(date);
  const end = parseLocalDate(date);
  if (time) {
    const [hour, minute] = time.split(":").map(Number);
    start.setHours(hour, minute);
    end.setHours(hour + 1, minute);
  } else {
    end.setDate(end.getDate() + 1); // an all-day event ends on the next day
  }
  // No time zone in the link means the user's own.
  const stamp = (at: Date) => (toLocalDateStr(at) + (time ? `T${at.toTimeString().slice(0, 5)}00` : "")).replace(/[-:]/g, "");
  return `https://calendar.google.com/calendar/render?${new URLSearchParams({
    action: "TEMPLATE",
    text: title,
    dates: `${stamp(start)}/${stamp(end)}`,
    details: [notes, sender && `From an email by ${addressOf(sender)}`].filter(Boolean).join("\n").replace(/[<>]/g, ""), // Google shows HTML here
  })}`;
}
