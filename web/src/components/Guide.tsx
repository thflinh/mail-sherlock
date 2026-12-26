import { useState } from "react";
import { TasksPicture } from "./Pictures";
import Postmark from "./Postmark";
import Sherlock from "./Sherlock";

export const HIDE_GUIDE_KEY = "mailSherlockHideOnboard";

/** The short guide in the app. `sync` says how the first download of the mail is going. */
export default function Guide({ initials, emailCount, syncing, syncProblem, lastSyncedAt, onSync, onClose }: {
  initials: string;
  emailCount: number;
  syncing: boolean;
  syncProblem: string | null; // "reconnect" if Google wants a new sign-in
  lastSyncedAt: Date | null;
  onSync: () => void;
  onClose: () => void;
}) {
  const [step, setStep] = useState(0);
  const [hide, setHide] = useState(false);

  function close() {
    if (hide) localStorage.setItem(HIDE_GUIDE_KEY, "1");
    onClose();
  }

  const emails = `${emailCount.toLocaleString()} email${emailCount === 1 ? "" : "s"}`;
  const [clock, half] = (lastSyncedAt ?? new Date()).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).split(/\s/);
  const STEPS = [
    {
      title: "Your mail comes in by itself",
      text: "Sherlock gets your last 14 days of mail, the newest first. You can start asking right away. After that, it checks for new mail every 10 minutes.",
      picture: (
        <div className="db-guide-sync" role="status">
          <Postmark lines={[(lastSyncedAt ?? new Date()).toLocaleDateString("en-US", { weekday: "short" }), clock, half]} />
          {syncing ? <strong>{emailCount ? `${emails} so far` : "Getting your mail"}</strong>
            : syncProblem === "reconnect" ? <a href="/auth/login">Reconnect Gmail</a>
            : syncProblem ? <button type="button" onClick={onSync}>Sync failed. Try again</button>
            : emailCount || lastSyncedAt ? <strong>{emails} are here</strong>
            : <button type="button" onClick={onSync}>Get my mail</button>}
          <i className={`db-waves${syncing ? " moving" : ""}`} />
        </div>
      ),
    },
    {
      title: "Ask in your own words",
      text: "Sherlock looks for what you mean, not for the exact words. A button below the answer opens its email, so you can check it.",
      picture: (
        <div className="db-guide-ask">
          <p className="ls-bubble">What did I miss yesterday?</p>
          <p className="ls-bubble">When is my next appointment?</p>
          <Sherlock busy />
        </div>
      ),
    },
    {
      title: "Let Sherlock keep the list",
      text: "Open Today with the checklist icon and turn on task finding. You then see what you have to do, by when, and who owes you a reply.",
      picture: <TasksPicture rows={1} />,
    },
    {
      title: "It's your mail",
      text: "Your stamp in the top right corner opens the account menu. You can sign out there. In the settings, you can clear the chat or delete everything we store about you.",
      picture: <span className="db-stamp"><b>{initials}</b></span>,
    },
  ];
  const { title, text, picture } = STEPS[step];
  const isLast = step === STEPS.length - 1;

  return (
    <div className="db-guide-overlay" onClick={close} onKeyDown={(e) => e.key === "Escape" && close()}>
      <div className="db-guide" role="dialog" aria-modal="true" aria-labelledby="guide-title" onClick={(e) => e.stopPropagation()}>
        <button type="button" className="db-guide-close" onClick={close} aria-label="Close">×</button>
        <div className="db-guide-picture" key={step}>{picture}</div>
        <div className="db-guide-text">
          <h2 id="guide-title">{title}</h2>
          <p>{text}</p>
          <div className="db-guide-steps">
            {STEPS.map((s, i) => (
              <button key={s.title} type="button" aria-label={`Step ${i + 1}: ${s.title}`} aria-current={i === step ? "step" : undefined} onClick={() => setStep(i)} />
            ))}
            {step > 0 && <button type="button" className="back" onClick={() => setStep(step - 1)}>Back</button>}
            <button type="button" className="next" autoFocus onClick={() => (isLast ? close() : setStep(step + 1))}>{isLast ? "Start" : "Next"}</button>
          </div>
          <div className="db-guide-more">
            <label><input type="checkbox" checked={hide} onChange={(e) => setHide(e.target.checked)} />Don't show this again</label>
            <a href="#/help" target="_blank" rel="noreferrer">Read the full guide</a>
          </div>
        </div>
      </div>
    </div>
  );
}
