import { useState } from "react";
import type { DraftItem } from "../prepared";
import { nameOf, Tick } from "./Reply";

type Props = { item: DraftItem; openStyle: (() => void) | null; openEmailId: string | null; setOpenEmailId: (id: string | null) => void };

/** A reply that Sherlock wrote. The user copies it and sends it in Gmail: this app can't send anything. It is React text, never
    HTML, and nobody can edit it here. */
export default function Draft({ item, openStyle, openEmailId, setOpenEmailId }: Props) {
  const [copy, setCopy] = useState<"" | "copied" | "failed">("");

  async function copyText() {
    try {
      await navigator.clipboard.writeText(item.text);
      setCopy("copied");
      setTimeout(() => setCopy(""), 3000);
    } catch {
      setCopy("failed");
    }
  }

  const gmail = `https://mail.google.com/mail/?authuser=${encodeURIComponent(item.account)}#all/${encodeURIComponent(item.thread_id)}`;
  return (
    <section className="db-slip" aria-label={`Draft to ${item.to}`}>
      <p className="to">To {item.to}</p>
      <p className="text">{item.text}</p>
      <div className="db-slip-buttons">
        <button type="button" className="main" aria-live="polite" onClick={copyText}>{copy === "copied" ? <><Tick />Copied</> : "Copy"}</button>
        <a href={gmail} target="_blank" rel="noopener noreferrer">Open in Gmail ↗</a>
        {item.emails.map((e) => (
          <button key={e.id} type="button" aria-pressed={openEmailId === e.id} onClick={() => setOpenEmailId(openEmailId === e.id ? null : e.id)}>
            {e.from ? `Email from ${nameOf(e.from)}` : "Your email"}
          </button>
        ))}
      </div>
      {copy === "failed" && <p className="problem" role="alert">Couldn't copy it. Please select the text and copy it yourself.</p>}
      {openStyle && <button type="button" className="style" onClick={openStyle}>Make drafts sound like me</button>}
    </section>
  );
}
