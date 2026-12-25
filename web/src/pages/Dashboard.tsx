import { useState, useEffect, useRef } from "react";
import "./Dashboard.css";
import iconUrl from "../assets/icon.png";
import type { AgentMode, Citation, EmailDetail, EmailResult } from "../types";
import { createEvent, deleteEvent, getEvents, type CalendarEvent } from "../api/events";
import { deleteMyData, SIGNED_IN_AS_KEY, signOut } from "../api/auth";
import { apiFetch, leaveDashboard } from "../api/http";
import TodayPanel from "../components/TodayPanel";
import { parseLocalDate, toLocalDateStr } from "../dates";

type Suggestion = { label: string; query: string };
type SidebarTab = "history" | "calendar";

type Message = {
  id: number;
  role: "user" | "ai";
  content: string;
  results?: EmailResult[];
  suggestions?: Suggestion[];
  mode?: AgentMode;
  citations?: Citation[];
  activeEmailId?: string;
  // Which emails this reply was about. The server's own format: the page only sends it back.
  context?: unknown;
  time: string;
};

function newConvId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function initials(from: string): string {
  const name = from.split("@")[0].replace(/[._-]/g, " ");
  const parts = name.trim().split(/\s+/);
  return parts.length >= 2
    ? (parts[0][0] + parts[1][0]).toUpperCase()
    : name.slice(0, 2).toUpperCase();
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1048576).toFixed(1)} MB`;
}

function nowTime() {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// A citation's place in the reply text. formatContent turns it into a button.
function addCitationMark(content: string, n: number): string {
  const text = content.trimEnd();
  const mark = `[^${n}]`;
  const marksAtEnd = /(\[\^\d+\])*$/.exec(text)![0];
  return marksAtEnd.includes(mark) ? content : text + mark + content.slice(text.length);
}

function stripForApi(text: string): string {
  return text
    .replace(/\[\^\d+\]/g, "")
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/<[^>]+>/g, "")
    .replace(/\s+/g, " ")
    .trim();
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
  const [query, setQuery] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [typing, setTyping] = useState(false);
// openEmailId: email currently open in the in-app reader panel
  const [openEmailId, setOpenEmailId] = useState<string | null>(null);
  const [readerEmail, setReaderEmail] = useState<EmailDetail | null>(null);
  const [readerLoading, setReaderLoading] = useState(false);
  const [avatarOpen, setAvatarOpen] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const chatRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const msgIdRef = useRef(0);
  const historyLoadedRef = useRef(false);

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
  const [activeConvId, setActiveConvId] = useState(newConvId);
  const [repliesDone, setRepliesDone] = useState(0);
  const [conversationList, setConversationList] = useState<{ id: string; title: string; updated_at: string }[]>([]);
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

  useEffect(() => {
    if (!statusLoaded || historyLoadedRef.current) return;
    historyLoadedRef.current = true;
    const name = primaryEmail ? primaryEmail.split("@")[0].split(".")[0] : null;
    const greeting: Message = {
      id: ++msgIdRef.current,
      role: "ai",
      content: name
        ? `Hi ${name}! I'm your Sherlock assistant. Describe any email you're looking for and I'll find it across your connected accounts.`
        : "Connect your Gmail account to start searching your emails by meaning — not just keywords.",
      suggestions: undefined,
      time: nowTime(),
    };
    apiFetch("/chat/history")
      .then((r) => r.json())
      .then((d: { conv_id?: string | null; messages?: { role: string; content: string; time: string; results?: EmailResult[]; mode?: AgentMode; citations?: Citation[]; context?: unknown }[]; conversations?: { id: string; title: string; updated_at: string }[] }) => {
        const saved = d.messages ?? [];
        if (d.conv_id) setActiveConvId(d.conv_id);
        setConversationList(d.conversations ?? []);
        if (saved.length === 0) {
          setMessages([greeting]);
        } else {
          setMessages(
            saved.map((m) => ({
              id: ++msgIdRef.current,
              role: m.role === "user" ? ("user" as const) : ("ai" as const),
              content: m.content,
              time: m.time ?? "",
              results: m.results,
              mode: m.mode,
              citations: m.citations,
              context: m.context,
            })),
          );
        }
      })
      .catch(() => setMessages([greeting]));
  }, [statusLoaded, primaryEmail]);

  // Save the conversation after each finished reply. A chat nobody has written in is never saved:
  // only the newest 20 are kept, so empty ones would push out real ones.
  useEffect(() => {
    const firstUser = messages.find((m) => m.role === "user");
    if (!repliesDone || !firstUser) return;
    apiFetch("/chat/history", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        conv_id: activeConvId,
        messages: messages.map((m) => ({ role: m.role, content: m.content, time: m.time, results: m.results, mode: m.mode, citations: m.citations, context: m.context })),
      }),
    }).then((r) => {
      if (!r.ok) return;
      const saved = { id: activeConvId, title: firstUser.content.slice(0, 60), updated_at: new Date().toISOString() };
      setConversationList((prev) =>
        prev.some((c) => c.id === saved.id) ? prev.map((c) => (c.id === saved.id ? saved : c)) : [saved, ...prev],
      );
    }).catch(() => {});
  }, [repliesDone]);

  function scrollToBottom() {
    setTimeout(() => {
      chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" });
    }, 50);
  }

  // Going back to the chat shows its newest message, not its first.
  useEffect(() => {
    if (mainView === "chat") chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight });
  }, [mainView]);

  function openEmailWithContext(email: EmailResult) {
    setOpenEmailId(email.id);
    const firstName = email.from.split("@")[0].split(/[\s.]/)[0];
    setMessages((prev) => [
      ...prev,
      {
        id: ++msgIdRef.current,
        role: "ai",
        content: `Now reading **${email.subject}** from ${firstName}. What would you like to know?`,
        activeEmailId: email.id,
        suggestions: [
          { label: "Summarize this email", query: "Summarize this email" },
          { label: "Action items?", query: "What are the action items in this email?" },
          { label: "Key dates or deadlines?", query: "What are the key dates or deadlines?" },
          { label: "Find similar emails", query: `Find more emails about ${email.subject}` },
        ],
        time: nowTime(),
      },
    ]);
    scrollToBottom();
  }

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

  function formatEmailDate(raw: string | undefined): string {
    if (!raw) return "";
    try {
      const d = new Date(raw);
      if (isNaN(d.getTime())) return raw;
      return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
    } catch {
      return raw;
    }
  }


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

  async function sendMessage(text?: string, emailId?: string | null) {
    const msg = (text ?? query).trim();
    if (!msg) { inputRef.current?.focus(); return; }
    if (typing) return;
    const currentEmailId = emailId !== undefined ? emailId : openEmailId;
    setQuery("");
    setMainView("chat");

    setMessages((prev) => [
      ...prev,
      { id: ++msgIdRef.current, role: "user", content: msg, time: nowTime() },
    ]);
    scrollToBottom();
    setTyping(true);

    const historyForApi = [
      ...messages.map((m) => ({
        role: m.role === "user" ? ("user" as const) : ("assistant" as const),
        content: m.role === "user" ? m.content : stripForApi(m.content),
      })),
      { role: "user" as const, content: msg },
    ];

    const aiMsgId = ++msgIdRef.current;
    setMessages((prev) => [
      ...prev,
      { id: aiMsgId, role: "ai", content: "", time: nowTime() },
    ]);

    try {
      const res = await apiFetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: historyForApi,
          top_k: 5,
          active_email_id: currentEmailId ?? undefined,
          // Lets "the second one" mean an email from the last results.
          context: [...messages].reverse().find((m) => m.context)?.context,
          today: toLocalDateStr(new Date()),
        }),
      });
      if (!res.ok) throw new Error(`Server error ${res.status}`);
      if (!res.body) throw new Error("No response body");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let metaMode: AgentMode | undefined;
      let metaResults: EmailResult[] = [];
      let citesAnEmail = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const line of lines) {
          if (!line.startsWith("data: ")) continue;
          let payload: Record<string, unknown>;
          try { payload = JSON.parse(line.slice(6)); } catch { continue; }

          if (payload.type === "thinking") {
            setMessages((prev) =>
              prev.map((m) => (m.id === aiMsgId ? { ...m, content: "..." } : m)),
            );
          } else if (payload.type === "meta") {
            const rawResults = (payload.results as unknown[]) ?? [];
            metaResults = rawResults.map((r) => {
              const row = r as EmailResult & { sender?: string; accountEmail?: string };
              const sender = String(row.sender ?? row.from ?? "");
              const acct = String(row.accountEmail ?? row.account ?? "").trim();
              return {
                id: String(row.id ?? ""),
                from: sender,
                subject: String(row.subject ?? ""),
                snippet: String(row.snippet ?? ""),
                date: row.date != null ? String(row.date) : undefined,
                account: acct || undefined,
                tags: row.tags,
                initials: initials(sender),
                avatarBg: "#F0C4DC",
                avatarColor: "#72243E",
              };
            });
            metaMode = payload.mode as AgentMode;
            if (payload.gmailAuthEmail) {
              setGmailEmail(payload.gmailAuthEmail as string);
            } else if (Array.isArray(payload.accounts) && (payload.accounts as string[])[0]) {
              setGmailEmail((payload.accounts as string[])[0]);
            }
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsgId
                  ? { ...m, mode: metaMode, context: payload.context ?? undefined, results: metaResults.length > 0 && metaMode !== "chitchat" ? metaResults : undefined }
                  : m,
              ),
            );
          } else if (payload.type === "token") {
            const chunk = payload.text as string;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsgId
                  ? { ...m, content: (m.content === "..." ? "" : m.content) + chunk }
                  : m,
              ),
            );
            scrollToBottom();
          } else if (payload.type === "citation") {
            const citation = payload as unknown as Citation;
            citesAnEmail = true;
            // The first email cited is the one the reply is about, so suggestions use it.
            if (citation.n === 1) metaResults = [...metaResults].sort((a, b) => Number(b.id === citation.id) - Number(a.id === citation.id));
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsgId
                  ? { ...m, content: addCitationMark(m.content, citation.n), citations: [...(m.citations ?? []), citation] }
                  : m,
              ),
            );
          } else if (payload.type === "error") {
            throw new Error(String(payload.detail));
          } else if (payload.type === "done") {
            const count = metaResults.length;
            let suggestions: Suggestion[];
            if (metaMode === "find" && count > 0) {
              const topSubject = metaResults[0]?.subject ?? "";
              const topSender = metaResults[0]?.from ?? "";
              const senderName = topSender.split("@")[0].split(/[\s.]/)[0];
              suggestions = [
                {
                  label: "More about this email",
                  query: topSubject
                    ? `Tell me more about the email from ${senderName} about "${topSubject}"`
                    : `Tell me more about the top email`,
                },
                {
                  label: "Find similar emails",
                  query: topSubject
                    ? `Find more emails like "${topSubject}"`
                    : `Find more emails from ${senderName || "this sender"}`,
                },
                { label: "New search", query: "" },
              ];
            } else if ((metaMode === "answer" || metaMode === "extract") && !citesAnEmail) {
              suggestions = [{ label: "New search", query: "" }];
            } else if (metaMode === "answer" || metaMode === "summarize" || metaMode === "extract") {
              const topSubject = metaResults[0]?.subject ?? "";
              const topSender = metaResults[0]?.from ?? "";
              const senderName = topSender.split("@")[0].split(/[\s.]/)[0];
              suggestions = [
                { label: "More about this email", query: "What else is important in this email?" },
                {
                  label: "Find similar emails",
                  query: topSubject
                    ? `Find more emails like this one about "${topSubject}"`
                    : `Find more emails from ${senderName || "this sender"}`,
                },
                { label: "New search", query: "" },
              ];
            } else if (count === 0) {
              suggestions = [
                { label: "Try: invoice or receipt", query: "invoice or receipt from last month" },
                { label: "Search by sender", query: `emails from "${msg}"` },
                { label: "New search", query: "" },
              ];
            } else {
              suggestions = [
                { label: "Filter attachments", query: "Show only emails with attachments" },
                { label: "Narrow by date", query: "Emails from the last month" },
                { label: "New search", query: "" },
              ];
            }
            setMessages((prev) =>
              prev.map((m) => (m.id === aiMsgId ? { ...m, suggestions, activeEmailId: currentEmailId ?? undefined, context: payload.context ?? m.context } : m)),
            );
            setRepliesDone((n) => n + 1);
          }
        }
      }
    } catch (err) {
      const detail = err instanceof Error ? err.message : "Something went wrong. Please try again.";
      setMessages((prev) =>
        prev.map((m) =>
          m.id === aiMsgId
            ? { ...m, content: m.content && m.content !== "..." ? `${m.content}… ${detail}` : detail }
            : m,
        ),
      );
    } finally {
      setTyping(false);
      scrollToBottom();
    }
  }

  function clearChat(forEmail?: string) {
    const email = forEmail ?? primaryEmail;
    const name = email ? email.split("@")[0].split(".")[0] : null;
    setActiveConvId(newConvId());
    setMessages([
      {
        id: ++msgIdRef.current,
        role: "ai",
        content: name
          ? `New conversation started. What email are you looking for, ${name}?`
          : "New conversation. Connect your Gmail to start searching.",
        suggestions: undefined,
        time: nowTime(),
      },
    ]);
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

  async function handleDeleteConversation(convId: string) {
    try {
      await apiFetch(`/chat/history/${convId}`, { method: "DELETE" });
    } catch { /* keep UI stable */ }
    setConversationList((prev) => prev.filter((c) => c.id !== convId));
    if (activeConvId === convId) clearChat();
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
  const openEmailResult = openEmailId
    ? messages.flatMap((m) => m.results ?? []).find((r) => r.id === openEmailId) ?? null
    : null;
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

  // Builds React text, never HTML: messages can quote email subjects, and anyone can send those.
  // split() puts the captured bold parts at odd indexes.
  function formatContent(text: string, citations: Citation[] = []) {
    const withMarks = (part: string) =>
      part.split(/\[\^(\d+)\]/g).map((piece, i) => {
        if (i % 2 === 0) return piece;
        const cited = citations.find((c) => c.n === Number(piece));
        return cited && (
          <button key={i} type="button" className="db-cite" title={cited.quote} aria-label={`Open source ${piece}`}
            onClick={() => setOpenEmailId(cited.id)}>{piece}</button>
        );
      });
    return text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{withMarks(part)}</strong> : <span key={i}>{withMarks(part)}</span>));
  }

  const canSearch = statusLoaded && !!primaryEmail;
  const sendDisabled = !query.trim() || typing || !canSearch;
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
        <button type="button" className="db-logo db-logo-btn" onClick={() => clearChat()}>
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
          <button type="button" className="db-new-conv" onClick={() => { clearChat(); setMainView("chat"); }}>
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
                    {e.source === "manual" && (
                      <button
                        type="button"
                        className="db-side-event-del"
                        onClick={() => handleDeleteEvent(e.id)}
                        aria-label="Delete event"
                        title="Delete event"
                      >
                        ×
                      </button>
                    )}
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
              {conversationList.length === 0 && <div className="db-side-empty">No conversations yet</div>}
              {conversationList.map((conv) => {
                const isActive = conv.id === activeConvId;
                const label = conv.title || "New conversation";
                return (
                  <div key={conv.id} className="db-side-conv-wrap">
                    <button
                      type="button"
                      className={`db-side-item${isActive ? " active" : ""}`}
                      onClick={() => {
                        if (isActive) {
                          setMainView("chat");
                          setMobileDrawerOpen(false);
                          chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" });
                          return;
                        }
                        apiFetch(`/chat/history/${conv.id}`)
                          .then((r) => r.json())
                          .then((d: { messages?: { role: string; content: string; time: string; results?: EmailResult[]; mode?: AgentMode; citations?: Citation[]; context?: unknown }[] }) => {
                            const saved = d.messages ?? [];
                            setActiveConvId(conv.id);
                            setMainView("chat");
                            setMessages(saved.map((m) => ({
                              id: ++msgIdRef.current,
                              role: m.role === "user" ? ("user" as const) : ("ai" as const),
                              content: m.content,
                              time: m.time ?? "",
                              results: m.results,
                              mode: m.mode,
                              citations: m.citations,
                              context: m.context,
                            })));
                            setTimeout(() => chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" }), 50);
                            setMobileDrawerOpen(false);
                          })
                          .catch(() => {});
                      }}
                    >
                      <div className="db-side-item-title">{label.slice(0, 52)}</div>
                      <div className="db-side-item-meta">{conv.updated_at ? new Date(conv.updated_at).toLocaleDateString() : ""}</div>
                    </button>
                    <button
                      type="button"
                      className="db-side-conv-del"
                      onClick={(e) => { e.stopPropagation(); handleDeleteConversation(conv.id); }}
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

          {mainView === "today" ? (
            <TodayPanel syncing={syncing} lastSyncedAt={lastSyncedAt?.getTime()} onTurnOn={handleSync} onOpenEmail={setOpenEmailId} />
          ) : (
          <div className="db-chat-area" ref={chatRef}>
            {messages.map((msg) => (
              <div key={msg.id} className={`db-msg-row${msg.role === "user" ? " user" : ""}`}>
                {msg.role === "ai" && (
                  <div className="db-msg-avatar ai-av">
                    <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                      <path d="M8 2l1.2 2.8L12 5.5l-2.2 2.1.6 3L8 9.2 5.6 10.6l.6-3L4 5.5l2.8-.7z" fill="#9B72CF" />
                    </svg>
                  </div>
                )}
                <div className={`db-bubble ${msg.role}`}>
                  <span>{formatContent(msg.content, msg.citations)}</span>

                  {(() => {
                    if (!msg.results || msg.results.length === 0) return null;
                    // An answer shows only the emails it cites, in the order of their numbers.
                    const isAnswer = msg.mode === "answer" || msg.mode === "extract";
                    const cited = msg.citations ?? [];
                    const citedIds = [...new Set(cited.map((c) => c.id))];
                    const resultsToShow = isAnswer
                      ? citedIds.flatMap((id) => msg.results!.filter((r) => r.id === id))
                      : msg.mode === "summarize"
                      ? msg.results.filter((r) => r.id === msg.activeEmailId).slice(0, 1)
                      : msg.results;
                    if (resultsToShow.length === 0) return null;
                    return (
                    <div className="db-rc-list">
                      {resultsToShow.map((r) => {
                        const smartLabels = r.smartLabels ?? [];
                        const isOpen = openEmailId === r.id;
                        const open = () => (isOpen ? setOpenEmailId(null) : isAnswer ? setOpenEmailId(r.id) : openEmailWithContext(r));
                        const quotes = [...new Set(cited.filter((c) => c.id === r.id && c.quote).map((c) => c.quote))];
                        return (
                          <div
                            key={r.id}
                            className={`db-rc${isOpen ? " db-rc-open" : ""}`}
                            role="button"
                            tabIndex={0}
                            onClick={open}
                            onKeyDown={(e) => e.key === "Enter" && open()}
                          >
                            <div className="db-rc-top">
                              <span className="db-rc-from">
                                {isAnswer && <span className="db-cite">{citedIds.indexOf(r.id) + 1}</span>}
                                {r.from}
                              </span>
                              <span className="db-rc-date">{formatEmailDate(r.date)}</span>
                            </div>
                            <div className="db-rc-subj">{r.subject}</div>
                            {quotes.length > 0
                              ? <div className="db-rc-quote">“{quotes.join(" … ")}”</div>
                              : <div className="db-rc-snip">{r.snippet}</div>}
                            <div className="db-rc-foot">
                              {smartLabels.map((label) => (
                                <span key={label} className={`db-rc-tag db-label-${label}`}>
                                  {label}
                                </span>
                              ))}
                              {r.hasAttachment && (
                                <span className="db-rc-attach">📎</span>
                              )}
                              <span className="db-rc-open-hint">{isOpen ? "Reading ↑" : "Read →"}</span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                    );
                  })()}

                  {msg.suggestions && (
                    <div className="db-suggestions">
                      {msg.suggestions.map((s) => (
                        <span
                          key={s.label}
                          className="db-sug"
                          onClick={() => {
                            if (!s.query) {
                              setOpenEmailId(null);
                              setQuery("");
                              setTimeout(() => inputRef.current?.focus(), 0);
                            } else {
                              sendMessage(s.query, msg.activeEmailId);
                            }
                          }}
                        >
                          {s.label}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="db-bubble-foot">
                    <span className="db-bubble-ts">{msg.time}</span>
                  </div>
                </div>
                {msg.role === "user" && <div className="db-msg-avatar user-av">{userInitials}</div>}
              </div>
            ))}

            {typing && (
              <div className="db-msg-row">
                <div className="db-msg-avatar ai-av">
                  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                    <path d="M8 2l1.2 2.8L12 5.5l-2.2 2.1.6 3L8 9.2 5.6 10.6l.6-3L4 5.5l2.8-.7z" fill="#9B72CF" />
                  </svg>
                </div>
                <div className="db-bubble ai" style={{ padding: 0 }}>
                  <div className="db-typing">
                    <div className="db-tdot" />
                    <div className="db-tdot" />
                    <div className="db-tdot" />
                  </div>
                </div>
              </div>
            )}
          </div>
          )}

          <div className="db-input-bar">
            {openEmailResult && (
              <div className="db-reading-banner">
                <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden>
                  <rect x="1" y="1" width="10" height="10" rx="2" stroke="currentColor" strokeWidth="1.4"/>
                  <line x1="3" y1="4" x2="9" y2="4" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
                  <line x1="3" y1="6.5" x2="9" y2="6.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
                  <line x1="3" y1="9" x2="6" y2="9" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
                </svg>
                <span>Asking about: <strong>{openEmailResult.subject}</strong></span>
                <button type="button" className="db-reading-banner-close" onClick={() => setOpenEmailId(null)} aria-label="Stop reading this email">×</button>
              </div>
            )}
            <div className="db-input-wrap">
              <input
                ref={inputRef}
                type="text"
                placeholder={
                  openEmailResult
                    ? `Ask about "${openEmailResult.subject.slice(0, 40)}…"`
                    : canSearch
                    ? "Ask me anything about your emails..."
                    : "Connect Gmail to search your mail..."
                }
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") sendMessage();
                }}
                disabled={!canSearch}
              />
              <button className="db-send-btn" type="button" onClick={() => sendMessage()} disabled={sendDisabled}>
                <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
                  <path d="M13 7.5L2 2l2.5 5.5L2 13z" fill="white" />
                </svg>
              </button>
            </div>
            <div className="db-input-hint">results ranked by semantic similarity</div>
          </div>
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
            <div className="db-reader-empty">Could not load this email. Sherlock only covers the last 30 days.</div>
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
                    Mail Sherlock imports your last 30 days of email, newest first, and indexes it so you can search by meaning. A big inbox takes a few minutes, but you can start asking right away. After that, it checks for new mail every 10 minutes.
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
                    <span className="db-onboard-example">"emails about invoices from last month"</span>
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
