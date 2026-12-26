import { Fragment, useEffect, useState } from "react";
import { apiFetch } from "../api/http";
import { formatEmailDate } from "../dates";
import type { EmailBlock, EmailDetail } from "../types";
import { nameOf } from "./Reply";
import Sherlock from "./Sherlock";

const NARROWEST = 340;
const NORMAL = 440;
const ROOM_FOR_CHAT = 432; // the column of icons, and a chat that is still easy to use
const LONGEST_BUTTON = 40;

/** Builds React text, never HTML: anyone can send an email. The server only lets web, mail and phone links through. */
function Block({ block: { kind, number, parts } }: { block: EmailBlock }) {
  const content = parts.map((p, i) => {
    const text = p.bold ? <strong key={i}>{p.text}</strong> : <Fragment key={i}>{p.text}</Fragment>;
    return p.href ? <a key={i} href={p.href} target="_blank" rel="noopener noreferrer">{text}</a> : text;
  });
  if (kind === "heading") return <h3>{content}</h3>;
  if (kind === "item") return <p className="item"><i>{number ? `${number}.` : "•"}</i><span>{content}</span></p>;
  const isButton = parts.length === 1 && parts[0].href && parts[0].text.length <= LONGEST_BUTTON;
  return <p className={isButton ? "button" : undefined}>{content}</p>;
}

/** The open email, next to the chat. Its left edge can be dragged to make it wider. */
export default function EmailPanel({ emailId, onClose }: { emailId: string | null; onClose: () => void }) {
  const [email, setEmail] = useState<EmailDetail | null>(null);
  const [failed, setFailed] = useState(false);
  const [width, setWidth] = useState(NORMAL);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    setEmail(null);
    setFailed(false);
    if (!emailId) return;
    let isOpen = true; // the user can open another email before this one is here
    apiFetch(`/email/${emailId}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d: EmailDetail) => isOpen && setEmail(d))
      .catch(() => isOpen && setFailed(true));
    return () => {
      isOpen = false;
    };
  }, [emailId]);

  const widest = window.innerWidth - ROOM_FOR_CHAT;
  const resize = (to: number) => setWidth(Math.max(NARROWEST, Math.min(widest, to)));
  const isWide = width > NORMAL;

  const now = email?.blocks.filter((b) => !b.quote) ?? [];
  const earlier = email?.blocks.filter((b) => b.quote) ?? [];

  return (
    <aside className={`db-mail${emailId ? " open" : ""}${dragging ? " dragging" : ""}`} aria-label="Email" style={{ ["--width" as string]: `${width}px` }}>
      {emailId && (
        <div className="db-mail-paper">
          <div
            className="db-mail-edge"
            role="separator"
            aria-orientation="vertical"
            aria-label="Width of the email"
            aria-valuemin={NARROWEST}
            aria-valuemax={widest}
            aria-valuenow={width}
            tabIndex={0}
            title="Drag to make it wider"
            onPointerDown={(e) => {
              e.currentTarget.setPointerCapture(e.pointerId);
              setDragging(true);
            }}
            onPointerMove={(e) => dragging && resize(window.innerWidth - e.clientX)}
            onLostPointerCapture={() => setDragging(false)}
            onDoubleClick={() => resize(NORMAL)}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") resize(width + 40);
              if (e.key === "ArrowRight") resize(width - 40);
            }}
          />
          <div className="db-mail-tools">
            <button type="button" className="wider" onClick={() => resize(isWide ? NORMAL : widest)} aria-label={isWide ? "Make the email narrower" : "Make the email wider"} title={isWide ? "Narrower" : "Wider"}>
              <svg viewBox="0 0 18 18" aria-hidden><path d={isWide ? "M2.5 9h5M5 6l3 3-3 3M15.5 9h-5M13 6l-3 3 3 3" : "M7.5 9h-5M5 6 2 9l3 3M10.5 9h5M13 6l3 3-3 3"} /></svg>
            </button>
            <button type="button" onClick={onClose} aria-label="Close the email" title="Close">
              <svg viewBox="0 0 18 18" aria-hidden><path d="m4.5 4.5 9 9M13.5 4.5l-9 9" /></svg>
            </button>
          </div>

          {email ? (
            <>
              <header>
                <h2>{email.subject}</h2>
                <p><strong title={email.sender}>{nameOf(email.sender)}</strong> · {formatEmailDate(email.date)}</p>
                {email.attachments.length > 0 && (
                  <ul aria-label="Attached files">
                    {email.attachments.map((name, i) => (
                      <li key={i}>
                        <svg viewBox="0 0 18 18" aria-hidden><path d="m14.5 8.5-5.3 5.3a3.3 3.3 0 0 1-4.7-4.7l5.7-5.7a2.2 2.2 0 0 1 3.1 3.1l-5.6 5.6a1.1 1.1 0 0 1-1.6-1.6l5-5" /></svg>
                        {name}
                      </li>
                    ))}
                  </ul>
                )}
              </header>
              <div className="db-mail-body" key={email.id}>
                {email.blocks.length === 0 && <p>This email has no text, only pictures or files. Open it in Gmail to see them.</p>}
                {now.map((b, i) => <Block key={i} block={b} />)}
                {earlier.length > 0 && (
                  <details>
                    <summary>Earlier messages</summary>
                    {earlier.map((b, i) => <Block key={i} block={b} />)}
                  </details>
                )}
              </div>
            </>
          ) : failed ? (
            <p className="db-mail-wait">Sherlock couldn't open this email. It only keeps the last 14 days.</p>
          ) : (
            <div className="db-mail-wait" role="status"><Sherlock busy />Opening the email</div>
          )}
        </div>
      )}
    </aside>
  );
}
