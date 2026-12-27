import { useState } from "react";
import { changeWatch, startWatch, type WatchProblem } from "../api/watches";
import { formatDay, toLocalDateStr } from "../dates";
import { askToNotify } from "../notify";
import { watchOf, type Saved, type WatchItem, type WatchMessage } from "../prepared";
import { Tick } from "./Reply";

const STATES = { found: "It came", stopped: "Stopped", over: "Ended after 30 days" };

/** What became of a watch, and the button that fits now. Under a message about it, `news` says how the email fits. */
export function WatchButtons({ item, news, saved, showState = true }: { item: WatchItem | WatchMessage; news?: WatchMessage["fit"]; saved: Saved; showState?: boolean }) {
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState("");
  const watch = watchOf(item, saved);

  async function change(save: () => Promise<WatchProblem>) {
    setSaving(true);
    setProblem("");
    const wrong = await save().catch(() => "failed" as const);
    if (wrong) setProblem(wrong === "limit" ? "You already have 10 of these running, and that is the most. Stop one under “Watching” first." : "Couldn't save that. Please try again.");
    await saved.reload();
    setSaving(false);
  }

  if (!saved.watches) return null;
  // Under a message, the state is only worth a word if the user has changed it since.
  const isNew = news === "clear" ? watch?.status === (watch?.every ? "running" : "found") : news === "over" ? watch?.status === "over" : news && watch?.status === "running";
  return (
    <>
      {!watch && "since" in item && (
        <button type="button" className="main" disabled={saving} onClick={() => { askToNotify(); change(() => startWatch(item)); }}>
          {saving ? "Saving" : item.every ? "Tell me every time" : "Tell me when it arrives"}
        </button>
      )}
      {!watch && !("since" in item) && <span className="state">No longer watching</span>}
      {watch && !isNew && showState && (
        <span className="state">{watch.status === "running" ? <><Tick />Watching until {formatDay(toLocalDateStr(new Date(watch.ends_at)), null)}</> : STATES[watch.status]}</span>
      )}
      {watch && (watch.status === "running"
        ? <button type="button" disabled={saving} onClick={() => change(() => changeWatch(watch.id, false))}>{!watch.every && isNew ? "That's it, stop watching" : "Stop watching"}</button>
        : <button type="button" disabled={saving} onClick={() => change(() => changeWatch(watch.id, true))}>{news === "clear" && watch.status === "found" ? "Not it, keep watching" : "Keep watching"}</button>)}
      {problem && <p className="problem" role="alert">{problem}</p>}
    </>
  );
}

/** An email the user expects: the button to start watching for it, or the running watch. The words are React text, never HTML. */
export default function WatchCard({ item, saved }: { item: WatchItem; saved: Saved }) {
  const watch = watchOf(item, saved);
  return (
    <section className={`db-slip watch${watch?.status === "running" ? " approved" : ""}`} aria-label={`Watch: ${item.what}`}>
      <div className="db-slip-top"><strong>{item.what}</strong></div>
      {!watch && item.kind === "watch" && <p>{item.every ? "I'll tell you here each time one arrives, for 30 days." : "I'll look for it in your new mail for up to 30 days, and tell you here."}</p>}
      {watch?.every && <p>Every time one arrives</p>}
      <div className="db-slip-buttons"><WatchButtons item={item} saved={saved} /></div>
    </section>
  );
}
