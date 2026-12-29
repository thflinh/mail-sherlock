import { useState, type ReactNode } from "react";
import { saveInGmail, type DraftProblem } from "../api/drafts";
import type { DraftItem, Saved } from "../prepared";
import { Tick } from "./Reply";

const PROBLEMS: Record<DraftProblem, ReactNode> = {
  permission: <>Google has to allow this first. Its permission is called “Manage drafts and send emails”. Sherlock only saves drafts with it, and never sends. <a href="/auth/login?drafts=1">Allow drafts</a></>,
  reconnect: <>The app can't open your Gmail anymore. <a href="/auth/login?drafts=1">Sign in again</a></>,
  gone: "This email isn't in your Gmail anymore. You can still copy the text.",
  gmail: "Couldn't save it in Gmail. Please try again.",
};

/** A reply that Sherlock wrote. The user saves it as a draft in Gmail, or copies it, and sends it there: this app never sends
    anything. It is React text, never HTML, and nobody can edit it here. */
export default function Draft({ item, saved }: { item: Pick<DraftItem, "id" | "account" | "email_id" | "to" | "text" | "in_gmail">; saved: Saved }) {
  const [copied, setCopied] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<ReactNode>(null);

  async function copyText() {
    setProblem(null);
    try {
      await navigator.clipboard.writeText(item.text);
      setCopied(true);
      setTimeout(() => setCopied(false), 3000);
    } catch {
      setProblem("Couldn't copy it. Please select the text and copy it yourself.");
    }
  }

  async function save() {
    setSaving(true);
    setProblem(null);
    const wrong = await saveInGmail(item).catch((): DraftProblem => "gmail");
    if (wrong) setProblem(PROBLEMS[wrong]);
    else saved.addInGmail(item.id);
    setSaving(false);
  }

  return (
    <section className="db-slip" aria-label={`Draft to ${item.to}`}>
      <p className="to">To {item.to}</p>
      <div className="db-slip-email">
        <p className="text">{item.text}</p>
        <button type="button" className="copy" aria-label={copied ? "Copied" : "Copy the text"} title={copied ? "Copied" : "Copy"} onClick={copyText}>
          {copied ? <Tick /> : <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="7" y="7" width="9.5" height="9.5" rx="2.2" /><path d="M13 4.6A1.9 1.9 0 0 0 11.2 3.5H5.5a2 2 0 0 0-2 2v5.7A1.9 1.9 0 0 0 4.6 13" /></svg>}
        </button>
      </div>
      <div className="db-slip-buttons">
        {item.in_gmail || saved.inGmail.includes(item.id)
          ? <span className="state"><Tick />Draft in Gmail</span>
          : <button type="button" className="main" disabled={saving} onClick={save}>{saving ? "Saving" : "Create draft in Gmail"}</button>}
      </div>
      {problem && <p className={problem === PROBLEMS.permission ? "ask" : "problem"} role="alert">{problem}</p>}
      {saved.openStyle && <button type="button" className="style" onClick={saved.openStyle}>Make drafts sound like me</button>}
    </section>
  );
}
