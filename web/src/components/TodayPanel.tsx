import { useEffect, useState, type CSSProperties } from "react";
import { createEvent, type CalendarEvent } from "../api/events";
import { getTasks, setTaskFinding, setTaskStatus, type Task, type TaskStatus } from "../api/tasks";
import { parseLocalDate, toLocalDateStr } from "../dates";

type Row = Task & { status: TaskStatus };

const WAITING = "Waiting for a reply";
const GROUPS = ["Overdue", "Today", "Next 7 days", "Later", "No date", WAITING];
const AHEAD = ["Today", "Next 7 days", "Later"]; // the groups that can go in a calendar

function inAWeek(): Date {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() + 7);
}

function groupOf({ kind, due }: Task): string {
  if (kind === "waiting") return WAITING;
  if (!due) return "No date";
  const today = toLocalDateStr(new Date());
  if (due <= today) return due < today ? "Overdue" : "Today";
  return due <= toLocalDateStr(inAWeek()) ? "Next 7 days" : "Later";
}

function stampOf(group: string): string[] {
  if (group === WAITING) return ["sent", "3+", "days"];
  if (group === "No date") return ["any", "?", "day"];
  const day = group === "Overdue" || group === "Today" ? new Date() : inAWeek();
  const weekday = day.toLocaleDateString("en-US", { weekday: "short" });
  const top = { Overdue: "before", Today: weekday, "Next 7 days": "until", Later: "after" }[group]!;
  return [top, String(day.getDate()), day.toLocaleDateString("en-US", { month: "short" })];
}

/** A post office stamp that says which days the group covers: "until 1 Jan". */
function Postmark({ group }: { group: string }) {
  const [top, middle, bottom] = stampOf(group);
  return (
    <svg className="db-postmark" viewBox="0 0 84 84" aria-hidden="true">
      {/* Uneven rings, like ink on paper. */}
      <filter id="db-ink"><feTurbulence baseFrequency="0.09" numOctaves="2" /><feDisplacementMap in="SourceGraphic" scale="2.2" /></filter>
      <g filter="url(#db-ink)">
        <circle cx="42" cy="42" r="39" strokeWidth="2.5" />
        <circle cx="42" cy="42" r="34.5" strokeWidth="1" />
      </g>
      <text x="42" y="25">{top}</text>
      <text x="42" y="53" className="big">{middle}</text>
      <text x="42" y="66">{bottom}</text>
    </svg>
  );
}

function whenOf({ kind, due, time, days }: Task): string {
  if (kind === "waiting") return `${days} days`;
  if (!due) return "";
  const day = parseLocalDate(due).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  return time ? `${day} · ${time}` : day;
}

/** By day and time. In the list of people who owe an answer, the longest wait comes first. */
function orderOf({ kind, due, time, days }: Task): string {
  return kind === "waiting" ? String(1000 - days!) : `${due ?? "9"} ${time ?? "99"}`;
}

/** The address, because a fake email can carry any name. */
function addressOf(sender: string): string {
  return /<([^<>]+)>\s*$/.exec(sender)?.[1] ?? sender;
}

/** Opens Google Calendar with the event filled in. The user saves it there, so this app needs no access. */
function googleLink({ what, due, time, sender }: Task): string {
  const start = parseLocalDate(due!);
  const end = parseLocalDate(due!);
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
    text: what,
    dates: `${stamp(start)}/${stamp(end)}`,
    details: `From an email by ${addressOf(sender).replace(/[<>]/g, "")}`, // Google shows HTML here
  })}`;
}

function CalendarButtons({ task, added, onAdded }: { task: Task; added: boolean; onAdded: () => Promise<void> }) {
  const [state, setState] = useState<"" | "saving" | "failed">("");

  async function add() {
    setState("saving");
    try {
      await createEvent({ title: task.what, date: task.due!, time: task.time ?? undefined, source_email_id: task.email_id });
      await onAdded();
      setState("");
    } catch {
      setState("failed");
    }
  }

  const [mark, label] = added ? ["✓ ", "In your calendar"] : state === "failed" ? ["", "Couldn't save. Try again"] : ["+ ", "Add to calendar"];
  return (
    <span className="db-today-calendar">
      <button type="button" className={added ? "added" : state} disabled={added || state === "saving"} onClick={add} aria-label={`${label}: ${task.what}`}>
        {mark}{label}
      </button>
      <a href={googleLink(task)} target="_blank" rel="noopener noreferrer" aria-label={`Google Calendar: ${task.what}`}>Google Calendar ↗</a>
    </span>
  );
}

/** Emails and what Claude found in them are shown as React text, never HTML: anyone can send an email. */
export default function TodayPanel({ syncing, lastSyncedAt, events, onEventAdded, onTurnOn, onOpenEmail }: {
  syncing: boolean;
  lastSyncedAt: number | undefined;
  events: CalendarEvent[];
  onEventAdded: () => Promise<void>;
  onTurnOn: () => void;
  onOpenEmail: (id: string) => void;
}) {
  const [on, setOn] = useState<boolean | null>(null); // null until the first answer from the server
  const [unchecked, setUnchecked] = useState(0);
  const [rows, setRows] = useState<Row[]>([]);
  const [problem, setProblem] = useState("");

  async function load() {
    try {
      const list = await getTasks();
      setOn(list.on);
      setUnchecked(list.unchecked);
      setRows((old) => {
        // What was ticked or removed here stays until the tab is closed, so it can be undone.
        const closed = old.filter((r) => r.status !== "open");
        const open = list.tasks.filter((t) => !closed.some((r) => r.id === t.id));
        return [...closed, ...open.map((t) => ({ ...t, status: "open" as const }))];
      });
      setProblem("");
    } catch {
      setProblem("Couldn't load your tasks.");
    }
  }

  // Tasks are saved one conversation at a time, so the list grows until the sync is done.
  useEffect(() => {
    load();
    if (!syncing) return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [syncing, lastSyncedAt]);

  async function turn(value: boolean) {
    try {
      await setTaskFinding(value);
      setOn(value);
      setProblem("");
      if (value) onTurnOn();
    } catch {
      setProblem("Couldn't save that. Please try again.");
    }
  }

  async function change(row: Row, status: TaskStatus) {
    const show = (s: TaskStatus) => setRows((all) => all.map((r) => (r.id === row.id ? { ...r, status: s } : r)));
    show(status);
    try {
      await setTaskStatus(row.id, status);
      setProblem("");
    } catch {
      show(row.status);
      setProblem("Couldn't save that. Please try again.");
    }
  }

  const visible = rows
    .filter((r) => r.kind !== "appointment" || groupOf(r) !== "Overdue") // an appointment is over, not overdue
    .sort((a, b) => orderOf(a).localeCompare(orderOf(b)));

  return (
    <div className="db-today">
      {problem && <div className="db-event-error" role="alert">{problem}</div>}
      {on === null && !problem && <div className="db-today-empty">Loading…</div>}

      {on === false && (
        <div className="db-today-offer">
          <div className="db-today-head">
            <strong>Find what I have to do</strong>
            <Postmark group="Today" />
          </div>
          <p>Sherlock can list the tasks and appointments in your email, with the day and the reason, and who owes you a reply.</p>
          <p>
            For this, the text of your emails from the last 3 days, and of new ones as they arrive, is sent to
            Anthropic's Claude, with earlier emails from the same conversations. Promotions and social mail are not.
            You can turn it off at any time.{" "}
            <a href="#/privacy" target="_blank" rel="noreferrer">Privacy policy</a>
          </p>
          <button type="button" className="db-event-submit" onClick={() => turn(true)}>Turn on</button>
        </div>
      )}

      {on && unchecked > 0 && (
        <div className="db-today-note" role="status">
          {syncing
            ? `Checking your mail… ${unchecked} left`
            : `${unchecked} ${unchecked === 1 ? "email isn't" : "emails aren't"} checked yet. Sherlock checks up to 100 conversations a day, newest first.`}
          {syncing && <span className="db-waves moving" />}
        </div>
      )}
      {on && unchecked === 0 && visible.length === 0 && !problem && <div className="db-today-empty"><Postmark group="Today" />Nothing to do</div>}

      {GROUPS.map((group) => {
        const inGroup = visible.filter((r) => groupOf(r) === group);
        return inGroup.length > 0 && (
          <section key={group} aria-label={group} className={group === "Overdue" ? "overdue" : group === WAITING ? "waiting" : ""}>
            <div className="db-today-head">
              <Postmark group={group} />
              <h2>{group}</h2>
              <span className="db-waves" />
            </div>
            {inGroup.map((r) => (
              <div key={r.id} className={`db-today-item${r.status === "open" ? "" : " closed"}`}
                style={{ "--i": Math.min(visible.indexOf(r), 12) } as CSSProperties}>
                {r.kind !== "appointment" ? (
                  <input
                    type="checkbox"
                    checked={r.status === "done"}
                    disabled={r.status === "removed"}
                    onChange={() => change(r, r.status === "done" ? "open" : "done")}
                    aria-label={`${r.kind === "waiting" ? "Answered" : "Done"}: ${r.what}`}
                  />
                ) : (
                  <svg width="14" height="14" viewBox="0 0 14 14" fill="none" role="img" aria-label="Appointment">
                    <rect x="1.7" y="2.6" width="10.6" height="9.7" rx="2" stroke="currentColor" strokeWidth="1.3" />
                    <path d="M1.7 5.2h10.6M4.6 1.5v2.2M9.4 1.5v2.2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
                  </svg>
                )}
                <div className="db-today-body">
                  <button type="button" className="db-today-main" onClick={() => onOpenEmail(r.email_id)} title="Open the email">
                    <span className="db-today-title">
                      <span><strong>{r.what}</strong></span>
                      {whenOf(r) && <span className="db-today-when">{whenOf(r)}</span>}
                    </span>
                    <span className="db-today-more">
                      <span>
                        {r.why && <span>{r.why}</span>}
                        <q>{r.quote}</q>
                        <small>{r.to ? `To ${r.to.join(", ")}` : addressOf(r.sender)}</small>
                      </span>
                    </span>
                  </button>
                  {AHEAD.includes(group) && (
                    <div className="db-today-more">
                      <CalendarButtons
                        task={r}
                        added={events.some((e) => e.source_email_id === r.email_id && e.date === r.due && e.title === r.what.trim())}
                        onAdded={onEventAdded}
                      />
                    </div>
                  )}
                </div>
                {r.status === "open" ? (
                  <button type="button" className="db-today-remove" onClick={() => change(r, "removed")} aria-label={`Remove: ${r.what}`} title="Remove">×</button>
                ) : (
                  <button type="button" className="db-today-undo" onClick={() => change(r, "open")}>Undo</button>
                )}
              </div>
            ))}
          </section>
        );
      })}

      {on && <button type="button" className="db-today-off" onClick={() => turn(false)}>Turn off task finding</button>}
    </div>
  );
}
