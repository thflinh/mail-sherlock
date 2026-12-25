import { useState, useEffect, useRef } from "react";
import "./Dashboard.css";
import iconUrl from "../assets/icon.png";
import type { EmailDetail } from "../types";
import { createEvent, deleteEvent, getEvents, type CalendarEvent } from "../api/events";
import { deleteMyData, SIGNED_IN_AS_KEY, signOut } from "../api/auth";
import { apiFetch, leaveDashboard } from "../api/http";
import ChatPanel from "../components/ChatPanel";
import TodayPanel from "../components/TodayPanel";
import { formatEmailDate, parseLocalDate, toLocalDateStr } from "../dates";
import { initials, useChat } from "../useChat";

type SidebarTab = "history" | "calendar";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1048576).toFixed(1)} MB`;
}

function greetingForHour(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 17) return "Good afternoon";
  return "Good evening";
}

function formatRelativeTime(d: Date): string {
  const sec = Math.floor((Date.now() - d.getTime()) / 1000);
  if (sec < 45) return "just now";
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} min ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  return d.toLocaleDateString();
}

const WEEKDAY_LABELS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];

function isSameDay(a: Date, b: Date) {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function eventColor(source: CalendarEvent["source"]) {
  return source === "from_email" ? "#9B72CF" : "#185FA5";
}

export default function Dashboard() {
// openEmailId: email currently open in the in-app reader panel
  const [openEmailId, setOpenEmailId] = useState<string | null>(null);
  const [readerEmail, setReaderEmail] = useState<EmailDetail | null>(null);
  const [readerLoading, setReaderLoading] = useState(false);
  const [avatarOpen, setAvatarOpen] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);

  const [gmailEmail, setGmailEmail] = useState<string | null>(null);
  const signedInAsRef = useRef<string | null>(null);
  const [emailCount, setEmailCount] = useState(0);
  const [statusLoaded, setStatusLoaded] = useState(false);
  // Syncs run on the server: after signing in, every 10 minutes, and from the button. /status reports them.
  const [syncing, setSyncing] = useState(false);
  const [syncProblem, setSyncProblem] = useState<string | null>(null);
  const [syncFailed, setSyncFailed] = useState(0);
  const [lastSyncedAt, setLastSyncedAt] = useState<Date | null>(null);
  const syncNeedsReauth = syncProblem === "reconnect";
  const syncError = syncNeedsReauth ? null : syncProblem;
  const syncDone = lastSyncedAt !== null && !syncProblem;
  const [sidebarTab, setSidebarTab] = useState<SidebarTab>("history");
  const [mainView, setMainView] = useState<"chat" | "today">("chat");
  const [calendarMonth, setCalendarMonth] = useState(new Date());
  const [selectedDate, setSelectedDate] = useState<Date | null>(null);
  const [calendarEvents, setCalendarEvents] = useState<CalendarEvent[]>([]);
  const [calendarLoading, setCalendarLoading] = useState(false);
  const [calendarError, setCalendarError] = useState<string | null>(null);
  const [showAddEventModal, setShowAddEventModal] = useState(false);
  const [eventTitle, setEventTitle] = useState("");
  const [eventDate, setEventDate] = useState("");
  const [eventTime, setEventTime] = useState("");
  const [eventDescription, setEventDescription] = useState("");
  const [eventSaving, setEventSaving] = useState(false);
  const [eventSaveError, setEventSaveError] = useState<string | null>(null);
  const [showOnboard, setShowOnboard] = useState(() => localStorage.getItem("mailSherlockHideOnboard") !== "1");
  const [onboardStep, setOnboardStep] = useState(0);
  const [onboardDontShow, setOnboardDontShow] = useState(false);

  function closeOnboard() {
    if (onboardDontShow) localStorage.setItem("mailSherlockHideOnboard", "1");
    setShowOnboard(false);
  }

  function applyStatusPayload(d: {
    accounts?: string[];
    gmailAuthEmail?: string | null;
    emailCount?: number;
    syncing?: boolean;
    lastSyncedAt?: number | null;
    syncFailed?: number;
    syncProblem?: string | null;
    tasksOn?: boolean;
  }) {
    const primary = d.gmailAuthEmail ?? (Array.isArray(d.accounts) ? d.accounts[0] : null) ?? null;
    // Signed out, or signed in as someone else, since this tab loaded. It must not keep showing the
    // old user's chats, or save them to the new user's history.
    if (!primary || (signedInAsRef.current && signedInAsRef.current !== primary)) {
      leaveDashboard();
      return;
    }
    // The first answer after opening the app. People who use tasks see them without asking.
    if (!signedInAsRef.current && d.tasksOn) setMainView("today");
    signedInAsRef.current = primary;
    localStorage.setItem(SIGNED_IN_AS_KEY, primary);
    setGmailEmail(primary);
    setEmailCount(d.emailCount ?? 0);
    setSyncing(d.syncing ?? false);
    setLastSyncedAt(d.lastSyncedAt ? new Date(d.lastSyncedAt * 1000) : null);
    setSyncFailed(d.syncFailed ?? 0);
    setSyncProblem(d.syncProblem ?? null);
  }

  function loadStatus() {
    return fetch("/status", { cache: "no-store" })
      .then((r) => (r.ok ? r.json().then(applyStatusPayload) : undefined))
      .catch(() => {});
  }

  useEffect(() => {
    loadStatus().finally(() => setStatusLoaded(true));
  }, []);

  // Emails are saved as they arrive, so the count grows until the sync is done.
  useEffect(() => {
    if (!syncing) return;
    const timer = setInterval(loadStatus, 2000);
    return () => clearInterval(timer);
  }, [syncing]);

  useEffect(() => {
    function onVisibility() {
      if (document.visibilityState === "visible") loadStatus();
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
    } finally {
      setCalendarLoading(false);
    }
  }

  useEffect(() => {
    loadCalendarEvents();
  }, []);

  useEffect(() => {
    if (!showAddEventModal) return;
    const base = selectedDate ?? new Date();
    setEventDate(toLocalDateStr(base));
    setEventTitle("");
    setEventTime("");
    setEventDescription("");
    setEventSaveError(null);
  }, [showAddEventModal, selectedDate]);

  const primaryEmail = gmailEmail;
  const chat = useChat({ statusLoaded, primaryEmail, setGmailEmail, openEmailId, setOpenEmailId, showChat: () => setMainView("chat") });

  // Fetch full email when a result card is clicked
  useEffect(() => {
    if (!openEmailId) {
      setReaderEmail(null);
      return;
    }
    setReaderLoading(true);
    apiFetch(`/email/${openEmailId}`)
      .then((r) => {
        if (!r.ok) throw new Error(`Server error ${r.status}`);
        return r.json();
      })
      .then((d: EmailDetail) => setReaderEmail(d))
      .catch(() => setReaderEmail(null))
      .finally(() => setReaderLoading(false));
  }, [openEmailId]);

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

  async function handleCreateEvent() {
    if (!eventTitle.trim()) {
      setEventSaveError("Title is required.");
      return;
    }
    if (!eventDate) {
      setEventSaveError("Date is required.");
      return;
    }
    setEventSaving(true);
    setEventSaveError(null);
    try {
      await createEvent({
        title: eventTitle.trim(),
        date: eventDate,
        time: eventTime || undefined,
        description: eventDescription.trim() || undefined,
      });
      setShowAddEventModal(false);
      await loadCalendarEvents();
    } catch (err) {
      setEventSaveError(err instanceof Error ? err.message : "Failed to create event.");
    } finally {
      setEventSaving(false);
    }
  }

  async function handleSignOut() {
    setAvatarOpen(false);
    await signOut().catch(() => window.alert("Couldn't sign you out. Check your connection and try again."));
  }

  async function handleDeleteMyData() {
    setAvatarOpen(false);
    const question =
      `Disconnect Gmail and delete everything stored for ${primaryEmail}?\n\n` +
      "This deletes your synced emails, tasks, chats, and calendar events from Mail Sherlock, and signs you out everywhere. " +
      "Your emails in Gmail are not affected. This can't be undone.";
    if (!window.confirm(question)) return;
    await deleteMyData().catch(() => window.alert("Couldn't delete all of your data. Please try again."));
  }

  async function handleDeleteEvent(eventId: string) {
    try {
      await deleteEvent(eventId);
      await loadCalendarEvents();
    } catch {
      // Keep UI stable even if delete fails.
    }
  }

  const userInitials = primaryEmail ? initials(primaryEmail) : "?";
  const firstName = primaryEmail ? primaryEmail.split("@")[0].split(".")[0] : "there";
  const topbarLine = (() => {
    if (!primaryEmail) return "Connect Gmail to get started";
    if (syncNeedsReauth) return "Google access expired · Reconnect Gmail to sync new mail";
    if (emailCount === 0 && !syncDone)
      return `${primaryEmail} · ${syncing ? "Syncing your inbox…" : "Sync your inbox to index emails"}`;
    const parts = [`${emailCount.toLocaleString()} emails indexed`];
    if (syncing) parts.push("Syncing…");
    else if (lastSyncedAt) parts.push(`Last synced ${formatRelativeTime(lastSyncedAt)}`);
    if (!syncing && syncFailed > 0) parts.push(`${syncFailed} couldn't be downloaded`);
    return parts.join(" · ");
  })();

  const canSearch = statusLoaded && !!primaryEmail;
  const sidebarPanelLabel = sidebarTab === "calendar" ? "Calendar" : "History";
  const accountPillLabel = primaryEmail ?? "No account connected";
  const parsedCalendarEvents = calendarEvents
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

  return (
    <div className="db">
      <nav className="db-nav">
        <button type="button" className="db-logo db-logo-btn" onClick={() => chat.clearChat()}>
          <div className="db-logo-mark">
            <img src={iconUrl} alt="" width={48} height={48} style={{ objectFit: "contain" }} />
          </div>
          <span className="db-logo-wordmark">Mail Sherlock</span>
        </button>
        <div className="db-account-pill">
          <span className="db-account-pill-dot" />
          <span className="db-account-pill-text">{accountPillLabel}</span>
        </div>
        <div className="db-nav-right">
          <button
            type="button"
            className="db-hamburger"
            onClick={() => setMobileDrawerOpen((o) => !o)}
            aria-label="Open panel"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden>
              <path d="M2 4h12M2 8h12M2 12h12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"/>
            </svg>
          </button>
          {primaryEmail && syncNeedsReauth && (
            <button
              type="button"
              className="db-sync-nav-btn is-err"
              onClick={() => (window.location.href = "/auth/login")}
            >
              <span className="db-sync-nav-err">!</span>
              Reconnect Gmail
            </button>
          )}
          {primaryEmail && !syncNeedsReauth && (
            <button
              type="button"
              className={`db-sync-nav-btn${syncing ? " is-syncing" : syncDone ? " is-done" : syncError ? " is-err" : ""}`}
              onClick={handleSync}
              disabled={syncing}
              title={syncError ? `Sync failed: ${syncError}` : syncDone ? "Synced — click to re-sync" : "Sync inbox"}
            >
              {syncing ? (
                <>
                  <span className="db-sync-nav-spin" />
                  <span className="db-sync-nav-label">Syncing…</span>
                </>
              ) : syncDone ? (
                <>
                  <svg width="11" height="11" viewBox="0 0 11 11" fill="none" aria-hidden>
                    <path d="M1.5 5.5l3 3 5-5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/>
                  </svg>
                  <span className="db-sync-nav-label">Synced</span>
                </>
              ) : syncError ? (
                <>
                  <span className="db-sync-nav-err">!</span>
                  <span className="db-sync-nav-label">Sync</span>
                </>
              ) : (
                <>
                  <svg width="11" height="11" viewBox="0 0 11 11" fill="none" aria-hidden>
                    <path d="M9.5 5.5A4 4 0 1 1 7 2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
                    <path d="M7 1v3h3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
                  </svg>
                  <span className="db-sync-nav-label">Sync</span>
                </>
              )}
            </button>
          )}
          <button type="button" className="db-new-conv" onClick={() => { chat.clearChat(); setMainView("chat"); }}>
            New chat
          </button>
          <button
            type="button"
            className="db-help-btn"
            onClick={() => { setOnboardStep(0); setShowOnboard(true); }}
            title="How to use Mail Sherlock"
            aria-label="Help"
          >
            ?
          </button>
          <div className="db-avatar-wrap">
            <button
              type="button"
              className="db-avatar"
              onClick={() => setAvatarOpen((o) => !o)}
              aria-label="Account menu"
            >
              {userInitials}
            </button>
            {avatarOpen && (
              <div className="db-avatar-menu" onMouseLeave={() => setAvatarOpen(false)}>
                <div className="db-avatar-menu-h">Signed in</div>
                <div className="db-avatar-email" title={accountPillLabel}>
                  {accountPillLabel}
                </div>
                <div className="db-avatar-divider" />
                <button
                  type="button"
                  className="db-avatar-item db-avatar-signout"
                  onClick={handleSignOut}
                >
                  <span className="db-avatar-item-icon">
                    <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                      <path d="M5.5 2.2H3.4c-.6 0-1 .4-1 1v7.6c0 .6.4 1 1 1h2.1" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
                      <path d="M8 4.5l2.6 2.5L8 9.5M10.4 7H5.6" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </span>
                  Sign out
                </button>
                <button type="button" className="db-avatar-item db-avatar-signout" onClick={handleDeleteMyData}>
                  <span className="db-avatar-item-icon">
                    <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                      <path d="M2.5 3.8h9M5.5 3.8V2.4h3v1.4M3.6 3.8l.5 7.8h5.8l.5-7.8" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </span>
                  Disconnect and delete my data
                </button>
              </div>
            )}
          </div>
        </div>
      </nav>

      <div className="db-layout">
        {mobileDrawerOpen && <div className="db-sidebar-backdrop" onClick={() => setMobileDrawerOpen(false)} />}
        <aside className={`db-sidebar${mobileDrawerOpen ? " db-sidebar--open" : ""}`}>
          <div className="db-sidebar-tabrail">
            <button
              type="button"
              className={`db-sidebar-tabbtn${sidebarTab === "history" ? " active" : ""}`}
              onClick={() => setSidebarTab("history")}
              aria-label="History panel"
              title="History"
            >
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                <circle cx="7" cy="7" r="5.5" stroke="currentColor" strokeWidth="1.5"/>
                <path d="M7 4.5V7l2 1.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
            <button
              type="button"
              className={`db-sidebar-tabbtn${sidebarTab === "calendar" ? " active" : ""}`}
              onClick={() => setSidebarTab("calendar")}
              aria-label="Calendar panel"
              title="Calendar"
            >
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                <rect x="1.7" y="2.6" width="10.6" height="9.7" rx="2" stroke="currentColor" strokeWidth="1.3" />
                <path d="M1.7 5.2h10.6M4.6 1.5v2.2M9.4 1.5v2.2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
              </svg>
            </button>
          </div>
          <div className="db-sidebar-tablabel">{sidebarPanelLabel}</div>
          {sidebarTab === "calendar" && (
            <div className="db-sidebar-panel">
              <div className="db-side-cal-head">
                <button
                  type="button"
                  onClick={() =>
                    setCalendarMonth(new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() - 1, 1))
                  }
                >
                  ←
                </button>
                <span>{calendarMonth.toLocaleDateString([], { month: "long", year: "numeric" })}</span>
                <button
                  type="button"
                  onClick={() =>
                    setCalendarMonth(new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() + 1, 1))
                  }
                >
                  →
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
                {visibleEvents.map((e) => (
                  <div key={e.id} className="db-side-event-wrap">
                    <button
                      type="button"
                      className="db-side-event"
                      onClick={() => {
                        if (e.source_email_id) setOpenEmailId(e.source_email_id);
                      }}
                    >
                    <span className="db-side-event-bar" style={{ background: eventColor(e.source) }} />
                    <span className="db-side-event-main">
                      <strong>{e.title}</strong>
                      <small>
                        {e.dateObj.toLocaleDateString([], { month: "short", day: "numeric" })}
                        {e.time ? ` · ${e.time}` : ""}
                        {e.source === "from_email" ? " · from email" : " · manual"}
                      </small>
                    </span>
                    </button>
                    <button
                      type="button"
                      className="db-side-event-del"
                      onClick={() => handleDeleteEvent(e.id)}
                      aria-label="Delete event"
                      title="Delete event"
                    >
                      ×
                    </button>
                  </div>
                ))}
              </div>
              <button type="button" className="db-side-add-event" onClick={() => setShowAddEventModal(true)}>
                + Add event
              </button>
            </div>
          )}
          {sidebarTab === "history" && (
            <div className="db-sidebar-panel">
              <div className="db-side-history-group">Recent</div>
              {chat.conversationList.length === 0 && <div className="db-side-empty">No conversations yet</div>}
              {chat.conversationList.map((conv) => {
                const isActive = conv.id === chat.activeConvId;
                const label = conv.title || "New conversation";
                return (
                  <div key={conv.id} className="db-side-conv-wrap">
                    <button
                      type="button"
                      className={`db-side-item${isActive ? " active" : ""}`}
                      onClick={() => chat.openConversation(conv.id).then(() => setMobileDrawerOpen(false)).catch(() => {})}
                    >
                      <div className="db-side-item-title">{label.slice(0, 52)}</div>
                      <div className="db-side-item-meta">{conv.updated_at ? new Date(conv.updated_at).toLocaleDateString() : ""}</div>
                    </button>
                    <button
                      type="button"
                      className="db-side-conv-del"
                      onClick={(e) => { e.stopPropagation(); chat.deleteConversation(conv.id); }}
                      aria-label="Delete conversation"
                      title="Delete conversation"
                    >
                      <svg width="11" height="11" viewBox="0 0 11 11" fill="none" aria-hidden>
                        <path d="M1.5 3h8M4 3V2h3v1M4.5 5v3.5M6.5 5v3.5M2.5 3l.5 6h5l.5-6" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/>
                      </svg>
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </aside>

        <main className="db-main">
          <div className="db-topbar">
            <div className="db-topbar-row">
              <div>
                <h1 className="db-topbar-h1">
                  {greetingForHour()}, <em>{firstName}</em>
                </h1>
                <p className="db-topbar-sub">{topbarLine}</p>
              </div>
              <div className={`db-view-tabs ${mainView}`} role="group" aria-label="View">
                <button type="button" aria-pressed={mainView === "chat"} onClick={() => setMainView("chat")}>Chat</button>
                <button type="button" aria-pressed={mainView === "today"} onClick={() => setMainView("today")}>Today</button>
              </div>
            </div>
          </div>

          {mainView === "today" && (
            <TodayPanel syncing={syncing} lastSyncedAt={lastSyncedAt?.getTime()} events={calendarEvents} onEventAdded={loadCalendarEvents}
              onTurnOn={handleSync} onOpenEmail={setOpenEmailId} />
          )}
          <ChatPanel chat={chat} showMessages={mainView === "chat"} openEmailId={openEmailId} setOpenEmailId={setOpenEmailId}
            canSearch={canSearch} userInitials={userInitials} />
        </main>

        {/* ── Email Reader Panel ── */}
        <aside className={`db-reader${openEmailId ? " db-reader--open" : ""}`} style={openEmailId ? { width: "400px" } : undefined}>
          <div className="db-reader-topbar">
            <button
              type="button"
              className="db-reader-close"
              onClick={() => setOpenEmailId(null)}
              aria-label="Close email reader"
            >
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden>
                <line x1="1" y1="1" x2="13" y2="13" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                <line x1="13" y1="1" x2="1" y2="13" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              </svg>
            </button>
            <span className="db-reader-title">Reading email</span>
          </div>

          {readerLoading ? (
            <div className="db-reader-loading">
              <div className="db-reader-spinner" />
            </div>
          ) : readerEmail ? (
            <>
              <div className="db-reader-header">
                <div className="db-reader-subject">{readerEmail.subject}</div>
                <div className="db-reader-meta">
                  <span className="db-reader-from">{readerEmail.sender}</span>
                  <span className="db-reader-date">{formatEmailDate(readerEmail.date)}</span>
                </div>
                {readerEmail.smartLabels.length > 0 && (
                  <div className="db-reader-labels">
                    {readerEmail.smartLabels.map((l) => (
                      <span key={l} className={`db-rc-tag db-label-${l}`}>{l}</span>
                    ))}
                    {readerEmail.isUnread && (
                      <span className="db-rc-tag db-label-unread">unread</span>
                    )}
                  </div>
                )}
                {readerEmail.attachments.length > 0 && (
                  <div className="db-reader-attachments">
                    {readerEmail.attachments.map((a) => (
                      <div key={a.filename} className="db-reader-attach">
                        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden>
                          <rect x="1.5" y="0.5" width="9" height="11" rx="2" stroke="currentColor" strokeWidth="1.2" />
                          <line x1="3.5" y1="4" x2="8.5" y2="4" stroke="currentColor" strokeWidth="1" strokeLinecap="round" />
                          <line x1="3.5" y1="6.5" x2="8.5" y2="6.5" stroke="currentColor" strokeWidth="1" strokeLinecap="round" />
                          <line x1="3.5" y1="9" x2="6.5" y2="9" stroke="currentColor" strokeWidth="1" strokeLinecap="round" />
                        </svg>
                        <span className="db-reader-attach-name">{a.filename}</span>
                        <span className="db-reader-attach-size">{formatBytes(a.size)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="db-reader-body">
                {readerEmail.bodyHtml ? (
                  <iframe
                    className="db-reader-iframe"
                    srcDoc={`<!DOCTYPE html><html><head><meta charset="utf-8"><style>body{margin:12px;font-family:system-ui,sans-serif;font-size:13px;line-height:1.6;color:#111;word-break:break-word;}img{max-width:100%;height:auto;}a{color:#4f46e5;}table{border-collapse:collapse;width:100%;font-size:12px;}td,th{border:0.5px solid #ddd;padding:4px 8px;}blockquote{border-left:3px solid #ccc;margin:8px 0;padding:4px 12px;color:#555;}</style></head><body>${readerEmail.bodyHtml}</body></html>`}
                    sandbox="allow-same-origin allow-popups"
                    title="Email content"
                  />
                ) : (
                  <pre className="db-reader-text">{readerEmail.bodyText || readerEmail.snippet}</pre>
                )}
              </div>
            </>
          ) : openEmailId ? (
            <div className="db-reader-empty">Could not load this email. Sherlock only covers the last 14 days.</div>
          ) : null}
        </aside>
      </div>

      {showOnboard && (
        <div className="db-onboard-overlay" onClick={closeOnboard}>
          <div className="db-onboard-popup" onClick={(e) => e.stopPropagation()}>
            <div className="db-onboard-popup-header">
              <span className="db-onboard-popup-title">Getting started</span>
              <button type="button" className="db-onboard-popup-close" onClick={closeOnboard} aria-label="Close">
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden>
                  <line x1="1" y1="1" x2="11" y2="11" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/>
                  <line x1="11" y1="1" x2="1" y2="11" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/>
                </svg>
              </button>
            </div>

            <div className="db-onboard-popup-body">
              {onboardStep === 0 && (
                <div className="db-onboard-slide">
                  <div className="db-onboard-slide-icon">
                    <svg width="28" height="28" viewBox="0 0 28 28" fill="none">
                      <circle cx="14" cy="14" r="13" stroke="var(--primary)" strokeWidth="1.5" strokeDasharray="3 3"/>
                      <path d="M19 14A5 5 0 1 1 16 9.27" stroke="var(--primary)" strokeWidth="1.6" strokeLinecap="round"/>
                      <path d="M16 8v4h4" stroke="var(--primary)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/>
                    </svg>
                  </div>
                  <h3 className="db-onboard-slide-title">Your inbox syncs by itself</h3>
                  <p className="db-onboard-slide-desc">
                    Mail Sherlock imports your last 14 days of email, newest first, and indexes it so you can search by meaning. A big inbox takes a few minutes, but you can start asking right away. After that, it checks for new mail every 10 minutes.
                  </p>
                  <div className="db-onboard-slide-status">
                    {syncing && (
                      <span className="db-onboard-status-row is-syncing">
                        <span className="db-onboard-spin" /> Syncing your emails… {emailCount > 0 && `${emailCount.toLocaleString()} so far`}
                      </span>
                    )}
                    {!syncing && (emailCount > 0 || syncDone) && (
                      <span className="db-onboard-status-row is-done">
                        <svg width="13" height="13" viewBox="0 0 13 13" fill="none" aria-hidden>
                          <path d="M2 6.5l3.5 3.5 5.5-6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/>
                        </svg>
                        {emailCount.toLocaleString()} emails indexed
                      </span>
                    )}
                    {!syncing && syncError && (
                      <span className="db-onboard-status-row is-err">
                        Sync failed — {syncError}
                        <button className="db-onboard-retry" onClick={handleSync}>Retry</button>
                      </span>
                    )}
                    {!syncing && syncNeedsReauth && (
                      <span className="db-onboard-status-row is-err">
                        Google access expired.
                        <button className="db-onboard-retry" onClick={() => (window.location.href = "/auth/login")}>Reconnect Gmail</button>
                      </span>
                    )}
                    {!syncing && emailCount === 0 && !syncDone && !syncError && !syncNeedsReauth && (
                      <button className="db-onboard-sync-cta" onClick={() => { handleSync(); }} disabled={!primaryEmail}>
                        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden>
                          <path d="M10 6A4 4 0 1 1 7.5 2.27" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
                          <path d="M7.5 1.5v3h3" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
                        </svg>
                        Sync inbox now
                      </button>
                    )}
                  </div>
                </div>
              )}

              {onboardStep === 1 && (
                <div className="db-onboard-slide">
                  <div className="db-onboard-slide-icon">
                    <svg width="28" height="28" viewBox="0 0 28 28" fill="none">
                      <circle cx="14" cy="14" r="13" stroke="var(--primary)" strokeWidth="1.5" strokeDasharray="3 3"/>
                      <circle cx="12" cy="12.5" r="4.5" stroke="var(--primary)" strokeWidth="1.6"/>
                      <path d="M15.5 16l3.5 3.5" stroke="var(--primary)" strokeWidth="1.6" strokeLinecap="round"/>
                    </svg>
                  </div>
                  <h3 className="db-onboard-slide-title">Ask Sherlock anything</h3>
                  <p className="db-onboard-slide-desc">
                    Type a natural-language question in the chat. Sherlock finds emails by meaning, not just keywords.
                  </p>
                  <div className="db-onboard-slide-examples">
                    <span className="db-onboard-example">"emails about invoices from last week"</span>
                    <span className="db-onboard-example">"messages from my manager about the project"</span>
                    <span className="db-onboard-example">"any receipts from Amazon"</span>
                  </div>
                </div>
              )}

              {onboardStep === 2 && (
                <div className="db-onboard-slide">
                  <div className="db-onboard-slide-icon">
                    <svg width="28" height="28" viewBox="0 0 28 28" fill="none">
                      <circle cx="14" cy="14" r="13" stroke="var(--primary)" strokeWidth="1.5" strokeDasharray="3 3"/>
                      <circle cx="14" cy="11" r="3" stroke="var(--primary)" strokeWidth="1.6"/>
                      <path d="M8 21c0-3.31 2.69-6 6-6s6 2.69 6 6" stroke="var(--primary)" strokeWidth="1.6" strokeLinecap="round"/>
                    </svg>
                  </div>
                  <h3 className="db-onboard-slide-title">Sign out</h3>
                  <p className="db-onboard-slide-desc">
                    Click your avatar in the <strong>top-right corner</strong> to open the account menu, then choose <strong>Sign out</strong>.
                  </p>
                  <div className="db-onboard-signout-hint">
                    <div className="db-onboard-hint-avatar">{userInitials}</div>
                    <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden>
                      <path d="M5 7h7M9 4.5L11.5 7 9 9.5" stroke="var(--muted2)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
                    </svg>
                    <span className="db-onboard-hint-label">Sign out</span>
                  </div>
                </div>
              )}

              <label className="db-onboard-dont-show">
                <input
                  type="checkbox"
                  checked={onboardDontShow}
                  onChange={(e) => setOnboardDontShow(e.target.checked)}
                />
                Don't show this again
              </label>
            </div>

            <div className="db-onboard-popup-footer">
              <div className="db-onboard-dots">
                {[0, 1, 2].map((i) => (
                  <button
                    key={i}
                    type="button"
                    className={`db-onboard-dot${onboardStep === i ? " active" : ""}`}
                    onClick={() => setOnboardStep(i)}
                    aria-label={`Step ${i + 1}`}
                  />
                ))}
              </div>
              <div className="db-onboard-nav-btns">
                {onboardStep > 0 && (
                  <button type="button" className="db-onboard-nav-btn" onClick={() => setOnboardStep((s) => s - 1)} aria-label="Previous">
                    <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden>
                      <path d="M8.5 3L4.5 7l4 4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/>
                    </svg>
                  </button>
                )}
                {onboardStep < 2 ? (
                  <button type="button" className="db-onboard-nav-btn primary" onClick={() => setOnboardStep((s) => s + 1)} aria-label="Next">
                    <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden>
                      <path d="M5.5 3L9.5 7l-4 4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/>
                    </svg>
                  </button>
                ) : (
                  <button type="button" className="db-onboard-nav-btn primary done" onClick={closeOnboard}>
                    Done
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {showAddEventModal && (
        <div className="db-event-modal-overlay" onClick={() => setShowAddEventModal(false)}>
          <div className="db-event-modal" onClick={(e) => e.stopPropagation()}>
            <div className="db-event-modal-head">
              <h3>Add Event</h3>
              <button type="button" className="db-event-modal-close" onClick={() => setShowAddEventModal(false)}>
                ×
              </button>
            </div>
            <label className="db-event-field">
              <span>Title</span>
              <input value={eventTitle} onChange={(e) => setEventTitle(e.target.value)} placeholder="Event title" />
            </label>
            <div className="db-event-row">
              <label className="db-event-field">
                <span>Date</span>
                <input type="date" value={eventDate} onChange={(e) => setEventDate(e.target.value)} />
              </label>
              <label className="db-event-field">
                <span>Time</span>
                <input type="time" value={eventTime} onChange={(e) => setEventTime(e.target.value)} />
              </label>
            </div>
            <label className="db-event-field">
              <span>Description</span>
              <textarea
                rows={2}
                value={eventDescription}
                onChange={(e) => setEventDescription(e.target.value)}
                placeholder="Optional details"
              />
            </label>
            {eventSaveError && <div className="db-event-error">{eventSaveError}</div>}
            <div className="db-event-actions">
              <button type="button" className="db-event-cancel" onClick={() => setShowAddEventModal(false)}>
                Cancel
              </button>
              <button type="button" className="db-event-submit" onClick={handleCreateEvent} disabled={eventSaving}>
                {eventSaving ? "Saving..." : "Add event"}
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  );
}
