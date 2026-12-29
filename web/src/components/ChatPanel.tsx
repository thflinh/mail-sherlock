import { Fragment, useEffect, useRef } from "react";
import { nameOfDay, toLocalDateStr } from "../dates";
import type { Saved } from "../prepared";
import { dayOf, type Message, type useChat } from "../useChat";
import Reply from "./Reply";
import Sherlock from "./Sherlock";

const EXAMPLES = [
  "What do I have to do this week?",
  "Which emails haven't I read yet?",
  "Summarize the emails I got today",
  "When is my next appointment?",
];
// These work with only the newest mail.
const FIRST_EXAMPLES = [
  "What did I miss today?",
  "What is my newest email about?",
  "Which emails haven't I read yet?",
];

function greetingForHour(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 17) return "Good afternoon";
  return "Good evening";
}

type Props = {
  chat: ReturnType<typeof useChat>;
  query: string; // what is in the box for questions. Another view can put the start of one there
  setQuery: (query: string) => void;
  // The box for questions is always there. The messages are hidden while another view is open.
  showMessages: boolean;
  onSettings: () => void;
  onOpenToday: () => void;
  onOpenCase: (id: string) => void;
  openEmailId: string | null;
  setOpenEmailId: (id: string | null) => void;
  canSearch: boolean;
  casesOn: boolean;
  tasksOn: boolean;
  name: string;
  emailCount: number;
  syncing: boolean;
  mailSince: Date | null; // during a long sync: mail from before that isn't all here yet
  notDownloaded: number;
  saved: Saved;
};

export default function ChatPanel({ chat, query, setQuery, showMessages, onSettings, onOpenToday, onOpenCase, openEmailId, setOpenEmailId, canSearch, casesOn, tasksOn, name, emailCount, syncing, mailSince, notDownloaded, saved }: Props) {
  const { messages, loaded, typing, chatRef } = chat;
  const inputRef = useRef<HTMLInputElement>(null);
  const today = toLocalDateStr(new Date());
  const newest: Message | undefined = messages[messages.length - 1];
  const startsFresh = !newest || dayOf(newest) !== today; // Claude remembers nothing from the days before

  // Opening the chat shows its newest message, not its first. On a new day, the greeting or the daily message is below that.
  useEffect(() => {
    if (showMessages) chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight });
  }, [showMessages, loaded, today, startsFresh]);

  function sendMessage(text: string = query, emailId?: string) {
    const msg = text.trim();
    if (!msg) { inputRef.current?.focus(); return; }
    if (typing || !canSearch) return;
    setQuery("");
    chat.send(msg, emailId);
  }

  const openEmail = openEmailId ? messages.flatMap((m) => m.results ?? []).find((r) => r.id === openEmailId) ?? null : null;

  const waiting = syncing && emailCount === 0; // for the first mail of a new user
  const examples = (
    <div className="db-asks">
      {(mailSince ? FIRST_EXAMPLES : EXAMPLES).map((q) => <button key={q} type="button" onClick={() => sendMessage(q)}>{q}</button>)}
      {mailSince && !tasksOn && <button type="button" onClick={onOpenToday}>Find what I have to do</button>}
    </div>
  );

  // A reply about one email can be continued. With an email open, the buttons for it are at the question box.
  function followUps(m: Message) {
    if (m.daily) return m === newest && !startsFresh && examples;
    if (m.watch || m.case) return null; // it has buttons of its own
    const emails = [...new Set((m.citations ?? []).map((c) => c.id))];
    const email = m.results?.find((r) => r.id === emails[0]);
    if (m !== newest || typing || openEmailId || emails.length !== 1 || !email) return null;
    return (
      <div className="db-asks">
        <button type="button" onClick={() => sendMessage("What else is important in this email?", email.id)}>More about this email</button>
        <button type="button" onClick={() => sendMessage(`Find more emails like this one about "${email.subject}"`, email.id)}>Find similar emails</button>
      </div>
    );
  }

  return (
    <>
      {showMessages && (
        <div className="db-chat-area" ref={chatRef}>
          {messages.map((m, i) => {
            const day = dayOf(m);
            return (
              <Fragment key={m.id}>
                {(i === 0 || day !== dayOf(messages[i - 1])) && <p className="db-day">{nameOfDay(day)}</p>}
                {m.role === "user" ? <p className="db-question">{m.content}</p> : (
                  <div id={m.id}>
                    <Reply message={m} writing={typing && m === newest} onSettings={onSettings} onOpenCase={onOpenCase} onAsk={sendMessage} saved={saved} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId} />
                    {followUps(m)}
                  </div>
                )}
              </Fragment>
            );
          })}
          {newest && startsFresh && <p className="db-day">Today</p>}
          {loaded && startsFresh && (
            <div className="db-welcome">
              <Sherlock busy={waiting} />
              <h2>{canSearch ? <>{greetingForHour()}, <em>{name}</em></> : "Connect your Gmail to start"}</h2>
              {canSearch && (
                <p role="status">
                  {waiting ? "Getting your newest mail. This takes a few seconds."
                    : mailSince ? "Your newest mail is here, so you can start. Older mail is still coming in."
                    : "What are you looking for?"}
                </p>
              )}
              {canSearch && !waiting && examples}
            </div>
          )}
        </div>
      )}

      <div className="db-input-bar">
        {openEmail && (
          <div className="db-reading">
            <span>Asking about <strong>{openEmail.subject}</strong></span>
            <button type="button" className="db-reading-close" onClick={() => setOpenEmailId(null)} aria-label="Stop reading this email">×</button>
            <div className="db-asks">
              <button type="button" disabled={typing} onClick={() => sendMessage("Summarize this email")}>Summarize</button>
              <button type="button" disabled={typing} onClick={() => sendMessage("What are the action items in this email?")}>What to do</button>
              <button type="button" disabled={typing} onClick={() => sendMessage("What are the key dates or deadlines?")}>Dates</button>
              <button type="button" disabled={typing} onClick={() => sendMessage("Write a reply to this email")}>Write a reply</button>
            </div>
          </div>
        )}
        <div className="db-input-wrap">
          <input
            ref={inputRef}
            id="db-question"
            type="text"
            aria-label="Ask about your mail"
            placeholder={!canSearch ? "Connect Gmail to search your mail" : openEmail ? "Ask about this email" : "Ask about your mail"}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") sendMessage();
            }}
            disabled={!canSearch}
          />
          {typing ? (
            <button className="db-send-btn" type="button" onClick={chat.stop} aria-label="Stop" title="Stop">
              <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden><rect x="2" y="2" width="12" height="12" rx="3" fill="white" /></svg>
            </button>
          ) : (
            <button className="db-send-btn" type="button" onClick={() => sendMessage()} disabled={!query.trim() || !canSearch} aria-label="Send" title="Send">
              <svg width="20" height="20" viewBox="0 0 15 15" fill="none" aria-hidden>
                <path d="M13 7.5L2 2l2.5 5.5L2 13z" fill="white" />
              </svg>
            </button>
          )}
        </div>
        <div className="db-input-hint">
          {waiting ? "Getting your mail"
            : mailSince ? `Ready: mail since ${mailSince.toLocaleString("en-US", { weekday: "long", hour: "numeric", minute: "2-digit" })}. Getting older mail`
            : `Answers come from your last 7 days of mail${casesOn ? " and your cases" : ""}`}
          {emailCount > 0 && ` · ${emailCount.toLocaleString()} emails`}
          {notDownloaded > 0 && ` · ${notDownloaded} couldn't be downloaded`}
        </div>
      </div>
    </>
  );
}
