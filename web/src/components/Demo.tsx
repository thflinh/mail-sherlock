import { useEffect, useState } from "react";
import { formatShortDate } from "../dates";
import { DEMO_MAIL, DEMOS } from "../demoMail";
import { useSeen } from "../useSeen";
import Reply, { nameOf } from "./Reply";

const TICK = 50; // ms: one word of the reply
const STEP_TICKS = 18; // how long a look-up is shown

/** The app's chat with a made-up mailbox. The replies are prepared and played like real ones, so nothing is sent anywhere. */
export default function Demo() {
  const [ref, seen] = useSeen<HTMLDivElement>();
  const [asked, setAsked] = useState(0);
  const [ticks, setTicks] = useState(0);
  const [openEmailId, setOpenEmailId] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState("");

  const { question, reply } = DEMOS[asked];
  const words = reply.content.match(/\S+\s*/g)!;
  const lookUps = reply.steps.length * STEP_TICKS;
  const end = lookUps + words.length;

  useEffect(() => {
    if (!seen) return;
    setStartedAt(new Date().toISOString());
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setTicks(end);
      return;
    }
    setTicks(0);
    const timer = setInterval(() => setTicks((t) => {
      if (t + 1 >= end) clearInterval(timer);
      return t + 1;
    }), TICK);
    return () => clearInterval(timer);
  }, [seen, asked]);

  function ask(i: number) {
    setAsked(i);
    setTicks(0);
    setOpenEmailId(null);
  }

  const writing = ticks < end;
  const email = Object.values(DEMO_MAIL).find((e) => e.id === openEmailId);

  return (
    <div className="ls-demo" ref={ref}>
      <div className="ls-demo-questions" role="group" aria-label="Questions to try">
        {DEMOS.map((d, i) => (
          <button key={d.question} type="button" aria-pressed={i === asked} onClick={() => ask(i)}>{d.question}</button>
        ))}
      </div>
      <div className="ls-demo-chat">
        {seen && (
          <div key={asked}>
            <p className="ls-bubble">{question}</p>
            <Reply writing={writing} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId} message={{
              ...reply, id: "demo", role: "ai", at: startedAt, live: true,
              steps: reply.steps.slice(0, Math.floor(ticks / STEP_TICKS) + 1),
              content: words.slice(0, Math.max(0, ticks - lookUps)).join(""),
            }} />
          </div>
        )}
        {email && (
          <aside className="ls-demo-email" aria-label="The email">
            <button type="button" className="db-reading-close" onClick={() => setOpenEmailId(null)} aria-label="Close the email">×</button>
            <strong>{email.subject}</strong>
            <small>{nameOf(email.from)} · {formatShortDate(email.date)}</small>
            <p>{email.text}</p>
          </aside>
        )}
      </div>
    </div>
  );
}
