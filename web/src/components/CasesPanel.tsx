import { useEffect, useRef, useState, type FormEvent, type PointerEvent, type ReactNode } from "react";
import {
  addCase, answerQuestion, changeCase, deleteCase, getCases, writeCaseDraft,
  type Case, type CaseDraft, type CaseDraftProblem, type CaseLine, type CaseList, type CaseNews, type CaseQuestion,
} from "../api/cases";
import { moveEvent } from "../api/events";
import { formatDay, nameOfDay, toLocalDateStr } from "../dates";
import type { Saved } from "../prepared";
import Draft from "./Draft";
import Postmark from "./Postmark";
import { Tick } from "./Reply";

const STAGES = [["applied", "Applied"], ["assessment", "Assessment"], ["interview", "Interview"], ["offer", "Offer"]] as const;
const REASONS = [["rejected", "rejected"], ["withdrawn", "withdrawn"], ["accepted", "accepted"], ["no_answer", "no answer"], ["completed", "completed"]] as const;
const FIRST_LINES = 4;
const SWIPE_STARTS = 12; // pixels. Less is a tap that wasn't quite still
const SWIPE_COUNTS = 90; // and from here on, letting go does it
const STORED = 14 * 24 * 60 * 60 * 1000; // how long the app has an email. After that, only Gmail does
const DRAFT_PROBLEMS: Record<CaseDraftProblem, string> = {
  nobody: "Only automatic addresses wrote to you about this, so there is nobody to ask.",
  reconnect: "The app can't open your Gmail anymore. Please reconnect it at the top.",
  limit: "You reached today's limit of 100 questions and drafts. Please try again tomorrow.",
  claude: "Couldn't write it now. Please try again.",
};

const nameOf = ({ company, role }: { company: string; role: string }) => (role ? `${company}, ${role}` : company);

function stageName({ stage, reason }: Case): string {
  return reason ? `Closed · ${REASONS.find(([r]) => r === reason)![1]}` : STAGES.find(([s]) => s === stage)![1];
}

type OpenEmail = { openEmailId: string | null; onOpenEmail: (id: string) => void; account: string | null };

/** What happened, the date, and who wrote it. The address is always there, because anyone can send an email. */
function News({ news, was, link, openEmailId, onOpenEmail, account }: { news: CaseNews; was?: CaseLine["was"]; link?: string | null } & OpenEmail) {
  const isStored = Date.now() - new Date(news.at).getTime() < STORED;
  return (
    <div>
      {news.says}
      {(news.due || was) && (
        <span className="date">
          {was && <><s>{formatDay(was.due, was.time)}</s>{" "}</>}
          {news.due ? <b>{formatDay(news.due, news.time)}</b> : news.change === "canceled" && "canceled"}
        </span>
      )}
      <small>
        {news.sender === null ? "Added by you" : news.sender === "you" ? "You wrote this" : news.sender}
        {news.email_id && (isStored
          ? <button type="button" className="more" aria-pressed={openEmailId === news.email_id} onClick={() => onOpenEmail(news.email_id!)}>Open the email</button>
          : link && account && <a className="more" href={`https://mail.google.com/mail/?authuser=${encodeURIComponent(account)}#all/${encodeURIComponent(link)}`} target="_blank" rel="noopener noreferrer">Open in Gmail</a>)}
      </small>
    </div>
  );
}

const dayOf = (at: string) => nameOfDay(toLocalDateStr(new Date(at)));

function Question({ question, save, ...email }: { question: CaseQuestion; save: (change: () => Promise<unknown>) => void } & OpenEmail) {
  const { cases, reason } = question;
  const answer = (to: string) => () => save(() => answerQuestion(question.id, to));
  return (
    <article className="db-watch db-case ask" aria-label="Question">
      <div className="db-watch-top">
        <strong>{cases.length === 1 ? `Does this belong to ${nameOf(cases[0])}?` : cases.length ? "Which application is this about?" : "Is this about an application of yours?"}</strong>
      </div>
      {cases.length === 1 && reason === "sender" && <p>This sender is new in this case, so nothing has changed yet.</p>}
      {cases.length === 1 && reason === "reopen" && <p>This case is closed. Your “Yes” opens it again.</p>}
      <ol>
        {question.news.map((n, i) => <li key={i}><time>{dayOf(n.at)}</time><News news={n} {...email} /></li>)}
      </ol>
      <div className="db-slip-buttons">
        {cases.map((c) => <button key={c.id} type="button" className="main" onClick={answer(c.id)}>{cases.length === 1 ? "Yes" : nameOf(c)}</button>)}
        <button type="button" className={cases.length ? "" : "main"} onClick={answer("new")}>New case</button>
        <button type="button" onClick={answer("none")}>Not an application</button>
      </div>
    </article>
  );
}

/** The hint that nothing has come for a while, with what the user can do about it. */
function Quiet({ item, saved, save }: { item: Case; saved: Saved; save: (change: () => Promise<unknown>) => void }) {
  const [draft, setDraft] = useState<CaseDraft | null>(null);
  const [writing, setWriting] = useState(false);
  const [problem, setProblem] = useState("");

  async function write() {
    setWriting(true);
    setProblem("");
    const answer = await writeCaseDraft(item.id).catch(() => ({ draft: null, problem: "claude" as const }));
    setDraft(answer.draft);
    if (answer.problem) setProblem(DRAFT_PROBLEMS[answer.problem]);
    setWriting(false);
  }

  return (
    <div className="hint">
      <p>No news for {item.quiet_days} days.{item.ask_to_close && " Should this case be closed?"}</p>
      {(item.ask_to_close || (item.person && !draft)) && (
        <div className="db-slip-buttons">
          {item.person && !draft && <button type="button" className={item.ask_to_close ? "" : "main"} disabled={writing} onClick={write}>{writing ? "Writing" : "Write a friendly question"}</button>}
          {item.ask_to_close && <button type="button" onClick={() => save(() => changeCase(item.id, { stage: "no_answer" }))}>Close</button>}
          {item.ask_to_close && <button type="button" onClick={() => save(() => changeCase(item.id, { keep_open: true }))}>Keep it open</button>}
          {problem && <p className="problem" role="alert">{problem}</p>}
        </div>
      )}
      {draft && <Draft item={draft} saved={saved} />}
    </div>
  );
}

const Bin = () => <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.5 5.5h13M8 5.2V3.5h4v1.7M5.2 5.5l.7 11h8.2l.7-11M8.4 8.7v4.8M11.6 8.7v4.8" /></svg>;

/** On a phone, a case follows the finger to the left or right. Up and down still scrolls, see `touch-action` in the CSS. */
function useSwipe(onRight: () => void, onLeft: () => void) {
  const [by, setBy] = useState(0);
  const from = useRef<number | null>(null);
  const far = (e: PointerEvent) => {
    const x = e.clientX - from.current!;
    return Math.sign(x) * Math.max(Math.abs(x) - SWIPE_STARTS, 0);
  };
  return {
    by,
    onPointerDown(e: PointerEvent) { if (e.pointerType === "touch" && e.isPrimary) from.current = e.clientX; },
    onPointerMove(e: PointerEvent) { if (e.isPrimary && from.current !== null) setBy(far(e)); },
    onPointerCancel() { from.current = null; setBy(0); },
    onPointerUp(e: PointerEvent) {
      if (!e.isPrimary || from.current === null) return;
      const moved = far(e);
      from.current = null;
      if (moved >= SWIPE_COUNTS) onRight();
      if (moved <= -SWIPE_COUNTS) onLeft();
      setBy(0);
    },
  };
}

function CaseCard({ item, saved, save, ...email }: { item: Case; saved: Saved; save: (change: () => Promise<unknown>) => Promise<boolean> } & OpenEmail) {
  const [showAll, setShowAll] = useState(false);
  const { next } = item;
  const lines = showAll ? item.lines : item.lines.slice(0, FIRST_LINES);
  const hidden = item.lines.length - lines.length;
  const isClosed = item.stage === "closed";
  const { by, ...swipe } = useSwipe(complete, remove);

  function complete() {
    save(() => changeCase(item.id, { stage: isClosed ? "open" : "completed" }));
  }

  function remove() {
    if (window.confirm(`Delete the case “${nameOf(item)}” with its history?\n\nYour emails and tasks stay. This can't be undone.`)) save(() => deleteCase(item.id));
  }

  return (
    <div className={`db-case-row${by ? " moving" : ""}`} {...swipe}>
      {by !== 0 && (
        <div className={`db-case-under ${by > 0 ? "complete" : "delete"}${Math.abs(by) >= SWIPE_COUNTS ? " far" : ""}`} aria-hidden="true">
          {by > 0 ? <><Tick />{isClosed ? "Open again" : "Completed"}</> : <>Delete<Bin /></>}
        </div>
      )}
      <article id={`case-${item.id}`} className={`db-watch db-case${isClosed ? " ended" : ""}`} style={{ translate: by ? `${by}px` : undefined }} aria-label={`Case: ${nameOf(item)}`} tabIndex={-1}>
        <div className="db-watch-top">
          <strong>{item.company}{item.role && <small>{item.role}</small>}</strong>
          <div className="db-case-actions">
            <input type="checkbox" checked={isClosed} onChange={complete} aria-label={`Completed: ${nameOf(item)}`} title={isClosed ? "Open again" : "Mark as completed"} />
            <button type="button" onClick={remove} aria-label={`Delete: ${nameOf(item)}`} title="Delete"><Bin /></button>
          </div>
          <span className="db-today-when">{stageName(item)}</span>
        </div>
        {next && <p className="next">Next: <b>{next.what}</b>{next.due && ` · ${formatDay(next.due, next.time)}`}</p>}
        {item.events.map((e) => (
          <div key={e.id} className="hint">
            <p>“{e.title}” is in your calendar with the old date.</p>
            <div className="db-slip-buttons">
              <button type="button" className="main" onClick={() => save(async () => { await moveEvent(e.id, e.date, e.time); await saved.reload(); })}>Update the event</button>
              <span className="state">to {formatDay(e.date, e.time)}</span>
            </div>
          </div>
        ))}
        {item.quiet_days !== null && <Quiet item={item} saved={saved} save={save} />}
        <ol>
          {lines.map((l) => (
            <li key={l.id} className={l.change ?? ""}>
              <time>{dayOf(l.at)}</time>
              <News news={l} was={l.was} link={l.thread_id} {...email} />
            </li>
          ))}
          {hidden > 0 && <li><time /><div><button type="button" className="more" onClick={() => setShowAll(true)}>Show {hidden} earlier</button></div></li>}
        </ol>
        {item.lines.length === 0 && <p>Nothing here yet. News from your mail will be listed here.</p>}
      </article>
    </div>
  );
}

/** Every job application that Sherlock follows. Its words come from emails, so they are shown as React text, never HTML. */
export default function CasesPanel({ syncing, lastSyncedAt, saved, account, openCase, openEmailId, onOpenEmail, onAnswered }: {
  syncing: boolean;
  lastSyncedAt: number | undefined;
  saved: Saved;
  account: string | null;
  openCase: string | null; // the user came here for this one, from the Today view or the chat
  openEmailId: string | null;
  onOpenEmail: (id: string) => void;
  onAnswered: () => void; // the number of questions at the icon has changed
}) {
  const [list, setList] = useState<CaseList | null>(null);
  const [problem, setProblem] = useState("");
  const [saving, setSaving] = useState(false);
  const [adding, setAdding] = useState(false);
  const [company, setCompany] = useState("");
  const [role, setRole] = useState("");

  async function load() {
    try {
      setList(await getCases());
      setProblem("");
    } catch {
      setProblem("Couldn't load your cases.");
    }
  }

  // News is saved one conversation at a time, so the list grows until the sync is done.
  useEffect(() => {
    load();
    const reload = () => { if (document.visibilityState === "visible") load(); };
    document.addEventListener("visibilitychange", reload);
    const timer = syncing ? setInterval(load, 3000) : undefined;
    return () => {
      document.removeEventListener("visibilitychange", reload);
      clearInterval(timer);
    };
  }, [syncing, lastSyncedAt]);

  const wanted = openCase && list?.cases.find((c) => c.id === openCase);
  useEffect(() => {
    const card = wanted && document.getElementById(`case-${wanted.id}`);
    if (!card) return;
    card.closest("details")?.setAttribute("open", "");
    card.scrollIntoView({ block: "start" });
    card.focus({ preventScroll: true });
  }, [openCase, !!wanted]);

  /** Whether it worked. What the page shows is always what the server has saved. */
  async function save(change: () => Promise<unknown>): Promise<boolean> {
    if (saving) return false;
    setSaving(true);
    const worked = await change().then(() => true, () => false);
    await load();
    if (!worked) setProblem("Couldn't save that. Please try again.");
    setSaving(false);
    return worked;
  }

  async function add(e: FormEvent) {
    e.preventDefault();
    if (!(await save(() => addCase(company, role)))) return;
    setAdding(false);
    setCompany("");
    setRole("");
  }

  const { on, unchecked = 0, questions = [], cases = [] } = list ?? {};
  const open = cases.filter((c) => c.stage !== "closed");
  const closed = cases.filter((c) => c.stage === "closed");
  const email = { openEmailId, onOpenEmail, account };
  const card = (c: Case) => <CaseCard key={c.id} item={c} saved={saved} save={save} {...email} />;
  const head = (stamp: string[], title: ReactNode, button?: ReactNode) => (
    <div className="db-today-head"><Postmark lines={stamp} /><h2>{title}</h2><span className="db-waves" />{button}</div>
  );

  return (
    <div className="db-today" aria-busy={saving}>
      {problem && <div className="db-event-error" role="alert">{problem}</div>}
      {!list && !problem && <div className="db-today-empty">Loading…</div>}
      {openCase && list && !wanted && <div className="db-today-note" role="status">This case no longer exists.</div>}
      {on === false && <div className="db-today-note" role="status">Cases are off, so nothing new is added. You can turn them on in the settings.</div>}
      {on && unchecked > 0 && (
        <div className="db-today-note" role="status">
          {syncing
            ? `Reading your mail… ${unchecked} left`
            : `${unchecked} ${unchecked === 1 ? "email isn't" : "emails aren't"} read yet. Sherlock reads up to 100 conversations a day, newest first.`}
          {syncing && <span className="db-waves moving" />}
        </div>
      )}

      {questions.length > 0 && (
        <section aria-label="Questions">
          {head(["not", "?", "sure"], `Questions (${questions.length})`)}
          {questions.map((q) => <Question key={q.id} question={q} save={(change) => { save(change).then(onAnswered); }} {...email} />)}
        </section>
      )}

      {list && (
        <section aria-label="Applications">
          {head(["open", String(open.length), "now"], "Applications", <button type="button" className="add" aria-expanded={adding} onClick={() => setAdding(!adding)}>Add one</button>)}
          {adding && (
            <form className="db-watch db-case edit" onSubmit={add}>
              <label>Company<input value={company} onChange={(e) => setCompany(e.target.value)} maxLength={80} required autoFocus /></label>
              <label>Role<input value={role} onChange={(e) => setRole(e.target.value)} maxLength={80} /></label>
              <button type="submit">Add</button>
            </form>
          )}
          {cases.length > 0 && <p className="db-case-swipe">Swipe a case right when it's completed, or left to delete it.</p>}
          {open.map(card)}
          {open.length === 0 && <p className="db-case-none">{syncing && unchecked > 0 ? "Sherlock is still reading your mail." : "None yet. When a company confirms your application or invites you, it is listed here."}</p>}
        </section>
      )}

      {closed.length > 0 && (
        <details className="db-case-closed">
          <summary>Closed ({closed.length})</summary>
          <section aria-label="Closed">{closed.map(card)}</section>
        </details>
      )}
    </div>
  );
}
