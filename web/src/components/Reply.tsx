import { useState, type CSSProperties } from "react";
import { addressOf } from "../calendar";
import { formatShortDate, toLocalDateStr } from "../dates";
import type { Saved } from "../prepared";
import { readReply } from "../replyText";
import type { EmailResult } from "../types";
import type { Message } from "../useChat";
import Draft from "./Draft";
import Postmark from "./Postmark";
import Proposal from "./Proposal";
import Sherlock from "./Sherlock";
import WatchCard, { WatchButtons } from "./WatchButtons";

const FIRST_ROWS = 5;

type OpenEmail = { openEmailId: string | null; setOpenEmailId: (id: string | null) => void };

/** "Maya Lin" from "Maya Lin <maya@univ.example>". */
/** Only the name, for example "Maya Lin". The address if there is no name. */
export function nameOf(from: string): string {
  return from.replace(/\s*<[^<>]*>\s*$/, "").replace(/^"(.*)"$/, "$1") || from;
}

/** Builds React text, never HTML: replies can quote emails, and anyone can send those. */
function withBold(text: string) {
  return text.split(/(\*\*.+?\*\*|\*\S(?:[^*]*\S)?\*)/g).map((part, i) =>
    i % 2 === 0 ? part.replace(/\*\*/g, "") // the end of a bold part that is still being written is missing
      : part.startsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong>
      : <em key={i}>{part.slice(1, -1)}</em>);
}

export const Envelope = () => (
  <svg className="db-envelope" viewBox="0 0 24 24" aria-hidden="true">
    <path className="paper" d="M7 12V5.5h10V12" />
    <rect x="3" y="8" width="18" height="12.5" rx="3" />
    <path className="flap" d="m3.8 9.3 6.9 5.2q1.3 1 2.6 0l6.9-5.2" />
  </svg>
);

export const Tick = () => <svg className="db-tick" viewBox="0 0 16 16" aria-hidden="true"><path d="m3 8.5 3.4 3.4L13 4.8" /></svg>;

/** The emails of a list. The filters only look at what is already here, so they cost nothing. */
function EmailList({ emails, total, showAddress, openEmailId, setOpenEmailId }: { emails: EmailResult[]; total?: number; showAddress?: boolean } & OpenEmail) {
  const [filter, setFilter] = useState("");
  const [showAll, setShowAll] = useState(false);
  const today = toLocalDateStr(new Date());
  const filters: Record<string, EmailResult[]> = {
    Today: emails.filter((e) => e.date && toLocalDateStr(new Date(e.date)) === today),
    Unread: emails.filter((e) => e.isUnread),
    "With a file": emails.filter((e) => e.hasAttachment),
  };
  const useful = emails.length > FIRST_ROWS ? Object.keys(filters).filter((f) => filters[f].length > 0 && filters[f].length < emails.length) : [];
  const fitting = filters[filter] ?? emails;
  const rows = showAll ? fitting : fitting.slice(0, FIRST_ROWS);
  const isCut = total !== undefined && total > emails.length;
  return (
    <>
      {isCut && <p className="db-letter-note">These are the newest {emails.length} of {total} emails.</p>}
      {useful.length > 0 && (
        <div className="db-filters" role="group" aria-label="Filter the list">
          {["", ...useful].map((f) => (
            <button key={f} type="button" aria-pressed={filter === f} onClick={() => { setFilter(f); setShowAll(false); }}>
              {f || "All"} {(filters[f] ?? emails).length}
            </button>
          ))}
        </div>
      )}
      <ul className="db-mails">
        {rows.map((e, i) => (
          <li key={e.id} style={{ "--i": i % FIRST_ROWS } as CSSProperties}>
            <button type="button" aria-pressed={openEmailId === e.id} title={e.from} onClick={() => setOpenEmailId(openEmailId === e.id ? null : e.id)}>
              <span className="db-mail-text">{showAddress ? <strong className="address">{addressOf(e.from)}</strong> : <strong>{nameOf(e.from)}</strong>}<span>{e.subject}</span></span>
              {e.hasAttachment && (
                <svg className="db-clip" viewBox="0 0 16 16" role="img" aria-label="Has a file"><path d="m13 7.3-5.2 5.2a3 3 0 0 1-4.3-4.3l5.4-5.4a2 2 0 0 1 2.9 2.9L6.5 11a1 1 0 0 1-1.4-1.4l4.7-4.7" /></svg>
              )}
              <time>{formatShortDate(e.date)}</time>
              <span className="db-open"><Envelope /></span>
            </button>
          </li>
        ))}
      </ul>
      {fitting.length > rows.length && (
        <button type="button" className="db-letter-more" onClick={() => setShowAll(true)}>Show the other {fitting.length - rows.length}</button>
      )}
    </>
  );
}

/** Up to 3 buttons for the emails a reply comes from. More are behind one button. */
function Sources({ emails, showAddress, openEmailId, setOpenEmailId }: { emails: EmailResult[]; showAddress?: boolean } & OpenEmail) {
  const [listed, setListed] = useState(false);
  if (emails.length > 3) {
    return listed ? <EmailList emails={emails} showAddress={showAddress} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId} />
      : <button type="button" className="db-source" onClick={() => setListed(true)}><Envelope />Show the {emails.length} emails</button>;
  }
  return (
    <div className="db-sources">
      {emails.map((e) => (
        <button key={e.id} type="button" className="db-source" aria-pressed={openEmailId === e.id} title={e.subject}
          onClick={() => setOpenEmailId(openEmailId === e.id ? null : e.id)}>
          <Envelope />{showAddress ? <span className="address">{addressOf(e.from)}</span> : <span>{emails.length === 1 ? "Open the email" : nameOf(e.from)}</span>}
        </button>
      ))}
    </div>
  );
}

function stampOf({ at }: Message): string[] {
  const day = new Date(at);
  const [clock, half] = day.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).split(/\s/);
  return [
    [day.toLocaleDateString("en-US", { weekday: "short" }), half].filter(Boolean).join(" "),
    clock,
    day.toLocaleDateString("en-US", { month: "short", day: "numeric" }),
  ];
}

/** A reply: first the steps Sherlock takes, then a letter with the answer. */
export default function Reply({ message, writing, onSettings, onOpenCase, onAsk, saved, openEmailId, setOpenEmailId }: { message: Message; writing: boolean; onSettings?: () => void; onOpenCase?: (id: string) => void; onAsk?: (question: string, emailId: string) => void; saved?: Saved } & OpenEmail) {
  const [showSteps, setShowSteps] = useState(false);
  const { steps = [], results = [], citations = [], mode } = message;
  const reply = message.content || !writing ? readReply(message.content, !writing) : null;

  if (!reply) {
    return (
      <div className="db-reply">
        <Sherlock busy />
        <ol className="db-steps" aria-live="polite">
          {steps.slice(0, -1).map((s, i) => <li key={i}><Tick />{s.done}</li>)}
          <li key={steps.length} className="now"><span>{steps[steps.length - 1]?.text ?? "Reading your question"}</span><i className="db-waves moving" /></li>
        </ol>
      </div>
    );
  }

  const emailOf = (n: number) => citations.find((c) => c.n === n)?.id;
  const emailsOf = (cites: number[]) => [...new Set(cites.map(emailOf))].flatMap((id) => (id ? [id] : []));
  const byItems = new Set(emailsOf(reply.blocks.flatMap((b) => (b.kind === "item" ? b.cites : []))));
  // An item has its own button. The other emails that the reply comes from are below it.
  const isAnswer = mode === "answer" || mode === "extract";
  const sources = isAnswer ? results.filter((r) => citations.some((c) => c.id === r.id) && !byItems.has(r.id)) : mode === "summarize" ? results : [];
  const { title } = reply;
  const { watch, case: caseNews } = message;

  return (
    <div className="db-reply">
      <Sherlock />
      <div className="db-letter-space">
        <article className={`db-letter${message.live ? " live" : ""}`}>
          <div className="db-letter-mark">{!writing && <Postmark lines={stampOf(message)} />}</div>
          {title && <h2 className={title.text.length > 55 ? "long" : ""}>{withBold(title.text)}</h2>}
          <div className={title ? "db-letter-body below" : "db-letter-body"}>
            {reply.blocks.map((b, i) =>
              b.kind === "heading" ? <h3 key={i}>{withBold(b.text)}</h3>
                : b.kind === "text" ? <p key={i}>{withBold(b.text)}</p>
                : (
                  <div key={i} className="db-letter-item">
                    {b.number && <span className="db-letter-number">{b.number}</span>}
                    <p>{withBold(b.text)}</p>
                    {emailsOf(b.cites).map((id) => {
                      const from = results.find((r) => r.id === id)?.from;
                      return (
                        <button key={id} type="button" className="db-open" aria-pressed={openEmailId === id} onClick={() => setOpenEmailId(openEmailId === id ? null : id)}
                          title={from ? `Open the email from ${nameOf(from)}` : "Open the email"} aria-label={from ? `Open the email from ${nameOf(from)}` : "Open the email"}>
                          <Envelope />
                        </button>
                      );
                    })}
                  </div>
                ))}
            {!writing && mode === "find" && results.length > 0 && <EmailList emails={results} total={message.total} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId} />}
            {/* A fake email can carry any name and create a fake task, so the daily message shows the address. */}
            {!writing && !watch && !caseNews && sources.length > 0 && <Sources emails={sources} showAddress={message.daily} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId} />}
            {(watch || caseNews) && results.length > 0 && <p className="db-letter-note address">From {[...new Set(results.map((r) => addressOf(r.from)))].join(", ")}</p>}
            {watch && saved && (
              <div className="db-slip-buttons">
                {results.length === 1 && <button type="button" className="main" aria-pressed={openEmailId === results[0].id} onClick={() => setOpenEmailId(openEmailId === results[0].id ? null : results[0].id)}>Open the email</button>}
                {results.length === 1 && onAsk && <button type="button" onClick={() => onAsk("What are the action items in this email?", results[0].id)}>What to do</button>}
                <WatchButtons item={watch} news={watch.fit} saved={saved} />
              </div>
            )}
            {caseNews && onOpenCase && (
              <div className="db-slip-buttons">
                {results.length === 1 && <button type="button" className="main" aria-pressed={openEmailId === results[0].id} onClick={() => setOpenEmailId(openEmailId === results[0].id ? null : results[0].id)}>Open the email</button>}
                <button type="button" onClick={() => onOpenCase(caseNews.id)}>Open the case</button>
              </div>
            )}
            {!writing && saved && message.prepared?.map((p, _, all) => p.kind === "draft"
              ? <Draft key={p.id} item={p} saved={saved} />
              : p.kind === "watch" || p.kind === "stop" ? <WatchCard key={p.id} item={p} saved={saved} />
              : <Proposal key={p.id} item={p} all={all} saved={saved} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId} />)}
          </div>
          {message.daily && <footer>Daily message · <button type="button" className="link" onClick={onSettings} aria-label="Change the daily message">Change</button></footer>}
          {!writing && steps.length > 0 && (
            <footer>
              <button type="button" aria-expanded={showSteps} onClick={() => setShowSteps(!showSteps)}>
                {steps.length} step{steps.length > 1 && "s"}
                <svg viewBox="0 0 12 12" aria-hidden="true"><path d="m2.5 4.5 3.5 3.5 3.5-3.5" /></svg>
              </button>
              {showSteps && <ol>{steps.map((s, i) => <li key={i}><Tick />{s.done}</li>)}</ol>}
            </footer>
          )}
        </article>
      </div>
    </div>
  );
}
