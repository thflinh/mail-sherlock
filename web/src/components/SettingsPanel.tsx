import { useState } from "react";
import { setCases } from "../api/cases";
import { setGoogleCalendar, type GoogleState } from "../api/google";
import { setDailyMessage, setTaskFinding, type DailySetting } from "../api/tasks";
import { GoogleLost } from "./SameTime";
import StyleNote from "./StyleNote";

export type Settings = { tasksOn: boolean; daily: DailySetting; styleNote: string; casesOn: boolean; google: GoogleState };

const DAYS = [["all", "Every day"], ["weekdays", "Monday to Friday"]] as const;

/** The settings, a view next to the chat and the Today view. What it shows is always what the server has saved. */
export default function SettingsPanel({ settings, reload, showStyle, onOpenToday, onOpenCases, onCasesOn, onClearChat, onDeleteMyData }: {
  settings: Settings | null; // null until the first answer from the server
  reload: () => Promise<unknown>;
  showStyle: boolean; // opens at the writing style
  onOpenToday: () => void;
  onOpenCases: () => void;
  onCasesOn: () => void; // the mail can be read now
  onClearChat: () => void;
  onDeleteMyData: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState("");

  async function save(change: () => Promise<unknown>, then?: () => void) {
    if (saving) return;
    setSaving(true);
    const saved = await change().then(() => true, () => false);
    await reload();
    setProblem(saved ? "" : "Couldn't save that. Please try again.");
    setSaving(false);
    if (saved) then?.();
  }

  if (!settings) return <div className="db-today"><div className="db-today-empty">Loading…</div></div>;
  const { tasksOn, daily, styleNote, casesOn, google } = settings;
  const todayView = <button type="button" className="link" onClick={onOpenToday}>Today view</button>;

  return (
    <div className="db-today db-settings" aria-busy={saving}>
      <h2>Settings</h2>
      {problem && <div className="db-event-error" role="alert">{problem}</div>}

      <section>
        <div className="db-settings-head">
          <h3 id="daily-message">Daily message</h3>
          {tasksOn && (
            <input type="checkbox" role="switch" aria-labelledby="daily-message" checked={daily.on}
              onChange={() => save(() => setDailyMessage({ ...daily, on: !daily.on }))} />
          )}
        </div>
        <p>The first time you open the chat on a new day, Sherlock tells you what is due today, what is overdue, and what is due in the next 3 days.</p>
        {tasksOn ? (
          <fieldset disabled={!daily.on} aria-label="Days of the daily message">
            {DAYS.map(([days, label]) => (
              <label key={days}>
                <input type="radio" name="days" checked={daily.days === days} onChange={() => save(() => setDailyMessage({ ...daily, days }))} />
                {label}
              </label>
            ))}
          </fieldset>
        ) : <p>This needs task finding, which is off. You can turn it on in the {todayView}.</p>}
      </section>

      <section>
        <h3>Task finding</h3>
        {tasksOn ? (
          <>
            <p>
              Sherlock finds the tasks and appointments in your email and lists them in the Today view. For this, the text of new emails is sent to
              Anthropic's Claude. If you turn it off, what was already found stays, and you get no daily message.
            </p>
            <button type="button" onClick={() => save(() => setTaskFinding(false))}>Turn off task finding</button>
          </>
        ) : <p>It's off. You can turn it on in the {todayView}, which also says what is sent to Claude for it.</p>}
      </section>

      <section>
        <div className="db-settings-head">
          <h3 id="cases">Cases</h3>
          <input type="checkbox" role="switch" aria-labelledby="cases" checked={casesOn}
            onChange={() => save(() => setCases(!casesOn), casesOn ? undefined : onCasesOn)} />
        </div>
        <p>
          Sherlock follows your job applications over many emails, from the first confirmation to the final answer. Each one is listed with its stage and
          its history in the {casesOn ? <button type="button" className="link" onClick={onOpenCases}>Cases view</button> : "Cases view"}.
        </p>
        <p>
          For this, the text of your emails from the last 7 days, and of new ones as they arrive, is sent to Anthropic's Claude, with earlier emails from
          the same conversations. Promotions and social mail are not. A case keeps the company, the role, the dates, the senders' addresses, and one short
          sentence about each event, but never the text of an email. It is deleted 90 days after its last news or its last date. If you turn cases off,
          the saved ones stay until then. <a href="#/privacy" target="_blank" rel="noreferrer">Privacy policy</a>
        </p>
      </section>

      <section>
        <div className="db-settings-head">
          <h3 id="google-calendar">Google Calendar</h3>
          <input type="checkbox" role="switch" aria-labelledby="google-calendar" checked={google === "on"}
            onChange={() => save(() => setGoogleCalendar(google !== "on"))} />
        </div>
        {google === "lost" && <p role="status"><GoogleLost /></p>}
        <p>
          “Add to calendar” then also adds the event to your main Google calendar, and Sherlock tells you if something else is there at the time of an
          appointment. If you move or delete such an event in Sherlock, the one in Google follows.
        </p>
        <p>
          The first time, Google asks if Mail Sherlock may see, create, change, and delete events in your calendars. It has no smaller permission for this.
          Sherlock looks only at the hour of an appointment, saves nothing of what is there, and only changes events that it added. Nothing of your Google
          Calendar goes to Claude. If you turn it off, the events stay in Google. <a href="#/privacy" target="_blank" rel="noreferrer">Privacy policy</a>
        </p>
        {google === "lost" && <button type="button" onClick={() => save(() => setGoogleCalendar(false))}>Turn off Google Calendar</button>}
      </section>

      <StyleNote saved={styleNote} reload={reload} scrollHere={showStyle} />

      <section>
        <h3>Your data</h3>
        <p>Clearing the chat deletes all its messages, on all your devices. Your emails, tasks, and cases stay.</p>
        <button type="button" onClick={onClearChat}>Clear chat</button>
        <p>Disconnecting ends Sherlock's access to your Gmail and deletes everything we store about you. Your emails in Gmail stay as they are.</p>
        <button type="button" className="danger" onClick={onDeleteMyData}>Disconnect and delete my data</button>
      </section>
    </div>
  );
}
