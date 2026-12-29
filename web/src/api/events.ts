import { apiFetch } from "./http";

export interface CalendarEvent {
  id: string;
  title: string;
  date: string;
  time?: string;
  description?: string;
  source: "manual" | "from_email";
  source_email_id?: string;
  proposal_id?: string | null; // the proposal in the chat that it comes from
  done?: boolean; // ticked by the user
}

/** What the server needs for a new event. */
export interface NewEvent {
  title: string;
  date: string;
  time?: string;
  description?: string;
  source_email_id?: string;
  proposal_id?: string;
}

export async function getEvents(): Promise<CalendarEvent[]> {
  const res = await apiFetch("/events");
  if (!res.ok) throw new Error(`Failed to load events (${res.status})`);
  const data = (await res.json()) as { events?: CalendarEvent[] };
  return Array.isArray(data.events) ? data.events : [];
}

export async function createEvent(input: NewEvent): Promise<CalendarEvent> {
  const res = await apiFetch("/events", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) throw new Error(`Failed to create event (${res.status})`);
  const data = (await res.json()) as { event: CalendarEvent };
  return data.event;
}

/** Give it another day and time. */
export async function moveEvent(id: string, date: string, time: string | null): Promise<void> {
  const res = await apiFetch(`/events/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ date, time }) });
  if (!res.ok) throw new Error(`Failed to change event (${res.status})`);
}

export async function setEventDone(id: string, done: boolean): Promise<void> {
  const res = await apiFetch(`/events/${id}/done`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ done }) });
  if (!res.ok) throw new Error(`Failed to change event (${res.status})`);
}

export async function deleteEvent(id: string): Promise<void> {
  const res = await apiFetch(`/events/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`Failed to delete event (${res.status})`);
}
