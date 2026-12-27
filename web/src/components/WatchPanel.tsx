import { useState } from "react";
import type { Watch, WatchEvent } from "../api/watches";
import { addressOf } from "../calendar";
import { ago, nameOfDay, toLocalDateStr } from "../dates";
import type { Saved } from "../prepared";
import Postmark from "./Postmark";
import { WatchButtons } from "./WatchButtons";

const DAYS = 30; // that a watch lasts
const DAY = 24 * 60 * 60 * 1000;
const FIRST_EVENTS = 5;

function dayOf(at: string): string {
  return nameOfDay(toLocalDateStr(new Date(at)));
}

/** Which of its 30 days it is, starting with 1. If the user let it go on, they start again. */
function dayNumber({ ends_at }: Watch): number {
  return Math.min(Math.max(DAYS + 1 - Math.ceil((new Date(ends_at).getTime() - Date.now()) / DAY), 1), DAYS);
}

function saysOf(event: WatchEvent, watch: Watch): string {
  if (event.fit === "maybe") return "This could be it";
  if (event.fit === "other") return "Not it, but about the same thing";
  if (watch.every) return "One came";
  // The last clear one ended the watch, unless the user let it go on after that.
  return watch.status === "found" && event === watch.news.filter((e) => e.fit === "clear").pop() ? "It came" : "Looked like it";
}

/** What happened to one watch, like the way of a parcel. There is no progress to show: an email comes or it doesn't. */
function WatchHistory({ watch, saved, openEmailId, onOpenEmail }: { watch: Watch; saved: Saved; openEmailId: string | null; onOpenEmail: (id: string) => void }) {
  const [showAll, setShowAll] = useState(false);
  const running = watch.status === "running";
  const events = showAll ? watch.news : watch.news.slice(-FIRST_EVENTS);
  const hidden = watch.news.length - events.length;

  return (
    <article className={`db-watch${running ? "" : " ended"}`} aria-label={`Watch: ${watch.what}`}>
      <div className="db-watch-top">
        <strong>{watch.what}</strong>
        {running && <span className="db-today-when">Day {dayNumber(watch)} of {DAYS}</span>}
      </div>
      {watch.every && <p>Every time one arrives</p>}
      <ol>
        <li><time>{dayOf(watch.started_at)}</time><div>Started watching</div></li>
        {hidden > 0 && <li><time /><div><button type="button" className="more" onClick={() => setShowAll(true)}>Show {hidden} earlier {hidden === 1 ? "email" : "emails"}</button></div></li>}
        {events.map((e) => (
          <li key={`${e.email_id} ${e.fit}`} className={e.fit}>
            <time>{dayOf(e.at)}</time>
            <div>
              {saysOf(e, watch)}
              {e.sender === null ? <small>This email is no longer stored here</small> : (
                <button type="button" className="email" aria-pressed={openEmailId === e.email_id} onClick={() => onOpenEmail(e.email_id)} title="Open the email">
                  <strong>{e.subject}</strong>
                  <small>{addressOf(e.sender)}</small>
                </button>
              )}
            </div>
          </li>
        ))}
        {running && (
          <li className="now">
            <time>Now</time>
            <div>{watch.checked_at ? `Last checked ${ago(new Date(watch.checked_at))}` : "Not checked yet. New mail is checked about every 10 minutes."}</div>
          </li>
        )}
        {watch.status === "stopped" && <li><time>{dayOf(watch.ended_at!)}</time><div>You stopped it</div></li>}
        {watch.status === "over" && <li><time>{dayOf(watch.ended_at!)}</time><div>Ended after {DAYS} days</div></li>}
        {watch.status === "found" && !watch.news.length && <li className="clear"><time>{dayOf(watch.ended_at!)}</time><div>It came</div></li>}
      </ol>
      <div className="db-slip-buttons">
        <WatchButtons item={{ id: watch.id, what: watch.what, fit: "clear" }} news={watch.status === "found" ? "clear" : undefined} saved={saved} showState={false} />
      </div>
    </article>
  );
}

/** Everything the user is waiting for, and what ended in the last 14 days. A watch starts in the chat, because Sherlock looks in the
    stored mail first. Emails are shown as React text, never HTML: anyone can send one. */
export default function WatchPanel({ saved, failed, openEmailId, onOpenEmail, onExample }: {
  saved: Saved;
  failed: boolean;
  openEmailId: string | null;
  onOpenEmail: (id: string) => void;
  onExample: (question: string) => void;
}) {
  const { watches } = saved;
  const running = watches?.filter((w) => w.status === "running") ?? [];
  const ended = (watches?.filter((w) => w.status !== "running") ?? []).sort((a, b) => b.ended_at!.localeCompare(a.ended_at!));
  const today = new Date();
  const history = (w: Watch) => <WatchHistory key={w.id} watch={w} saved={saved} openEmailId={openEmailId} onOpenEmail={onOpenEmail} />;

  return (
    <div className="db-today">
      {failed && <div className="db-event-error" role="alert">Couldn't load what you're waiting for.</div>}
      {!watches && !failed && <div className="db-today-empty">Loading…</div>}

      {watches && running.length === 0 && (
        <div className="db-today-offer">
          <div className="db-today-head">
            <strong>Waiting for an email?</strong>
            <Postmark lines={["any", "?", "day"]} />
          </div>
          <p>Tell Sherlock which one in the chat. It looks in your new mail for up to {DAYS} days, and tells you when it comes. What it finds is listed here.</p>
          <button type="button" className="db-event-submit" onClick={() => onExample("Tell me when ")}>Tell me when …</button>
        </div>
      )}

      {running.length > 0 && (
        <section aria-label="Watching">
          <div className="db-today-head">
            <Postmark lines={[today.toLocaleDateString("en-US", { weekday: "short" }), String(today.getDate()), today.toLocaleDateString("en-US", { month: "short" })]} />
            <h2>Watching ({running.length})</h2>
            <span className="db-waves" />
          </div>
          {running.map(history)}
        </section>
      )}

      {ended.length > 0 && (
        <section aria-label="Ended">
          <div className="db-today-head">
            <Postmark lines={["last", "14", "days"]} />
            <h2>Ended</h2>
            <span className="db-waves" />
          </div>
          {ended.map(history)}
        </section>
      )}
    </div>
  );
}
