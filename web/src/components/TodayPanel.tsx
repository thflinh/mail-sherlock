import { useEffect, useState, type CSSProperties } from "react";
import { createEvent, moveEvent, type CalendarEvent } from "../api/events";
import type { GoogleState } from "../api/google";
import { getTasks, keepTaskOpen, moveTaskBack, setTaskFinding, setTaskStatus, type DoneTask, type Task, type TaskEmail, type TaskStatus } from "../api/tasks";
import { addressOf, findEvent, googleLink, outdatedEvent, type Dated } from "../calendar";
import { formatDay, nameOfDay, toLocalDateStr } from "../dates";
import Postmark from "./Postmark";
import SameTime, { GoogleLost } from "./SameTime";
import SwipeRow, { RowButtons } from "./SwipeRow";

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

/** Which days the group covers: "until 1 Jan". */
function stampOf(group: string): string[] {
  if (group === WAITING) return ["sent", "3+", "days"];
  if (group === "No date") return ["any", "?", "day"];
  const day = group === "Overdue" || group === "Today" ? new Date() : inAWeek();
  const weekday = day.toLocaleDateString("en-US", { weekday: "short" });
  const top = { Overdue: "before", Today: weekday, "Next 7 days": "until", Later: "after" }[group]!;
  return [top, String(day.getDate()), day.toLocaleDateString("en-US", { month: "short" })];
}

function whenOf({ kind, due, time, days }: Task): string {
  if (kind === "waiting") return `${days} days`;
  return due ? formatDay(due, time) : "";
}

/** As the calendar would have it. */
function asEvent({ what, due, time, email_id }: Task): Dated {
  return { title: what.trim(), date: due ?? "", time, email_id };
}

/** By day and time. In the list of people who owe an answer, the longest wait comes first. */
function orderOf({ kind, due, time, days }: Task): string {
  return kind === "waiting" ? String(1000 - days!) : `${due ?? "9"} ${time ?? "99"}`;
}

/** `added` is its event in the calendar, and `old` the one that still has the date from before. */
function CalendarButtons({ task, added, old, google, onSaved }: { task: Task; added?: CalendarEvent; old?: CalendarEvent; google: GoogleState; onSaved: () => Promise<void> }) {
  const [state, setState] = useState<"" | "saving" | "failed">("");

  async function save() {
    setState("saving");
    try {
      if (old) await moveEvent(old.id, task.due!, task.time);
      else await createEvent({ title: task.what, date: task.due!, time: task.time ?? undefined, source_email_id: task.email_id, task_id: task.id });
      await onSaved();
      setState("");
    } catch {
      setState("failed");
    }
  }

  const [mark, label] = added ? ["✓ ", added.google_id ? "In both calendars" : "In your calendar"]
    : state === "failed" ? ["", "Couldn't save. Try again"] : old ? ["", "Update the event"] : ["+ ", "Add to calendar"];
  return (
    <>
      <button type="button" className={added ? "added" : state} disabled={!!added || state === "saving"} onClick={save} aria-label={`${label}: ${task.what}`}>
        {mark}{label}
      </button>
      {!added?.google_id && (added || google !== "on") && (
        <a href={googleLink({ ...task, title: task.what, date: task.due! })} target="_blank" rel="noopener noreferrer" aria-label={`Google Calendar: ${task.what}`}>Google Calendar ↗</a>
      )}
    </>
  );
}

const AppointmentIcon = () => (
  <svg viewBox="0 0 14 14" fill="none" role="img" aria-label="Appointment">
    <rect x="1.7" y="2.6" width="10.6" height="9.7" rx="2" stroke="currentColor" strokeWidth="1.3" />
    <path d="M1.7 5.2h10.6M4.6 1.5v2.2M9.4 1.5v2.2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
  </svg>
);

function OpenEmail({ email, onOpenEmail }: { email: TaskEmail; onOpenEmail: (id: string) => void }) {
  return email.stored ? <button type="button" className="more" onClick={() => onOpenEmail(email.id)}>Open the email</button> : null;
}

/** By its address, because a fake email can carry any name. */
const writerOf = ({ sender }: TaskEmail) => (sender === "you" ? "an email you wrote" : `an email from ${addressOf(sender)}`);

/** An email of someone else says that it's over. Anyone can send one, so its address is there, and only a click closes the task. */
function Question({ task: { kind, question }, onYes, onNo, onOpenEmail }: { task: Task; onYes: () => void; onNo: () => void; onOpenEmail: (id: string) => void }) {
  if (!question) return null;
  return (
    <div className="db-today-more">
      <span>
        <div className="db-today-ask" role="group" aria-label="Question">
          <p><strong>{kind === "appointment" ? "Is this canceled?" : "Is this done?"}</strong> {addressOf(question.email.sender)} wrote:</p>
          <q>{question.quote}</q>
          <div className="db-slip-buttons">
            <button type="button" className="main" onClick={onYes}>Yes</button>
            <button type="button" onClick={onNo}>No</button>
            {question.email.stored && <button type="button" onClick={() => onOpenEmail(question.email.id)}>Open the email</button>}
          </div>
        </div>
      </span>
    </div>
  );
}

/** All emails of a task, and the undo for a date that Sherlock changed. A task with one email and its first date has nothing to unfold. */
function TaskDetails({ task: { emails, moved }, onMoveBack, onOpenEmail }: { task: Task; onMoveBack: () => void; onOpenEmail: (id: string) => void }) {
  if (emails.length < 2 && !moved) return null;
  return (
    <div className="db-today-more">
      <span>
        <details className="db-today-details">
          <summary>{[moved && "New date", emails.length > 1 && `${emails.length} emails`].filter(Boolean).join(" · ")}</summary>
          {moved && (
            <p>
              Moved from {formatDay(moved.due, moved.time)} because of {writerOf(moved.email)} {!emails.some((e) => e.id === moved.email.id) && <OpenEmail email={moved.email} onOpenEmail={onOpenEmail} />}
              <button type="button" className="more" onClick={onMoveBack}>Undo</button>
            </p>
          )}
          {emails.length > 1 && (
            <ul>
              {emails.map((e) => (
                <li key={e.id}>
                  {e.stored ? <button type="button" className="more" onClick={() => onOpenEmail(e.id)}>{e.subject || "(no subject)"}</button> : e.subject || "(no subject)"}
                  <small>{addressOf(e.sender)}</small>
                </li>
              ))}
            </ul>
          )}
        </details>
      </span>
    </div>
  );
}

function ClosedTask({ task, onChange, onOpenEmail }: { task: DoneTask; onChange: (status: TaskStatus) => void; onOpenEmail: (id: string) => void }) {
  const { kind, what, due, time, at, email } = task;
  const day = nameOfDay(toLocalDateStr(new Date(at)));
  const isOver = kind === "appointment" && !!due && due < toLocalDateStr(new Date()); // open again, it would be in no list
  const actions = { name: what, isDone: true, onDone: () => onChange("open"), onDelete: () => onChange("removed") };
  return (
    <SwipeRow actions={isOver ? null : actions}>
      <div className="db-today-item done">
        <div className="db-today-title">
          <strong>{what}</strong>
          {!isOver && <RowButtons {...actions} />}
          {due && <span className="db-today-when">{formatDay(due, time)}</span>}
        </div>
        <p>
          {email ? <>{day}: closed by Sherlock because of {writerOf(email)} <OpenEmail email={email} onOpenEmail={onOpenEmail} /></> : `${day}: completed by you`}
        </p>
      </div>
    </SwipeRow>
  );
}

/** Emails and what Claude found in them are shown as React text, never HTML: anyone can send an email. */
export default function TodayPanel({ syncing, lastSyncedAt, events, google, onEventSaved, onTurnOn, onOpenEmail, onOpenCase }: {
  syncing: boolean;
  lastSyncedAt: number | undefined;
  events: CalendarEvent[];
  google: GoogleState;
  onEventSaved: () => Promise<void>;
  onTurnOn: () => void;
  onOpenEmail: (id: string) => void;
  onOpenCase: (id: string) => void;
}) {
  const [on, setOn] = useState<boolean | null>(null); // null until the first answer from the server
  const [unchecked, setUnchecked] = useState(0);
  const [rows, setRows] = useState<Row[]>([]);
  const [done, setDone] = useState<DoneTask[]>([]);
  const [problem, setProblem] = useState("");

  async function load() {
    try {
      const list = await getTasks();
      setOn(list.on);
      setUnchecked(list.unchecked);
      setDone(list.done);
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

  async function turnOn() {
    try {
      await setTaskFinding(true);
      setOn(true);
      setProblem("");
      onTurnOn();
    } catch {
      setProblem("Couldn't save that. Please try again.");
    }
  }

  async function change(id: string, status: TaskStatus) {
    const before = rows.find((r) => r.id === id)?.status;
    const show = (s: TaskStatus) => setRows((all) => all.map((r) => (r.id === id ? { ...r, status: s } : r)));
    show(status);
    try {
      await setTaskStatus(id, status);
    } catch {
      if (before) show(before);
      setProblem("Couldn't save that. Please try again.");
      return;
    }
    await load();
  }

  async function moveBack(id: string) {
    try {
      await moveTaskBack(id);
    } catch {
      setProblem("Couldn't undo that. Please try again.");
      return;
    }
    await load();
  }

  async function keepOpen({ id, question }: Task) {
    try {
      await keepTaskOpen(id, question!.email.id);
    } catch {
      setProblem("Couldn't save that. Please try again.");
      return;
    }
    await load();
  }

  const visible = rows
    .filter((r) => r.kind !== "appointment" || groupOf(r) !== "Overdue") // an appointment is over, not overdue
    .sort((a, b) => orderOf(a).localeCompare(orderOf(b)));

  const dated = visible.map(asEvent);

  return (
    <div className="db-today">
      {problem && <div className="db-event-error" role="alert">{problem}</div>}
      {on === null && !problem && <div className="db-today-empty">Loading…</div>}

      {on === false && (
        <div className="db-today-offer">
          <div className="db-today-head">
            <strong>Find what I have to do</strong>
            <Postmark lines={stampOf("Today")} />
          </div>
          <p>Sherlock can list the tasks and appointments in your email, with the day and the reason, and who owes you a reply.</p>
          <p>
            For this, the text of your emails from the last 3 days, and of new ones as they arrive, is sent to
            Anthropic's Claude, with earlier emails from the same conversations. Promotions and social mail are not.
            You can turn it off in the settings at any time.{" "}
            <a href="#/privacy" target="_blank" rel="noreferrer">Privacy policy</a>
          </p>
          <button type="button" className="db-event-submit" onClick={turnOn}>Turn on</button>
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
      {on && google === "lost" && <div className="db-today-note" role="status"><span><GoogleLost /></span></div>}
      {on && unchecked === 0 && visible.length === 0 && !problem && <div className="db-today-empty"><Postmark lines={stampOf("Today")} />Nothing to do</div>}

      {visible.length > 0 && <p className="db-swipe-hint">Swipe right when it's completed, or left to delete it.</p>}
      {GROUPS.map((group) => {
        const inGroup = visible.filter((r) => groupOf(r) === group);
        return inGroup.length > 0 && (
          <section key={group} aria-label={group} className={group === "Overdue" ? "overdue" : group === WAITING ? "waiting" : ""}>
            <div className="db-today-head">
              <Postmark lines={stampOf(group)} />
              <h2>{group}</h2>
              <span className="db-waves" />
            </div>
            {inGroup.map((r) => {
              const isOpen = r.status === "open";
              const dates = dated[visible.indexOf(r)];
              const event = AHEAD.includes(group) ? findEvent(dates, dated, events) : undefined;
              const actions = { name: r.what, isDone: false, onDone: () => change(r.id, "done"), onDelete: () => change(r.id, "removed") };
              return (
                <SwipeRow key={r.id} actions={isOpen ? actions : null}>
                  <div className={`db-today-item${isOpen ? "" : " closed"}`} style={{ "--i": Math.min(visible.indexOf(r), 12) } as CSSProperties}>
                    <div className="db-today-title">
                      <button type="button" className="db-today-main" onClick={() => onOpenEmail(r.email_id)} title="Open the email"><strong>{r.what}</strong></button>
                      {isOpen ? <RowButtons {...actions} /> : <button type="button" className="db-today-undo" onClick={() => change(r.id, "open")}>Undo</button>}
                      {(whenOf(r) || r.kind === "appointment") && <span className="db-today-when">{r.kind === "appointment" && <AppointmentIcon />}{whenOf(r)}</span>}
                    </div>
                    <div className="db-today-more">
                      <span>
                        {r.why && <span>{r.why}</span>}
                        <q>{r.quote}</q>
                        <small>{r.to ? `To ${r.to.join(", ")}` : addressOf(r.sender)}</small>
                      </span>
                    </div>
                    <Question task={r} onYes={() => change(r.id, "done")} onNo={() => keepOpen(r)} onOpenEmail={onOpenEmail} />
                    <TaskDetails task={r} onMoveBack={() => moveBack(r.id)} onOpenEmail={onOpenEmail} />
                    {isOpen && r.kind === "appointment" && AHEAD.includes(group) && (
                      <div className="db-today-more"><span><SameTime item={dates} copy={event?.google_id} google={google} /></span></div>
                    )}
                    {(AHEAD.includes(group) || r.case) && (
                      <div className="db-today-more">
                        <span className="db-today-calendar">
                          {AHEAD.includes(group) && (
                            <CalendarButtons
                              task={r}
                              added={event}
                              old={event ? undefined : outdatedEvent(dates, r.emails.map((e) => e.id), dated, events)}
                              google={google}
                              onSaved={onEventSaved}
                            />
                          )}
                          {r.case && <button type="button" className="case" onClick={() => onOpenCase(r.case!.id)} title="Open the case">Case: {r.case.company}</button>}
                        </span>
                      </div>
                    )}
                  </div>
                </SwipeRow>
              );
            })}
          </section>
        );
      })}

      {done.length > 0 && (
        <details className="db-case-closed">
          <summary>Closed ({done.length})</summary>
          <section aria-label="Closed">
            {done.map((t) => <ClosedTask key={t.id} task={t} onChange={(status) => change(t.id, status)} onOpenEmail={onOpenEmail} />)}
          </section>
        </details>
      )}
    </div>
  );
}
