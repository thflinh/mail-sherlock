import { useEffect, useRef, useState } from "react";
import type { AgentMode, Citation, EmailResult } from "./types";
import { apiFetch } from "./api/http";
import { toLocalDateStr } from "./dates";

// A look-up of the server: what it is doing, and how to say that afterwards.
type Step = { text: string; done: string };

export type Message = {
  id: number;
  role: "user" | "ai";
  content: string;
  results?: EmailResult[];
  // How many emails fit, for a list. It can be more than the results: a list shows the newest 50.
  total?: number;
  steps?: Step[];
  mode?: AgentMode;
  citations?: Citation[];
  // Which emails this reply was about. The server's own format: the page only sends it back.
  context?: unknown;
  at?: string;
  time?: string; // instead of `at`, in chats saved before December 26, 2026
  live?: boolean; // it came while the page was open, so it can be animated
};

// What Claude remembers of the chat: 3 questions and their replies. With 10 messages, more answers were wrong.
const REMEMBERED = 6;

type SavedMessage = Omit<Message, "id" | "role" | "live"> & { role: string };

function newConvId(): string {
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

type Options = {
  statusLoaded: boolean;
  setGmailEmail: (email: string) => void;
  openEmailId: string | null;
  showChat: () => void;
};

/** The last messages, and only from the user's today: in a reply from yesterday, "tomorrow" means another day. */
function remembered(messages: Message[]): Message[] {
  const today = toLocalDateStr(new Date());
  return messages.filter((m) => m.at && toLocalDateStr(new Date(m.at)) === today).slice(-REMEMBERED);
}

/** The messages of the open chat, sending a new one, and the saved chats. ChatPanel shows them. */
export function useChat({ statusLoaded, setGmailEmail, openEmailId, showChat }: Options) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [typing, setTyping] = useState(false);
  const [activeConvId, setActiveConvId] = useState(newConvId);
  const [repliesDone, setRepliesDone] = useState(0);
  const [conversationList, setConversationList] = useState<{ id: string; title: string; updated_at: string }[]>([]);
  const chatRef = useRef<HTMLDivElement>(null);
  const msgIdRef = useRef(0);
  const historyLoadedRef = useRef(false);
  const requestRef = useRef<AbortController | null>(null);

  function fromSaved(saved: SavedMessage[]): Message[] {
    // Older chats start with a greeting.
    return saved.slice(saved.findIndex((m) => m.role === "user")).map((m) => ({ ...m, id: ++msgIdRef.current, role: m.role === "user" ? "user" : "ai" }));
  }

  useEffect(() => {
    if (!statusLoaded || historyLoadedRef.current) return;
    historyLoadedRef.current = true;
    apiFetch("/chat/history")
      .then((r) => r.json())
      .then((d: { conv_id?: string | null; messages?: SavedMessage[]; conversations?: { id: string; title: string; updated_at: string }[] }) => {
        const saved = d.messages ?? [];
        if (d.conv_id) setActiveConvId(d.conv_id);
        setConversationList(d.conversations ?? []);
        setMessages(fromSaved(saved));
      })
      .catch(() => {})
      .finally(() => setLoaded(true));
  }, [statusLoaded]);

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
        messages: messages.map(({ id: _id, live: _live, ...saved }) => saved),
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
      { id: ++msgIdRef.current, role: "user", content: msg, at: new Date().toISOString() },
    ]);
    scrollToBottom();
    setTyping(true);

    const earlier = remembered(messages);
    const historyForApi = [
      ...earlier.map((m) => ({
        role: m.role === "user" ? ("user" as const) : ("assistant" as const),
        content: m.role === "user" ? m.content : stripForApi(m.content),
      })),
      { role: "user" as const, content: msg },
    ];

    const aiMsgId = ++msgIdRef.current;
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
          } else if (payload.type === "error") {
            throw new Error(String(payload.detail));
          } else if (payload.type === "done") {
            setMessages((prev) =>
              prev.map((m) => (m.id === aiMsgId ? { ...m, context: payload.context ?? m.context } : m)),
            );
            setRepliesDone((n) => n + 1);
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
      scrollToReply();
    }
  }

  /** The server stops too, so the rest of the reply isn't paid for. */
  function stop() {
    requestRef.current?.abort();
  }

  function clearChat() {
    stop();
    setActiveConvId(newConvId());
    setMessages([]);
  }

  async function openConversation(convId: string) {
    if (convId === activeConvId) {
      showChat();
      chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" });
      return;
    }
    stop();
    const d: { messages?: SavedMessage[] } = await apiFetch(`/chat/history/${convId}`).then((r) => r.json());
    setActiveConvId(convId);
    showChat();
    setMessages(fromSaved(d.messages ?? []));
    scrollToBottom();
  }

  async function deleteConversation(convId: string) {
    try {
      await apiFetch(`/chat/history/${convId}`, { method: "DELETE" });
    } catch { /* keep UI stable */ }
    setConversationList((prev) => prev.filter((c) => c.id !== convId));
    if (activeConvId === convId) clearChat();
  }

  return { messages, loaded, typing, chatRef, activeConvId, conversationList, send, stop, clearChat, openConversation, deleteConversation };
}
