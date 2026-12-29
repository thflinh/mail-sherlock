export type View = "chat" | "today" | "watching" | "cases" | "settings"; // the settings open from the account menu

/** Chat, Today, Watching, Cases, and the calendar, as icons. */
export default function ViewButtons({ view, onView, caseQuestions, calendarOpen, onCalendar }: {
  view: View;
  onView: (view: View) => void;
  caseQuestions: number | null; // that Sherlock has about cases. Null if cases are off, and then they have no icon
  calendarOpen: boolean;
  onCalendar: () => void;
}) {
  return (
    <>
      <button type="button" onClick={() => onView("chat")} aria-pressed={view === "chat"} aria-label="Chat" title="Chat">
        <svg viewBox="0 0 18 18" aria-hidden><path d="M5 2.5h8A2.5 2.5 0 0 1 15.5 5v4.5A2.5 2.5 0 0 1 13 12H8.5L5 15v-3A2.5 2.5 0 0 1 2.5 9.5V5A2.5 2.5 0 0 1 5 2.5z" /></svg>
      </button>
      <button type="button" onClick={() => onView("today")} aria-pressed={view === "today"} aria-label="Today" title="Today">
        <svg viewBox="0 0 18 18" aria-hidden><path d="m2 4.8 1.6 1.6L6.4 3.2M9.5 5H16M2 12.3l1.6 1.6 2.8-3.2M9.5 12.5H16" /></svg>
      </button>
      <button type="button" onClick={() => onView("watching")} aria-pressed={view === "watching"} aria-label="Watching" title="Watching">
        <svg viewBox="0 0 18 18" aria-hidden><path d="M1.8 9C3.6 5.8 6.1 4.2 9 4.2s5.4 1.6 7.2 4.8c-1.8 3.2-4.3 4.8-7.2 4.8S3.6 12.2 1.8 9zM9 6.8a2.2 2.2 0 1 1 0 4.4 2.2 2.2 0 0 1 0-4.4z" /></svg>
      </button>
      {caseQuestions !== null && (
        <button type="button" className="cases" onClick={() => onView("cases")} aria-pressed={view === "cases"} title="Cases"
          aria-label={caseQuestions ? `Cases, ${caseQuestions} ${caseQuestions === 1 ? "question" : "questions"}` : "Cases"}>
          <svg viewBox="0 0 18 18" aria-hidden><path d="M4 5.5h10a2 2 0 0 1 2 2v5.5a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7.5a2 2 0 0 1 2-2zM6.5 5.5V4.3A1.3 1.3 0 0 1 7.8 3h2.4a1.3 1.3 0 0 1 1.3 1.3v1.2M2 9.5h14" /></svg>
          {caseQuestions > 0 && <b>{caseQuestions}</b>}
        </button>
      )}
      <button type="button" onClick={onCalendar} aria-expanded={calendarOpen} aria-label="Calendar" title="Calendar">
        <svg viewBox="0 0 18 18" aria-hidden><path d="M4.5 3.5h9a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2V5.5a2 2 0 0 1 2-2zM2.5 7.2h13M6 2v2.8M12 2v2.8" /></svg>
      </button>
    </>
  );
}
