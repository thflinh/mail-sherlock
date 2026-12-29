import { useEffect, useRef, useState } from "react";
import type { AgentMode, Citation, EmailResult } from "./types";
import { apiFetch } from "./api/http";
import { toLocalDateStr } from "./dates";
import { asSeen, type CaseMessage, type Prepared, type Saved, type WatchMessage } from "./prepared";

// A look-up of the server: what it is doing, and how to say that afterwards.
type Step = { text: string; done: string };

export type Message = {
  id: string;
  role: "user" | "ai";
  content: string;
  results?: EmailResult[];
  // How many emails fit, for a list. It can be more than the results: a list shows the newest 50.
  total?: number;
  steps?: Step[];
  mode?: AgentMode;
  citations?: Citation[];
  prepared?: Prepared[]; // drafts, and proposals that the user has to approve
  // Which emails this reply was about. The server's own format: the page only sends it back.
  context?: unknown;
  daily?: boolean; // the daily message, which Sherlock writes without a question
  watch?: WatchMessage; // and a message about a watch, which it writes after a sync
  case?: CaseMessage; // the same for a job application
  at: string;
  live?: boolean; // it came while the page was open, so it can be animated
  savedAt?: number; // when the server confirmed that it has it
};

// What Claude remembers of the chat: 3 questions and their replies. With 10 messages, more answers were wrong.
const REMEMBERED = 6;

// Claude needs a question before each reply, so it gets one before a message that Sherlock wrote by itself. The chat doesn't show it.
const DAILY_QUESTION = "What do I have to do?";
const WATCH_QUESTION = "Has anything come that I'm waiting for?";
const CASE_QUESTION = "Is there anything new about my applications?";

function newId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function initials(from: string): string {
  const name = from.split("@")[0].replace(/[._-]/g, " ");
  const parts = name.trim().split(/\s+/);
  return parts.length >= 2
    ? (parts[0][0] + parts[1][0]).toUpperCase()
    : name.slice(0, 2).toUpperCase();
}

// A citation's place in the reply text. Reply turns it into a button.
function addCitationMark(content: string, n: number): string {
  const text = content.trimEnd();
  const mark = `[^${n}]`;
  const marksAtEnd = /(\[\^\d+\])*$/.exec(text)![0];
  return marksAtEnd.includes(mark) ? content : text + mark + content.slice(text.length);
}

// The line breaks stay, because Claude copies the style of its earlier replies: without them, lists become one block.
function stripForApi(text: string): string {
  return text
    .replace(/\[\^\d+\]/g, "")
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/<[^>]+>/g, "")
    .replace(/[^\S\n]+/g, " ")
    .trim();
}

/** The daily message with a number at each thing it names, for Claude: without them, it counted "the second one" wrong. */
function numbered(text: string): string {
  let n = 0;
  return text.replace(/\*\*.+?\*\*/g, (thing) => `(${++n}) ${thing}`);
}

type Options = {
  setGmailEmail: (email: string) => void;
  openEmailId: string | null;
  showChat: () => void;
  onSyncStarted: () => void;
  saved: Saved;
};

/** The day a message was written, in the user's own time zone. */
export function dayOf(m: Message): string {
  return toLocalDateStr(new Date(m.at));
}

/** The last messages, and only from the user's today: in a reply from yesterday, "tomorrow" means another day. */
function remembered(messages: Message[]): Message[] {
  const today = toLocalDateStr(new Date());
  return messages.filter((m) => dayOf(m) === today).slice(-REMEMBERED);
}

/** The user's one chat: its messages, and sending a new one. ChatPanel shows them. */
export function useChat({ setGmailEmail, openEmailId, showChat, onSyncStarted, saved }: Options) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [typing, setTyping] = useState(false);
  const [repliesEnded, setRepliesEnded] = useState(0);
  const [repliesSaved, setRepliesSaved] = useState(0); // or tried to
  const [needsRefresh, setNeedsRefresh] = useState<false | "chat" | "daily">(false);
  const chatRef = useRef<HTMLDivElement>(null);
  const requestRef = useRef<AbortController | null>(null);
  const loadRef = useRef<AbortController | null>(null);

  /** Get the saved chat. The user can have written in another browser, or cleared the chat there. */
  function load() {
    const started = Date.now();
    loadRef.current?.abort();
    const request = new AbortController();
    loadRef.current = request;
    return apiFetch("/chat/history", { signal: request.signal })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d: { messages: Message[] }) => {
        // Show a new message about a watch or a case, but not while the user reads something older.
        const area = chatRef.current;
        const newest = d.messages[d.messages.length - 1];
        const atEnd = area && area.scrollHeight - area.scrollTop - area.clientHeight < 80;
        if (loaded && atEnd && (newest?.watch || newest?.case) && !messages.some((m) => m.id === newest.id)) scrollToReply();
        setMessages((prev) => {
          const saved = new Set(d.messages.map((m) => m.id));
          return [
            // One that is on the page stays the same object, so it isn't drawn again.
            ...d.messages.map((m) => prev.find((p) => p.id === m.id) ?? { ...m, savedAt: started }),
            // The server didn't know these when it answered.
            ...prev.filter((m) => !saved.has(m.id) && !(m.savedAt && m.savedAt < started)),
          ];
        });
      })
      .catch(() => {})
      .finally(() => {
        if (loadRef.current === request) setLoaded(true);
      });
  }

  // Save what is new after each reply, also a stopped or failed one. What couldn't be saved goes with the next reply.
  useEffect(() => {
    const saved = () => setRepliesSaved((n) => Math.max(n, repliesEnded));
    const unsaved = messages.filter((m) => !m.savedAt);
    if (!unsaved.length) return saved();
    apiFetch("/chat/history", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: unsaved.map(({ live: _live, ...m }) => m) }),
    }).then((r) => {
      if (r.ok) setMessages((prev) => prev.map((m) => (unsaved.some((u) => u.id === m.id) ? { ...m, savedAt: Date.now() } : m)));
    }).catch(() => {}).finally(saved);
  }, [repliesEnded]);

  // Get the chat, with today's daily message if it's time for it. During a reply this waits, so the message comes below it.
  const busy = typing || repliesSaved < repliesEnded;
  useEffect(() => {
    if (!needsRefresh || busy) return;
    setNeedsRefresh(false);
    if (needsRefresh === "chat") {
      load();
      return;
    }
    apiFetch("/chat/daily", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ utc_offset: -new Date().getTimezoneOffset() }),
    })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d: { wait: boolean }) => { if (d.wait) onSyncStarted(); })
      .catch(() => {})
      .finally(load);
  }, [needsRefresh, busy]);

  function scrollToBottom() {
    setTimeout(() => {
      chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" });
    }, 50);
  }

  /** The whole reply, or its start if it's too long for the screen: the newest emails of a list are there. */
  function scrollToReply() {
    setTimeout(() => {
      const area = chatRef.current;
      const reply = area?.lastElementChild as HTMLElement | null | undefined;
      if (area && reply) area.scrollTo({ top: reply.offsetTop - area.offsetTop - 14, behavior: "smooth" });
    }, 50);
  }

  /** `emailId` is the email the message is about. Without it, that's the open one. */
  async function send(msg: string, emailId?: string) {
    showChat();

    setMessages((prev) => [
      ...prev,
      { id: newId(), role: "user", content: msg, at: new Date().toISOString() },
    ]);
    scrollToBottom();
    setTyping(true);

    const earlier = remembered(messages);
    const historyForApi = [
      ...earlier.flatMap((m) => [
        ...(m.daily || m.watch || m.case ? [{ role: "user" as const, content: m.daily ? DAILY_QUESTION : m.watch ? WATCH_QUESTION : CASE_QUESTION }] : []),
        {
          role: m.role === "user" ? ("user" as const) : ("assistant" as const),
          content: m.role === "user" ? m.content : stripForApi(m.daily ? numbered(m.content) : m.content),
          // Claude doesn't see the page. Without this it wouldn't know what "yes, do it" is about.
          prepared: m.prepared?.map((p, _, all) => asSeen(p, all, saved)),
        },
      ]),
      { role: "user" as const, content: msg },
    ];

    const aiMsgId = newId();
    setMessages((prev) => [
      ...prev,
      { id: aiMsgId, role: "ai", content: "", at: new Date().toISOString(), live: true },
    ]);
    const request = new AbortController();
    requestRef.current = request;

    try {
      const res = await apiFetch("/chat", {
        method: "POST",
        signal: request.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: historyForApi,
          top_k: 5,
          active_email_id: emailId ?? openEmailId ?? undefined,
          // Lets "the second one" mean an email from the last results.
          context: [...earlier].reverse().find((m) => m.context)?.context,
          today: toLocalDateStr(new Date()),
          utc_offset: -new Date().getTimezoneOffset(),
        }),
      });
      if (!res.ok) throw new Error(`Server error ${res.status}`);
      if (!res.body) throw new Error("No response body");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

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

          if (payload.type === "status") {
            const step = { text: payload.text as string, done: payload.done as string };
            setMessages((prev) =>
              prev.map((m) => (m.id === aiMsgId ? { ...m, steps: [...(m.steps ?? []), step], content: "", citations: undefined } : m)),
            );
            scrollToBottom();
          } else if (payload.type === "meta") {
            const rawResults = (payload.results as unknown[]) ?? [];
            const results: EmailResult[] = rawResults.map((r) => {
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
                isUnread: row.isUnread,
                hasAttachment: row.hasAttachment,
                tags: row.tags,
                initials: initials(sender),
                avatarBg: "#F0C4DC",
                avatarColor: "#72243E",
              };
            });
            const mode = payload.mode as AgentMode;
            if (payload.gmailAuthEmail) {
              setGmailEmail(payload.gmailAuthEmail as string);
            } else if (Array.isArray(payload.accounts) && (payload.accounts as string[])[0]) {
              setGmailEmail((payload.accounts as string[])[0]);
            }
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsgId
                  ? { ...m, mode, context: payload.context ?? undefined, total: (payload.total as number | null) ?? undefined, results: results.length > 0 && mode !== "chitchat" ? results : undefined }
                  : m,
              ),
            );
          } else if (payload.type === "token") {
            const chunk = payload.text as string;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsgId
                  ? { ...m, content: m.content + chunk }
                  : m,
              ),
            );
            scrollToBottom();
          } else if (payload.type === "citation") {
            const citation = payload as unknown as Citation;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsgId
                  ? { ...m, content: addCitationMark(m.content, citation.n), citations: [...(m.citations ?? []), citation] }
                  : m,
              ),
            );
          } else if (payload.type === "prepared") {
            const item = payload.item as Prepared;
            setMessages((prev) => prev.map((m) => (m.id === aiMsgId ? { ...m, prepared: [...(m.prepared ?? []), item] } : m)));
          } else if (payload.type === "error") {
            throw new Error(String(payload.detail));
          } else if (payload.type === "done") {
            setMessages((prev) =>
              prev.map((m) => (m.id === aiMsgId ? { ...m, context: payload.context ?? m.context } : m)),
            );
          }
        }
      }
    } catch (err) {
      const detail = request.signal.aborted ? "Stopped." : err instanceof Error ? err.message : "Something went wrong. Please try again.";
      setMessages((prev) =>
        prev.map((m) =>
          m.id === aiMsgId
            ? { ...m, content: m.content ? `${m.content}… ${detail}` : detail }
            : m,
        ),
      );
    } finally {
      setTyping(false);
      setRepliesEnded((n) => n + 1);
      scrollToReply();
    }
  }

  /** The server stops too, so the rest of the reply isn't paid for. */
  function stop() {
    requestRef.current?.abort();
  }

  /** Delete the chat, here and in every other browser. Throws if that didn't work. */
  async function clearChat() {
    stop();
    loadRef.current?.abort(); // its answer could bring the messages back
    setMessages([]);
    try {
      const res = await apiFetch("/chat/history", { method: "DELETE" });
      if (!res.ok) throw new Error(`Server error ${res.status}`);
    } finally {
      load(); // also if it worked: an answer from before it can have brought the messages back
    }
  }

  return {
    messages, loaded, typing, chatRef, send, stop, clearChat,
    refresh: () => setNeedsRefresh("daily"),
    // Only what is new. The daily message waits until the user is here, because this also runs in the background.
    refreshMessages: () => setNeedsRefresh((now) => now || "chat"),
  };
}
