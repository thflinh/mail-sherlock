import { useEffect, useState } from "react";
import { getSameTime, type GoogleEvent, type GoogleProblem, type GoogleState } from "../api/google";
import type { Dated } from "../calendar";
import { formatDay, toLocalDateStr } from "../dates";

export const GoogleLost = () => <>Sherlock can't open your Google Calendar anymore. <a href="/auth/login?calendar=1">Connect it again</a></>;

/** What the user's Google Calendar has at the time of an appointment. `copy` is the ID of its own copy there. Anyone can invite the
    user to an event, so its name is React text, never HTML. */
export default function SameTime({ item: { title, date, time }, copy, google }: { item: Pick<Dated, "title" | "date" | "time">; copy?: string; google: GoogleState }) {
  const [events, setEvents] = useState<GoogleEvent[]>([]);
  const [problem, setProblem] = useState<GoogleProblem | null>(null);
  const isAsked = google === "on" && !!time && date >= toLocalDateStr(new Date());
  const start = new Date(`${date}T${time}`);

  useEffect(() => {
    setEvents([]);
    setProblem(null);
    if (!isAsked) return;
    let isOld = false;
    getSameTime(start).catch(() => ({ events: [], googleProblem: "google" as const })).then((found) => {
      if (isOld) return;
      setEvents(found.events);
      setProblem(found.googleProblem ?? null);
    });
    return () => { isOld = true; };
  }, [isAsked, date, time]);

  if (problem) return problem === "off" ? null : <p className="db-same-time">{problem === "lost" ? <GoogleLost /> : "Couldn't check your Google Calendar."}</p>;
  // One with the same name and start is this one, saved there through the link.
  const others = events.filter((e) => e.id !== copy && !(e.title === title && new Date(e.start).getTime() === start.getTime()));
  if (others.length === 0) return null;
  const at = (moment: string) => {
    const when = new Date(moment);
    const [day, clock] = [toLocalDateStr(when), when.toTimeString().slice(0, 5)];
    return day === date ? clock : formatDay(day, clock);
  };
  return (
    <p className="db-same-time busy">
      At the same time in Google Calendar:{" "}
      {others.map((e, i) => <span key={e.id}>{i > 0 && ", "}<strong>{e.title}</strong> ({at(e.start)} to {at(e.end)})</span>)}
    </p>
  );
}
