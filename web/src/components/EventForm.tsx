import { useState, type FormEvent } from "react";
import { createEvent } from "../api/events";
import { parseLocalDate, toLocalDateStr } from "../dates";
import Postmark from "./Postmark";

/** The form for a new event in the calendar. Its postmark shows the chosen day. */
export default function EventForm({ day, onAdded, onClose }: { day: Date; onAdded: () => void; onClose: () => void }) {
  const [title, setTitle] = useState("");
  const [date, setDate] = useState(toLocalDateStr(day));
  const [time, setTime] = useState("");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState("");

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!title.trim()) return setProblem("Please give the event a name.");
    setSaving(true);
    setProblem("");
    try {
      await createEvent({ title: title.trim(), date, time: time || undefined, description: description.trim() || undefined });
      onAdded();
      onClose();
    } catch {
      setProblem("The event couldn't be saved. Please try again.");
      setSaving(false);
    }
  }

  const chosen = date ? parseLocalDate(date) : null;
  const part = (options: Intl.DateTimeFormatOptions) => chosen?.toLocaleDateString("en-US", options) ?? "";

  return (
    <div className="db-guide-overlay" onClick={onClose} onKeyDown={(e) => {
      if (e.key !== "Escape") return;
      e.stopPropagation(); // an open email behind it stays open
      onClose();
    }}>
      <form className="db-guide db-event" role="dialog" aria-modal="true" aria-labelledby="event-title" onClick={(e) => e.stopPropagation()} onSubmit={save}>
        <button type="button" className="db-guide-close" onClick={onClose} aria-label="Close">×</button>
        <div className="db-event-top">
          <Postmark key={date} lines={[part({ weekday: "short" }), chosen ? String(chosen.getDate()) : "?", part({ month: "short" })]} />
          <h2 id="event-title">New event</h2>
          <i className="db-waves" />
        </div>
        <div className="db-event-fields">
          <input className="name" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="What is it?" aria-label="Name of the event" required autoFocus />
          <label>Day<input type="date" value={date} onChange={(e) => setDate(e.target.value)} required /></label>
          <label>Time, if it has one<input type="time" value={time} onChange={(e) => setTime(e.target.value)} /></label>
          <label className="notes">Notes<textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="A place, a link, what to bring" /></label>
          {problem && <p className="db-event-error" role="alert">{problem}</p>}
          <div className="db-event-buttons">
            <button type="button" onClick={onClose}>Cancel</button>
            <button type="submit" disabled={saving}>{saving ? "Saving" : "Add to calendar"}</button>
          </div>
        </div>
      </form>
    </div>
  );
}
