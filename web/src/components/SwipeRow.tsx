import { useRef, useState, type PointerEvent, type ReactNode } from "react";
import { Tick } from "./Reply";

const SWIPE_STARTS = 12; // pixels. Less is a tap that wasn't quite still
const SWIPE_COUNTS = 90; // and from here on, letting go does it

/** What the user can do with a case, a task, or an event. */
export interface RowActions {
  name: string;
  isDone: boolean;
  onDone: () => void; // complete it, or open it again
  onDelete: () => void;
}

const Bin = () => <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.5 5.5h13M8 5.2V3.5h4v1.7M5.2 5.5l.7 11h8.2l.7-11M8.4 8.7v4.8M11.6 8.7v4.8" /></svg>;

/** The tickbox and the bin. They show while the mouse is over the row, or when the keyboard gets there. */
export function RowButtons({ name, isDone, onDone, onDelete }: RowActions) {
  return (
    <div className="db-row-buttons">
      <input type="checkbox" checked={isDone} onChange={onDone} aria-label={`Completed: ${name}`} title={isDone ? "Open again" : "Mark as completed"} />
      <button type="button" onClick={onDelete} aria-label={`Delete: ${name}`} title="Delete"><Bin /></button>
    </div>
  );
}

/** On a phone, the row follows the finger: right completes it, left deletes it. Up and down still scrolls, see `touch-action`
    in the CSS. Without `actions`, it doesn't move. */
export default function SwipeRow({ actions, children }: { actions: RowActions | null; children: ReactNode }) {
  const [by, setBy] = useState(0);
  const from = useRef<number | null>(null);

  function moved(e: PointerEvent): number {
    const x = e.clientX - from.current!;
    return Math.sign(x) * Math.max(Math.abs(x) - SWIPE_STARTS, 0);
  }

  function stop() {
    from.current = null;
    setBy(0);
  }

  function letGo(e: PointerEvent) {
    if (!e.isPrimary || from.current === null) return;
    const far = moved(e);
    if (far >= SWIPE_COUNTS) actions?.onDone();
    if (far <= -SWIPE_COUNTS) actions?.onDelete();
    stop();
  }

  return (
    <div
      className={`db-swipe${by ? " moving" : ""}`}
      onPointerDown={(e) => { if (actions && e.pointerType === "touch" && e.isPrimary) from.current = e.clientX; }}
      onPointerMove={(e) => { if (e.isPrimary && from.current !== null) setBy(moved(e)); }}
      onPointerUp={letGo}
      onPointerCancel={stop}
    >
      {by !== 0 && (
        <div className={`db-swipe-under ${by > 0 ? "complete" : "delete"}${Math.abs(by) >= SWIPE_COUNTS ? " far" : ""}`} aria-hidden="true">
          {by > 0 ? <><Tick />{actions?.isDone ? "Open again" : "Completed"}</> : <>Delete<Bin /></>}
        </div>
      )}
      <div className="db-swipe-card" style={{ translate: by ? `${by}px` : undefined }}>{children}</div>
    </div>
  );
}
