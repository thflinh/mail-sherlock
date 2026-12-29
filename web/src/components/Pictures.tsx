// Pictures of the app for the landing page and the guide. They use the app's own styles and made-up mail.
import "../pages/Pictures.css";
import { useState, type ReactNode } from "react";
import { toLocalDateStr } from "../dates";
import { dayName, DEMO_MAIL } from "../demoMail";
import Postmark from "./Postmark";
import { Envelope, nameOf, Tick } from "./Reply";
import SwipeRow, { RowButtons } from "./SwipeRow";

function inDays(days: number): Date {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
}

/** The lines of a postmark for a day. */
export function stampFor(days: number, top?: string): string[] {
  const day = inDays(days);
  return [top ?? day.toLocaleDateString("en-US", { weekday: "short" }), String(day.getDate()), day.toLocaleDateString("en-US", { month: "short" })];
}

/** A row of the Today view that can be completed or deleted. */
function TaskRow({ what, when, why, quote, from }: { what: string; when: string; why?: string; quote: string; from: string }) {
  const [isOpen, setOpen] = useState(true);
  const close = () => setOpen(false);
  const actions = { name: what, isDone: false, onDone: close, onDelete: close };
  return (
    <SwipeRow actions={isOpen ? actions : null}>
      <div className={`db-today-item${isOpen ? "" : " closed"}`}>
        <div className="db-today-title">
          <div className="db-today-main"><strong>{what}</strong></div>
          {isOpen ? <RowButtons {...actions} /> : <button type="button" className="db-today-undo" onClick={() => setOpen(true)}>Undo</button>}
          <span className="db-today-when">{when}</span>
        </div>
        <div className="db-today-more"><span>{why && <span>{why}</span>}<q>{quote}</q><small>{from}</small></span></div>
      </div>
    </SwipeRow>
  );
}

export function TasksPicture({ rows = 3 }: { rows?: number }) {
  return (
    <div className="ls-rows">
      {[
        <TaskRow key="hike" what="Tell Theo if you're coming on the hike" when={dayName(2, "short")} quote={`I'm booking the shuttle on ${dayName(2)}, so tell me before then.`} from="theo@mail.example" />,
        <TaskRow key="lease" what="Send Maya the signed lease" when={dayName(3, "short")} why="Otherwise the apartment goes to someone else"
          quote={`Please sign it and send it back by ${dayName(3)}.`} from="maya@brightrentals.example" />,
        <TaskRow key="bill" what="Pay the electricity bill, $64.20" when={dayName(5, "short")} quote={`Please pay it by ${dayName(5)}.`} from="bills@riverside-electric.example" />,
      ].slice(0, rows)}
    </div>
  );
}

export function WaitingPicture() {
  return (
    <div className="ls-rows waiting">
      <TaskRow what="Refund date for the cancelled flight" when="9 days" quote="Could you tell me when the refund will arrive?" from="To service@kestrelair.example" />
      <TaskRow what="Nadia's new address" when="4 days" quote="Where should I send your book?" from="To nadia@mail.example" />
    </div>
  );
}

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];

export function CalendarPicture() {
  const [added, setAdded] = useState(false);
  const today = toLocalDateStr(new Date());
  const sunday = -new Date().getDay();
  return (
    <div className="ls-calendar">
      <div className="db-today-item">
        <div className="db-today-title">
          <div className="db-today-main"><strong>Dentist, Dr. Osei</strong></div>
          <span className="db-today-when">
            <svg viewBox="0 0 14 14" fill="none" aria-hidden="true">
              <rect x="1.7" y="2.6" width="10.6" height="9.7" rx="2" stroke="currentColor" strokeWidth="1.3" />
              <path d="M1.7 5.2h10.6M4.6 1.5v2.2M9.4 1.5v2.2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
            </svg>
            {dayName(6, "short")} · 10:30
          </span>
        </div>
        <div className="db-today-more">
          <span className="db-today-calendar">
            <button type="button" className={added ? "added" : ""} onClick={() => setAdded(!added)}>{added ? "✓ In your calendar" : "+ Add to calendar"}</button>
          </span>
        </div>
      </div>
      <div className="db-calendar-bubble">
        <div className="db-side-cal-grid">
          {WEEKDAYS.map((d) => <div key={d} className="db-side-cal-dow">{d}</div>)}
          {Array.from({ length: 14 }, (_, i) => {
            const day = inDays(sunday + i);
            return (
              <div key={i} className={`db-side-cal-day${toLocalDateStr(day) === today ? " today" : ""}`}>
                <span>{day.getDate()}</span>
                {added && sunday + i === 6 && <em />}
              </div>
            );
          })}
        </div>
        {added ? (
          <div className="db-side-event">
            <div className="db-side-event-open"><strong>Dentist, Dr. Osei</strong><small>{dayName(6, "short")} · 10:30 · from an email</small></div>
          </div>
        ) : <div className="db-side-empty">No events</div>}
      </div>
    </div>
  );
}

const READ_ALONG: Record<string, ReactNode> = {
  Summarize: "Maya sent the lease for 12 Elm Street and needs it back signed.",
  "What to do": "Sign the lease and send it back to Maya.",
  Dates: `The signed lease is due on ${dayName(3)}.`,
};

export function ReadingPicture() {
  const [asked, setAsked] = useState("What to do");
  const { subject, from, text } = DEMO_MAIL.lease;
  return (
    <div className="ls-reading">
      <div className="ls-mail">
        <span className="db-open"><Envelope /></span>
        <strong>{subject}</strong>
        <small>{nameOf(from)}</small>
        <p>{text}</p>
      </div>
      <div className="ls-reading-ask">
        <p>{READ_ALONG[asked]}</p>
        <div className="db-asks" role="group" aria-label="Ask about this email">
          {Object.keys(READ_ALONG).map((q) => <button key={q} type="button" aria-pressed={q === asked} onClick={() => setAsked(q)}>{q}</button>)}
        </div>
      </div>
    </div>
  );
}

export function SyncPicture() {
  return (
    <div className="ls-sync">
      <div><Postmark lines={[stampFor(0)[0], "10:20", "AM"]} /><strong>Synced</strong><i className="db-waves moving" /></div>
      <ul>
        <li><Tick />3 new emails are here</li>
        <li><Tick />2 emails you opened in Gmail count as read</li>
        <li><Tick />1 email you deleted in Gmail is deleted here too</li>
      </ul>
    </div>
  );
}

export function ChatPicture() {
  return (
    <div className="ls-phone">
      <p className="db-day">Yesterday</p>
      <p className="ls-bubble">When does my flight leave?</p>
      <p className="ls-short-reply">At 2:20 PM on {dayName(9)}. It was 1:05 PM before.</p>
      <p className="db-day">Today</p>
      <p className="ls-bubble">Has the bill come yet?</p>
      <p className="ls-short-reply">Yes. It's $64.20, due by {dayName(5)}.</p>
    </div>
  );
}
