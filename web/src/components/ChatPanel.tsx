import { useEffect, useRef, useState } from "react";
import type { Citation } from "../types";
import { formatEmailDate } from "../dates";
import type { useChat } from "../useChat";

type Props = {
  chat: ReturnType<typeof useChat>;
  // The box for questions is always there. The messages are hidden while the Today view is open.
  showMessages: boolean;
  openEmailId: string | null;
  setOpenEmailId: (id: string | null) => void;
  canSearch: boolean;
  userInitials: string;
};

export default function ChatPanel({ chat, showMessages, openEmailId, setOpenEmailId, canSearch, userInitials }: Props) {
  const { messages, typing, chatRef, openEmailWithContext } = chat;
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  // Going back to the chat shows its newest message, not its first.
  useEffect(() => {
    if (showMessages) chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight });
  }, [showMessages]);

  function sendMessage(text: string = query, emailId?: string | null) {
    const msg = text.trim();
    if (!msg) { inputRef.current?.focus(); return; }
    if (typing) return;
    setQuery("");
    chat.send(msg, emailId);
  }

  const openEmailResult = openEmailId
    ? messages.flatMap((m) => m.results ?? []).find((r) => r.id === openEmailId) ?? null
    : null;
  const sendDisabled = !query.trim() || typing || !canSearch;

  // Builds React text, never HTML: messages can quote email subjects, and anyone can send those.
  // split() puts the captured bold parts at odd indexes.
  function formatContent(text: string, citations: Citation[] = []) {
    const withMarks = (part: string) =>
      part.split(/\[\^(\d+)\]/g).map((piece, i) => {
        if (i % 2 === 0) return piece;
        const cited = citations.find((c) => c.n === Number(piece));
        return cited && (
          <button key={i} type="button" className="db-cite" title={cited.quote} aria-label={`Open source ${piece}`}
            onClick={() => setOpenEmailId(cited.id)}>{piece}</button>
        );
      });
    return text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{withMarks(part)}</strong> : <span key={i}>{withMarks(part)}</span>));
  }

  return (
    <>
      {showMessages && (
      <div className="db-chat-area" ref={chatRef}>
        {messages.map((msg) => (
          <div key={msg.id} className={`db-msg-row${msg.role === "user" ? " user" : ""}`}>
            {msg.role === "ai" && (
              <div className="db-msg-avatar ai-av">
                <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                  <path d="M8 2l1.2 2.8L12 5.5l-2.2 2.1.6 3L8 9.2 5.6 10.6l.6-3L4 5.5l2.8-.7z" fill="#9B72CF" />
                </svg>
              </div>
            )}
            <div className={`db-bubble ${msg.role}`}>
              {msg.status ? <span className="db-status">{msg.status}</span> : <span>{formatContent(msg.content, msg.citations)}</span>}

              {(() => {
                if (!msg.results || msg.results.length === 0) return null;
                // An answer shows only the emails it cites, in the order of their numbers.
                const isAnswer = msg.mode === "answer" || msg.mode === "extract";
                const cited = msg.citations ?? [];
                const citedIds = [...new Set(cited.map((c) => c.id))];
                const resultsToShow = isAnswer
                  ? citedIds.flatMap((id) => msg.results!.filter((r) => r.id === id))
                  : msg.mode === "summarize"
                  ? msg.results.filter((r) => r.id === msg.activeEmailId).slice(0, 1)
                  : msg.results;
                if (resultsToShow.length === 0) return null;
                return (
                <div className="db-rc-list">
                  {msg.total !== undefined && (
                    <div className="db-rc-count">
                      {msg.total > resultsToShow.length ? `The newest ${resultsToShow.length} of ${msg.total} emails` : `${msg.total} email${msg.total === 1 ? "" : "s"}`}
                    </div>
                  )}
                  {resultsToShow.map((r) => {
                    const smartLabels = r.smartLabels ?? [];
                    const isOpen = openEmailId === r.id;
                    const open = () => (isOpen ? setOpenEmailId(null) : isAnswer ? setOpenEmailId(r.id) : openEmailWithContext(r));
                    const quotes = [...new Set(cited.filter((c) => c.id === r.id && c.quote).map((c) => c.quote))];
                    return (
                      <div
                        key={r.id}
                        className={`db-rc${isOpen ? " db-rc-open" : ""}`}
                        role="button"
                        tabIndex={0}
                        onClick={open}
                        onKeyDown={(e) => e.key === "Enter" && open()}
                      >
                        <div className="db-rc-top">
                          <span className="db-rc-from">
                            {isAnswer && <span className="db-cite">{citedIds.indexOf(r.id) + 1}</span>}
                            {r.from}
                          </span>
                          <span className="db-rc-date">{formatEmailDate(r.date)}</span>
                        </div>
                        <div className="db-rc-subj">{r.subject}</div>
                        {quotes.length > 0
                          ? <div className="db-rc-quote">“{quotes.join(" … ")}”</div>
                          : <div className="db-rc-snip">{r.snippet}</div>}
                        <div className="db-rc-foot">
                          {smartLabels.map((label) => (
                            <span key={label} className={`db-rc-tag db-label-${label}`}>
                              {label}
                            </span>
                          ))}
                          {r.hasAttachment && (
                            <span className="db-rc-attach">📎</span>
                          )}
                          <span className="db-rc-open-hint">{isOpen ? "Reading ↑" : "Read →"}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
                );
              })()}

              {msg.suggestions && (
                <div className="db-suggestions">
                  {msg.suggestions.map((s) => (
                    <span
                      key={s.label}
                      className="db-sug"
                      onClick={() => {
                        if (!s.query) {
                          setOpenEmailId(null);
                          setQuery("");
                          setTimeout(() => inputRef.current?.focus(), 0);
                        } else {
                          sendMessage(s.query, msg.activeEmailId);
                        }
                      }}
                    >
                      {s.label}
                    </span>
                  ))}
                </div>
              )}
              <div className="db-bubble-foot">
                <span className="db-bubble-ts">{msg.time}</span>
              </div>
            </div>
            {msg.role === "user" && <div className="db-msg-avatar user-av">{userInitials}</div>}
          </div>
        ))}

        {typing && (
          <div className="db-msg-row">
            <div className="db-msg-avatar ai-av">
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                <path d="M8 2l1.2 2.8L12 5.5l-2.2 2.1.6 3L8 9.2 5.6 10.6l.6-3L4 5.5l2.8-.7z" fill="#9B72CF" />
              </svg>
            </div>
            <div className="db-bubble ai" style={{ padding: 0 }}>
              <div className="db-typing">
                <div className="db-tdot" />
                <div className="db-tdot" />
                <div className="db-tdot" />
              </div>
            </div>
          </div>
        )}
      </div>
      )}

      <div className="db-input-bar">
        {openEmailResult && (
          <div className="db-reading-banner">
            <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden>
              <rect x="1" y="1" width="10" height="10" rx="2" stroke="currentColor" strokeWidth="1.4"/>
              <line x1="3" y1="4" x2="9" y2="4" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
              <line x1="3" y1="6.5" x2="9" y2="6.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
              <line x1="3" y1="9" x2="6" y2="9" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
            </svg>
            <span>Asking about: <strong>{openEmailResult.subject}</strong></span>
            <button type="button" className="db-reading-banner-close" onClick={() => setOpenEmailId(null)} aria-label="Stop reading this email">×</button>
          </div>
        )}
        <div className="db-input-wrap">
          <input
            ref={inputRef}
            type="text"
            placeholder={
              openEmailResult
                ? `Ask about "${openEmailResult.subject.slice(0, 40)}…"`
                : canSearch
                ? "Ask me anything about your emails..."
                : "Connect Gmail to search your mail..."
            }
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") sendMessage();
            }}
            disabled={!canSearch}
          />
          <button className="db-send-btn" type="button" onClick={() => sendMessage()} disabled={sendDisabled}>
            <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
              <path d="M13 7.5L2 2l2.5 5.5L2 13z" fill="white" />
            </svg>
          </button>
        </div>
        <div className="db-input-hint">answers come from your last 14 days of mail</div>
      </div>
    </>
  );
}
