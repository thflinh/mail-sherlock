import { useState } from "react";
import Postmark from "./Postmark";
import Sherlock from "./Sherlock";

function ago(d: Date): string {
  const sec = Math.floor((Date.now() - d.getTime()) / 1000);
  if (sec < 45) return "just now";
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} min ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  return d.toLocaleDateString();
}

/** The top of an envelope: the sender, the postmark of the last sync, and the user's stamp in the corner. */
export default function NavBar({ name, email, initials, view, onView, syncing, syncProblem, lastSyncedAt, onSync, onHome, onPanel, onHelp, onClearChat, onSignOut, onDeleteMyData }: {
  name: string;
  email: string | null;
  initials: string;
  view: "chat" | "today";
  onView: (view: "chat" | "today") => void;
  syncing: boolean;
  syncProblem: string | null; // "reconnect" if Google wants a new sign-in
  lastSyncedAt: Date | null;
  onSync: () => void;
  onHome: () => void;
  onPanel: () => void;
  onHelp: () => void;
  onClearChat: () => void;
  onSignOut: () => void;
  onDeleteMyData: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const reconnect = syncProblem === "reconnect";
  const label = reconnect ? "Reconnect" : syncing ? "Getting your mail" : syncProblem ? "Try again" : lastSyncedAt ? "Synced" : "Get my mail";
  const hint = reconnect ? "Google access expired. Click to sign in to Gmail again." : syncing ? "Getting new mail from Gmail" : syncProblem ? `Sync failed: ${syncProblem}` : lastSyncedAt ? `Last synced ${ago(lastSyncedAt)}. Click to check for new mail.` : "Get your mail from Gmail";
  const [clock, half] = lastSyncedAt?.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).split(/\s/) ?? [];
  const choose = (action: () => void) => () => { setMenuOpen(false); action(); };

  return (
    <nav className="db-nav">
      <button type="button" className="db-hamburger" onClick={onPanel} aria-label="Open panel">
        <svg width="20" height="20" viewBox="0 0 16 16" fill="none" aria-hidden>
          <path d="M2 4h12M2 8h12M2 12h7" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      </button>
      <button type="button" className="db-brand" onClick={onHome} aria-label="Mail Sherlock">
        <Sherlock busy={syncing} />
        <span>Mail <em>Sherlock</em></span>
      </button>
      <div className={`db-view-tabs ${view}`} role="group" aria-label="View">
        <button type="button" aria-pressed={view === "chat"} onClick={() => onView("chat")}>Chat</button>
        <button type="button" aria-pressed={view === "today"} onClick={() => onView("today")}>Today</button>
      </div>

      {email && (
        <button type="button" className={`db-sync${syncProblem ? " problem" : ""}`} onClick={reconnect ? () => (window.location.href = "/auth/login") : onSync}
          disabled={syncing} title={hint} aria-label={`${label}. ${hint}`}>
          {/* A new time is a new postmark, so it is stamped again. */}
          {!syncProblem && lastSyncedAt
            ? <Postmark key={lastSyncedAt.getTime()} lines={[lastSyncedAt.toLocaleDateString("en-US", { weekday: "short" }), clock, half]} />
            : <b>{syncProblem ? "!" : "↓"}</b>}
          <span>{label}</span>
          {!syncProblem && <i className={`db-waves${syncing ? " moving" : ""}`} />}
        </button>
      )}

      <div className="db-account" onKeyDown={(e) => e.key === "Escape" && setMenuOpen(false)}>
        <button type="button" onClick={() => setMenuOpen((o) => !o)} aria-label="Account menu" aria-expanded={menuOpen}>
          <span className="db-stamp"><b>{initials}</b></span>
          <span className="db-account-name">{name || email || "No account connected"}</span>
        </button>
        {menuOpen && (
          <div className="db-account-menu" onMouseLeave={() => setMenuOpen(false)}>
            <strong>{name || "Signed in"}</strong>
            <small>{email ?? "No account connected"}</small>
            <button type="button" onClick={choose(onHelp)}>How to use Mail Sherlock</button>
            <button type="button" onClick={choose(onClearChat)}>Clear chat</button>
            <button type="button" onClick={choose(onSignOut)}>Sign out</button>
            <button type="button" className="danger" onClick={choose(onDeleteMyData)}>Disconnect and delete my data</button>
          </div>
        )}
      </div>
    </nav>
  );
}
