import { useState } from "react";
import { createEvent, type NewEvent } from "../api/events";
import { setTaskStatus } from "../api/tasks";
import { googleLink } from "../calendar";
import { formatDay, toLocalDateStr } from "../dates";
import { eventOf, stateOf, type EventProposal, type Prepared, type ProposalItem, type Saved } from "../prepared";
import { Tick } from "./Reply";
import SameTime, { GoogleLost } from "./SameTime";

type Props = { item: ProposalItem; all: Prepared[]; saved: Saved; openEmailId: string | null; setOpenEmailId: (id: string | null) => void };

function asNewEvent({ id, title, date, time, notes, email_id }: EventProposal): NewEvent {
  return { title, date, time: time ?? undefined, description: notes ?? undefined, source_email_id: email_id ?? undefined, proposal_id: id };
}

/** A change that Sherlock prepared. Only the button here makes it. Its words can come from an email, so they are React text, never HTML. */
export default function Proposal({ item, all, saved, openEmailId, setOpenEmailId }: Props) {
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState("");
  const state = stateOf(item, all, saved);
  const isEvent = item.kind === "event";
  // The user can have changed the event before adding it, so the one in the calendar counts.
  const added = isEvent ? eventOf(item, all, saved) : undefined;
  const event = !isEvent ? null : added ? { ...added, time: added.time ?? null, notes: added.description, sender: item.sender } : item;
  const [title, day, time] = event ? [event.title, event.date, event.time] : item.kind === "done" ? [item.what, item.due, item.time] : [];

  async function change(save: () => Promise<unknown>) {
    setSaving(true);
    setProblem("");
    try {
      await save();
    } catch {
      setProblem("Couldn't save that. Please try again.");
    }
    await saved.reload(); // also after a problem: the task can be gone
    setSaving(false);
  }

  const approve = () => change(() => (isEvent ? createEvent(asNewEvent(item)) : setTaskStatus(item.task_id, "done")));

  return (
    <section className={`db-slip ${state ?? ""}`} aria-label={`Proposal: ${title}`}>
      <div className="db-slip-top">
        <strong>{title}</strong>
        {day && <span className="db-today-when">{formatDay(day, time)}</span>}
      </div>
      {event?.notes && <p className="notes">{event.notes}</p>}
      {!isEvent && item.waiting && <p>You were waiting for a reply</p>}
      {event && <SameTime item={event} copy={added?.google_id} google={saved.google} />}
      {state === "waiting" && isEvent && saved.google === "lost" && <p className="ask"><GoogleLost /></p>}
      <div className="db-slip-buttons">
        {state === "waiting" && <button type="button" className="main" disabled={saving} onClick={approve}>{saving ? "Saving" : isEvent ? "Add to calendar" : "Mark as done"}</button>}
        {state === "waiting" && isEvent && <button type="button" disabled={saving} onClick={() => saved.openForm(asNewEvent(item))}>Change</button>}
        {state === "approved" && <span className="state"><Tick />{!isEvent ? "Done" : added?.google_id ? "In both calendars" : "In your calendar"}</span>}
        {state === "approved" && !isEvent && <button type="button" disabled={saving} onClick={() => change(() => setTaskStatus(item.task_id, "open"))}>Undo</button>}
        {state === "over" && <span className="state">{isEvent ? "This day has passed" : "No longer open"}</span>}
        {event && state && event.date >= toLocalDateStr(new Date()) && !added?.google_id && (added || saved.google !== "on") && (
          <a href={googleLink(event)} target="_blank" rel="noopener noreferrer" aria-label={`Google Calendar: ${title}`}>Google Calendar ↗</a>
        )}
        {item.stored && item.email_id && (
          <button type="button" aria-pressed={openEmailId === item.email_id} onClick={() => setOpenEmailId(openEmailId === item.email_id ? null : item.email_id)}>Open the email</button>
        )}
      </div>
      {problem && <p className="problem" role="alert">{problem}</p>}
    </section>
  );
}
