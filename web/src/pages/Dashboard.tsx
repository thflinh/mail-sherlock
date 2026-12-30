import { useState, useEffect, useRef } from "react";
import "./Dashboard.css";
import { deleteEvent, getEvents, setEventDone, type CalendarEvent, type NewEvent } from "../api/events";
import { deleteMyData, SIGNED_IN_AS_KEY, signOut } from "../api/auth";
import { apiFetch, leaveDashboard } from "../api/http";
import { getTasks } from "../api/tasks";
import { getWatches, type Watch } from "../api/watches";
import CasesPanel from "../components/CasesPanel";
import ChatPanel from "../components/ChatPanel";
import EmailPanel from "../components/EmailPanel";
import EventForm from "../components/EventForm";
import Guide, { HIDE_GUIDE_KEY } from "../components/Guide";
import NavBar from "../components/NavBar";
import SettingsPanel, { type Settings } from "../components/SettingsPanel";
import SwipeRow, { RowButtons } from "../components/SwipeRow";
import TodayPanel from "../components/TodayPanel";
import ViewButtons, { type View } from "../components/ViewButtons";
import WatchPanel from "../components/WatchPanel";
import { parseLocalDate } from "../dates";
import { notify, type WatchNews } from "../notify";
import type { Saved } from "../prepared";
import { initials, useChat } from "../useChat";

const WEEKDAY_LABELS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];

function isSameDay(a: Date, b: Date) {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

export default function Dashboard() {
// openEmailId: email currently open in the in-app reader panel
  const [openEmailId, setOpenEmailId] = useState<string | null>(null);

  const [gmailEmail, setGmailEmail] = useState<string | null>(null);
  const [gmailName, setGmailName] = useState(""); // stays empty until an email the user sent is synced
  const signedInAsRef = useRef<string | null>(null);
  const [emailCount, setEmailCount] = useState(0);
  const [statusLoaded, setStatusLoaded] = useState(false);
  // Syncs run on the server: after signing in, every 10 minutes, and from the button. /status reports them.
  const [syncing, setSyncing] = useState(false);
  const [mailSince, setMailSince] = useState<string | null>(null); // during a long sync: older mail isn't all there yet
  const [tasksReady, setTasksReady] = useState(false); // and what the last days ask of the user is already found
  const [syncProblem, setSyncProblem] = useState<string | null>(null);
  const [syncFailed, setSyncFailed] = useState(0);
  const [lastSyncedAt, setLastSyncedAt] = useState<Date | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [mainView, setMainView] = useState<View>("chat");
  const [showStyle, setShowStyle] = useState(false); // the settings open at the writing style
  const [openCase, setOpenCase] = useState<string | null>(null); // the Cases view opens at this one
  const [caseQuestions, setCaseQuestions] = useState(0);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [calendarMonth, setCalendarMonth] = useState(new Date());
  const [selectedDate, setSelectedDate] = useState<Date | null>(null);
  const [calendarEvents, setCalendarEvents] = useState<CalendarEvent[] | null>(null); // null until the first answer from the server
  const [calendarLoading, setCalendarLoading] = useState(false);
  const [calendarError, setCalendarError] = useState<string | null>(null);
  const [taskStates, setTaskStates] = useState<Saved["tasks"]>(null);
  const [watches, setWatches] = useState<Watch[] | null>(null);
  const [watchesFailed, setWatchesFailed] = useState(false);
  const [isWatching, setIsWatching] = useState(false); // the server says that one is running, maybe from another device
  const newsAtRef = useRef<string | null | undefined>(undefined); // of the last message about a watch. Undefined until the first answer
  const [query, setQuery] = useState("");
  const [jumpTo, setJumpTo] = useState<string | null>(null); // a message, after a click on the notification about it
  const [showAddEventModal, setShowAddEventModal] = useState(false);
  const [proposedEvent, setProposedEvent] = useState<NewEvent | null>(null); // open in the form, from the chat
  const [inGmail, setInGmail] = useState<string[]>([]); // drafts from the chat
  const [showGuide, setShowGuide] = useState(() => localStorage.getItem(HIDE_GUIDE_KEY) !== "1");

  function openView(view: View, style = false, caseId: string | null = null) {
    setMainView(view);
    setShowStyle(style);
    setOpenCase(caseId);
    setCalendarOpen(false);
    if (view === "settings") loadStatus(); // they can have changed on another device
  }

  function applyStatusPayload(d: {
    accounts?: string[];
    gmailAuthEmail?: string | null;
    name?: string;
    emailCount?: number;
    syncing?: boolean;
    mailSince: string | null;
    tasksReady: boolean;
    lastSyncedAt?: number | null;
    syncFailed?: number;
    syncProblem?: string | null;
    tasksOn: boolean;
    dailyMessage: Settings["daily"];
    styleNote: string;
    watching: boolean;
    watchNews: WatchNews | null;
    casesOn: boolean;
    caseQuestions: number;
    googleCalendar: Settings["google"];
  }) {
    const primary = d.gmailAuthEmail ?? (Array.isArray(d.accounts) ? d.accounts[0] : null) ?? null;
    // Signed out, or signed in as someone else, since this tab loaded. It must not keep showing the
    // old user's chat, or save it to the new user's.
    if (!primary || (signedInAsRef.current && signedInAsRef.current !== primary)) {
      leaveDashboard();
      return false;
    }
    // The app opens on the chat, where the daily message is. Without one, the Today view says what is due.
    if (!signedInAsRef.current && d.tasksOn && !d.dailyMessage.on) setMainView("today");
    signedInAsRef.current = primary;
    localStorage.setItem(SIGNED_IN_AS_KEY, primary);
    setGmailEmail(primary);
    setGmailName(d.name ?? "");
    setEmailCount(d.emailCount ?? 0);
    setSyncing(d.syncing ?? false);
    setMailSince(d.mailSince);
    setTasksReady(d.tasksReady);
    setLastSyncedAt(d.lastSyncedAt ? new Date(d.lastSyncedAt * 1000) : null);
    setSyncFailed(d.syncFailed ?? 0);
    setSyncProblem(d.syncProblem ?? null);
    setSettings({ tasksOn: d.tasksOn, daily: d.dailyMessage, styleNote: d.styleNote, casesOn: d.casesOn, google: d.googleCalendar });
    setCaseQuestions(d.caseQuestions);
    setIsWatching(d.watching);
    const newsAt = d.watchNews?.at ?? null;
    if (d.watchNews && newsAtRef.current !== undefined && newsAtRef.current !== newsAt) {
      const { id } = d.watchNews;
      chat.refreshMessages();
      loadWatches();
      notify(d.watchNews, () => { openView("chat"); setJumpTo(id); });
    }
    newsAtRef.current = newsAt;
    return true;
  }

  /** False if this tab is closing, because someone else is signed in now. */
  function loadStatus(): Promise<boolean> {
    return fetch("/status", { cache: "no-store" })
      .then((r) => (r.ok ? r.json().then(applyStatusPayload) : true))
      .catch(() => true);
  }

  async function loadStatusAndChat() {
    if (!(await loadStatus())) return;
    setStatusLoaded(true);
    chat.refresh();
  }

  useEffect(() => {
    loadStatusAndChat();
  }, []);

  // Emails are saved as they arrive, so the count grows until the sync is done.
  useEffect(() => {
    if (!syncing) return;
    const timer = setInterval(loadStatus, 2000);
    return () => {
      clearInterval(timer);
      chat.refresh(); // the daily message can be waiting for this sync
    };
  }, [syncing]);

  // In a long sync, the daily message only waits for the last days.
  useEffect(() => {
    if (tasksReady) chat.refresh();
  }, [tasksReady]);

  useEffect(() => {
    function onVisibility() {
      if (document.visibilityState === "visible") loadStatusAndChat();
    }
    // Fires when another tab changes who is signed in, even if this one stays visible.
    function onStorage(e: StorageEvent) {
      if (e.key === SIGNED_IN_AS_KEY && e.newValue !== signedInAsRef.current) leaveDashboard();
    }
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("storage", onStorage);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  async function loadCalendarEvents() {
    setCalendarLoading(true);
    setCalendarError(null);
    try {
      const events = await getEvents();
      setCalendarEvents(events);
    } catch (err) {
      setCalendarError(err instanceof Error ? err.message : "Failed to load events.");
      setCalendarEvents((known) => known ?? []);
    } finally {
      setCalendarLoading(false);
    }
  }

  useEffect(() => {
    loadCalendarEvents();
  }, []);

  async function loadTaskStates() {
    try {
      const { tasks, closed } = await getTasks();
      setTaskStates(Object.fromEntries([...tasks.map((t) => [t.id, "open"]), ...closed.map((t) => [t.id, t.status])]));
    } catch {
      // What the page knows can still be right.
    }
  }

  async function loadWatches() {
    try {
      setWatches(await getWatches());
      setWatchesFailed(false);
    } catch {
      setWatchesFailed(true); // what the page knows can still be right
    }
  }

  const primaryEmail = gmailEmail;
  const saved: Saved = {
    events: calendarEvents,
    tasks: taskStates,
    watches,
    google: settings?.google ?? "off",
    reload: () => Promise.all([loadTaskStates(), loadCalendarEvents(), loadWatches()]),
    openForm: setProposedEvent,
    inGmail,
    addInGmail: (id) => setInGmail((ids) => [...ids, id]),
    openStyle: settings && !settings.styleNote ? () => openView("settings", true) : null,
  };
  const chat = useChat({ setGmailEmail, openEmailId, showChat: () => setMainView("chat"), onSyncStarted: () => setSyncing(true), saved });

  // The proposals in the chat and the Watching view show how things are now. That can change in the Today view, on another device, and in a sync.
  const hasProposals = chat.messages.some((m) => m.watch || m.prepared?.some((p) => p.kind !== "draft"));
  const showsSaved = mainView === "watching" || (mainView === "chat" && hasProposals && !chat.typing);
  useEffect(() => {
    if (!showsSaved) return;
    const reload = () => { if (document.visibilityState === "visible") saved.reload(); };
    reload();
    document.addEventListener("visibilitychange", reload);
    return () => document.removeEventListener("visibilitychange", reload);
  }, [showsSaved, mainView, lastSyncedAt?.getTime()]);

  // While Sherlock is watching for an email or follows applications, the page asks about once a minute if something has come, also in the background.
  const casesOn = !!settings?.casesOn;
  const watching = isWatching || casesOn || !!watches?.some((w) => w.status === "running");
  useEffect(() => {
    if (!watching) return;
    const timer = setInterval(loadStatus, 60_000);
    return () => clearInterval(timer);
  }, [watching]);

  // A sync can have written a message about a case.
  useEffect(() => {
    if (casesOn) chat.refreshMessages();
  }, [casesOn, lastSyncedAt?.getTime()]);

  useEffect(() => {
    const message = jumpTo && mainView === "chat" && document.getElementById(jumpTo);
    if (!message) return;
    message.scrollIntoView({ block: "start" });
    setJumpTo(null);
  }, [jumpTo, mainView, chat.messages]);

  // If the daily message was turned on in the settings, today's is there when the user goes back to the chat.
  useEffect(() => {
    if (mainView !== "settings") return;
    return () => chat.refresh();
  }, [mainView]);

  // Close reader with Escape key
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && openEmailId) setOpenEmailId(null);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [openEmailId]);

  async function handleSync() {
    setSyncProblem(null);
    try {
      const res = await apiFetch("/emails/sync", { method: "POST" });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail ?? `Server error ${res.status}`);
      }
      setSyncing(true);
    } catch (err) {
      setSyncProblem(err instanceof Error ? err.message : "Sync failed.");
    }
  }

  async function handleSignOut() {
    await signOut().catch(() => window.alert("Couldn't sign you out. Check your connection and try again."));
  }

  async function handleClearChat() {
    if (!window.confirm("Delete all messages in this chat, on all your devices?\n\nYour emails, tasks, and cases stay, and Sherlock goes on watching for the emails you're waiting for. This can't be undone.")) return;
    await chat.clearChat().then(() => openView("chat"), () => window.alert("Couldn't clear the chat. Please try again."));
  }

  async function handleDeleteMyData() {
    const question =
      `Disconnect Gmail and delete everything stored for ${primaryEmail}?\n\n` +
      "This deletes your synced emails, tasks, cases, chat, calendar events, style note, and the emails you're waiting for from Mail Sherlock, and signs you out everywhere. " +
      "Your emails in Gmail and your events in Google Calendar are not affected. This can't be undone.";
    if (!window.confirm(question)) return;
    await deleteMyData().catch(() => window.alert("Couldn't delete all of your data. Please try again."));
  }

  async function handleEventDone({ id, done }: CalendarEvent) {
    try {
      await setEventDone(id, !done);
      setCalendarEvents((all) => all && all.map((e) => (e.id === id ? { ...e, done: !done } : e)));
      setCalendarError(null);
    } catch {
      setCalendarError("Couldn't save that. Please try again.");
    }
  }

  async function handleDeleteEvent({ id, title, google_id }: CalendarEvent) {
    if (!window.confirm(`Delete the event “${title}”${google_id && saved.google === "on" ? ", here and in Google Calendar" : ""}?\n\nThis can't be undone.`)) return;
    try {
      await deleteEvent(id);
      await loadCalendarEvents();
    } catch {
      setCalendarError("Couldn't delete that. Please try again.");
    }
  }

  const userInitials = primaryEmail ? initials(gmailName || primaryEmail) : "?";
  const firstName = gmailName.split(" ")[0] || (primaryEmail ? primaryEmail.split("@")[0].split(".")[0] : "there");

  const canSearch = statusLoaded && !!primaryEmail;
  const parsedCalendarEvents = (calendarEvents ?? [])
    .map((e) => ({ ...e, dateObj: parseLocalDate(e.date) }))
    .filter((e) => !isNaN(e.dateObj.getTime()));
  const monthStart = new Date(calendarMonth.getFullYear(), calendarMonth.getMonth(), 1);
  const calendarStart = new Date(monthStart);
  calendarStart.setDate(calendarStart.getDate() - calendarStart.getDay());
  const calendarCells = Array.from({ length: 42 }, (_, idx) => {
    const d = new Date(calendarStart);
    d.setDate(calendarStart.getDate() + idx);
    return d;
  });
  const visibleEvents = selectedDate
    ? parsedCalendarEvents.filter((e) => isSameDay(e.dateObj, selectedDate))
    : parsedCalendarEvents
        .filter((e) => e.dateObj.getTime() >= new Date(new Date().setHours(0, 0, 0, 0)).getTime())
        .sort((a, b) => a.dateObj.getTime() - b.dateObj.getTime())
        .slice(0, 6);

  // A phone has them in the top bar, a wider screen in the column on the left.
  const viewButtons = <ViewButtons view={mainView} onView={openView} caseQuestions={casesOn ? caseQuestions : null} calendarOpen={calendarOpen} onCalendar={() => setCalendarOpen(!calendarOpen)} />;

  return (
    <div className="db">
      <NavBar name={gmailName} email={primaryEmail} initials={userInitials} viewButtons={viewButtons} syncing={syncing} syncProblem={syncProblem} lastSyncedAt={lastSyncedAt}
        onSync={handleSync} onHome={() => openView("chat")}
        onHelp={() => setShowGuide(true)}
        onSettings={() => openView("settings")} onSignOut={handleSignOut} />

      <div className="db-layout">
        <aside className="db-sidebar" onKeyDown={(e) => e.key === "Escape" && setCalendarOpen(false)}>
          <div className="db-sidebar-tabrail">{viewButtons}</div>
          {calendarOpen && (
            <>
              <div className="db-calendar-backdrop" onClick={() => setCalendarOpen(false)} />
              <div className="db-calendar" role="dialog" aria-label="Calendar">
                <div className="db-calendar-bubble">
                  <div className="db-side-cal-head">
                    <button type="button" onClick={() => setCalendarMonth(new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() - 1, 1))} aria-label="Previous month" title="Previous month">
                      <svg viewBox="0 0 18 18" aria-hidden><path d="M11 4 6 9l5 5" /></svg>
                    </button>
                    <span>{calendarMonth.toLocaleDateString([], { month: "long", year: "numeric" })}</span>
                    <button type="button" onClick={() => setCalendarMonth(new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() + 1, 1))} aria-label="Next month" title="Next month">
                      <svg viewBox="0 0 18 18" aria-hidden><path d="m7 4 5 5-5 5" /></svg>
                    </button>
                  </div>
                  <div className="db-side-cal-grid">
                    {WEEKDAY_LABELS.map((d) => (
                      <div key={d} className="db-side-cal-dow">
                        {d}
                      </div>
                    ))}
                    {calendarCells.map((d) => {
                      const inMonth = d.getMonth() === calendarMonth.getMonth();
                      const hasEvent = parsedCalendarEvents.some((e) => isSameDay(e.dateObj, d));
                      const isSelected = selectedDate ? isSameDay(selectedDate, d) : false;
                      const isToday = isSameDay(new Date(), d);
                      return (
                        <button
                          key={d.toISOString()}
                          type="button"
                          className={`db-side-cal-day${inMonth ? "" : " out"}${isSelected ? " sel" : ""}${isToday ? " today" : ""}`}
                          onClick={() => setSelectedDate(isSelected ? null : d)}
                        >
                          <span>{d.getDate()}</span>
                          {hasEvent && <em />}
                        </button>
                      );
                    })}
                  </div>
                  <div className="db-side-events">
                    {calendarLoading && <div className="db-side-empty">Loading events...</div>}
                    {calendarError && <div className="db-side-empty">{calendarError}</div>}
                    {visibleEvents.length === 0 && <div className="db-side-empty">No events</div>}
                    {visibleEvents.length > 0 && <p className="db-swipe-hint">Swipe right when it's completed, or left to delete it.</p>}
                    {visibleEvents.map((e) => {
                      const actions = { name: e.title, isDone: !!e.done, onDone: () => handleEventDone(e), onDelete: () => handleDeleteEvent(e) };
                      return (
                        <SwipeRow key={e.id} actions={actions}>
                          <div className={`db-side-event${e.done ? " done" : ""}`}>
                            <button
                              type="button"
                              className="db-side-event-open"
                              disabled={!e.source_email_id}
                              title={e.source_email_id && "Open the email"}
                              onClick={() => { setOpenEmailId(e.source_email_id!); setCalendarOpen(false); }}
                            >
                              <strong>{e.title}</strong>
                              {e.description && <small className="notes">{e.description}</small>}
                              <small>{[e.dateObj.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" }), e.time, e.source_email_id && "from an email", e.google_id && "also in Google"].filter(Boolean).join(" · ")}</small>
                            </button>
                            <RowButtons {...actions} />
                          </div>
                        </SwipeRow>
                      );
                    })}
                  </div>
                  <button type="button" className="db-side-add-event" onClick={() => setShowAddEventModal(true)}>
                    <svg viewBox="0 0 18 18" aria-hidden><path d="M9 3.5v11M3.5 9h11" /></svg>
                    Add event
                  </button>
                  {settings?.google === "off" && <button type="button" className="db-side-google" onClick={() => openView("settings")}>Connect Google Calendar</button>}
                </div>
              </div>
            </>
          )}
        </aside>

        <main className="db-main">
          {mainView === "today" && (
            <TodayPanel syncing={syncing} lastSyncedAt={lastSyncedAt?.getTime()} events={calendarEvents ?? []} google={saved.google} onEventSaved={loadCalendarEvents}
              onTurnOn={handleSync} onOpenEmail={setOpenEmailId} onOpenCase={(id) => openView("cases", false, id)} />
          )}
          {mainView === "watching" && (
            <WatchPanel saved={saved} failed={watchesFailed} openEmailId={openEmailId} onOpenEmail={setOpenEmailId}
              onExample={(question) => { setQuery(question); document.getElementById("db-question")?.focus(); }} />
          )}
          {mainView === "cases" && (
            <CasesPanel syncing={syncing} lastSyncedAt={lastSyncedAt?.getTime()} saved={saved} account={primaryEmail} openCase={openCase}
              openEmailId={openEmailId} onOpenEmail={setOpenEmailId} onAnswered={loadStatus} />
          )}
          {mainView === "settings" && (
            <SettingsPanel settings={settings} reload={loadStatus} showStyle={showStyle} onOpenToday={() => openView("today")} onOpenCases={() => openView("cases")} onCasesOn={handleSync}
              onClearChat={handleClearChat} onDeleteMyData={handleDeleteMyData} />
          )}
          <ChatPanel chat={chat} query={query} setQuery={setQuery} showMessages={mainView === "chat"} onSettings={() => openView("settings")} onOpenToday={() => openView("today")} onOpenCase={(id) => openView("cases", false, id)} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId}
            canSearch={canSearch} casesOn={casesOn} tasksOn={!!settings?.tasksOn} name={firstName} emailCount={emailCount}
            syncing={syncing} mailSince={mailSince ? new Date(mailSince) : null} notDownloaded={syncing ? 0 : syncFailed} saved={saved} />
        </main>

        <EmailPanel emailId={openEmailId} onClose={() => setOpenEmailId(null)} />
      </div>

      {showGuide && (
        <Guide initials={userInitials} emailCount={emailCount} syncing={syncing} syncProblem={syncProblem} lastSyncedAt={lastSyncedAt}
          onSync={handleSync} onClose={() => setShowGuide(false)} />
      )}

      {showAddEventModal && (
        <EventForm day={selectedDate ?? new Date()} onAdded={loadCalendarEvents} onClose={() => setShowAddEventModal(false)} />
      )}
      {proposedEvent && (
        <EventForm day={new Date()} proposal={proposedEvent} onAdded={loadCalendarEvents} onClose={() => setProposedEvent(null)} />
      )}

    </div>
  );
}
