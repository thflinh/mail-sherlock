export type View = "chat" | "today" | "watching" | "settings"; // the settings open from the account menu

/** Chat, Today, Watching, and the calendar, as icons. */
export default function ViewButtons({ view, onView, calendarOpen, onCalendar }: {
  view: View;
  onView: (view: View) => void;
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
      <button type="button" onClick={onCalendar} aria-expanded={calendarOpen} aria-label="Calendar" title="Calendar">
        <svg viewBox="0 0 18 18" aria-hidden><path d="M4.5 3.5h9a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2V5.5a2 2 0 0 1 2-2zM2.5 7.2h13M6 2v2.8M12 2v2.8" /></svg>
      </button>
    </>
  );
}
