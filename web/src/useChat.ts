import { useEffect, useRef, useState } from "react";
import type { AgentMode, Citation, EmailResult } from "./types";
import { apiFetch } from "./api/http";
import { toLocalDateStr } from "./dates";

type Suggestion = { label: string; query: string };

export type Message = {
  id: number;
  role: "user" | "ai";
  content: string;
  results?: EmailResult[];
  // How many emails fit, for a list. It can be more than the results: a list shows the newest 50.
  total?: number;
  // What the server is doing. It stands in place of the reply until its text comes.
  status?: string;
  suggestions?: Suggestion[];
  mode?: AgentMode;
  citations?: Citation[];
  activeEmailId?: string;
  // Which emails this reply was about. The server's own format: the page only sends it back.
  context?: unknown;
  time: string;
};

type SavedMessage = Pick<Message, "content" | "time" | "results" | "total" | "mode" | "citations" | "context"> & { role: string };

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

function nowTime() {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// A citation's place in the reply text. ChatPanel turns it into a button.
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

type Options = {
  statusLoaded: boolean;
  primaryEmail: string | null;
  setGmailEmail: (email: string) => void;
  openEmailId: string | null;
  setOpenEmailId: (id: string | null) => void;
  showChat: () => void;
};

/** The messages of the open chat, sending a new one, and the saved chats. ChatPanel shows them. */
export function useChat({ statusLoaded, primaryEmail, setGmailEmail, openEmailId, setOpenEmailId, showChat }: Options) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [typing, setTyping] = useState(false);
  const [activeConvId, setActiveConvId] = useState(newConvId);
  const [repliesDone, setRepliesDone] = useState(0);
  const [conversationList, setConversationList] = useState<{ id: string; title: string; updated_at: string }[]>([]);
  const chatRef = useRef<HTMLDivElement>(null);
  const msgIdRef = useRef(0);
  const historyLoadedRef = useRef(false);

  function fromSaved(saved: SavedMessage[]): Message[] {
    return saved.map((m) => ({
      id: ++msgIdRef.current,
      role: m.role === "user" ? ("user" as const) : ("ai" as const),
      content: m.content,
      time: m.time ?? "",
      results: m.results,
      total: m.total,
      mode: m.mode,
      citations: m.citations,
      context: m.context,
    }));
  }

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
      .then((d: { conv_id?: string | null; messages?: SavedMessage[]; conversations?: { id: string; title: string; updated_at: string }[] }) => {
        const saved = d.messages ?? [];
        if (d.conv_id) setActiveConvId(d.conv_id);
        setConversationList(d.conversations ?? []);
        if (saved.length === 0) {
          setMessages([greeting]);
        } else {
          setMessages(fromSaved(saved));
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
        messages: messages.map((m) => ({ role: m.role, content: m.content, time: m.time, results: m.results, total: m.total, mode: m.mode, citations: m.citations, context: m.context })),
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
      if (area && reply) area.scrollTo({ top: reply.offsetTop - area.offsetTop, behavior: "smooth" });
    }, 50);
  }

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

  /** `emailId` is the email the message is about. Without it, that's the open one. */
  async function send(msg: string, emailId?: string | null) {
    const currentEmailId = emailId !== undefined ? emailId : openEmailId;
    showChat();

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
          utc_offset: -new Date().getTimezoneOffset(),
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
          } else if (payload.type === "status") {
            citesAnEmail = false;
            setMessages((prev) =>
              prev.map((m) => (m.id === aiMsgId ? { ...m, status: payload.text as string, content: "", citations: undefined } : m)),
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
                  ? { ...m, mode: metaMode, context: payload.context ?? undefined, total: (payload.total as number | null) ?? undefined, results: metaResults.length > 0 && metaMode !== "chitchat" ? metaResults : undefined }
                  : m,
              ),
            );
          } else if (payload.type === "token") {
            const chunk = payload.text as string;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsgId
                  ? { ...m, status: undefined, content: (m.content === "..." ? "" : m.content) + chunk }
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
                { label: "Try: invoice or receipt", query: "invoice or receipt" },
                { label: "Search by sender", query: `emails from "${msg}"` },
                { label: "New search", query: "" },
              ];
            } else {
              suggestions = [
                { label: "Filter attachments", query: "Show only emails with attachments" },
                { label: "Narrow by date", query: "Emails from the last week" },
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
            ? { ...m, status: undefined, content: m.content && m.content !== "..." ? `${m.content}… ${detail}` : detail }
            : m,
        ),
      );
    } finally {
      setTyping(false);
      scrollToReply();
    }
  }

  function clearChat() {
    const name = primaryEmail ? primaryEmail.split("@")[0].split(".")[0] : null;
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

  async function openConversation(convId: string) {
    if (convId === activeConvId) {
      showChat();
      chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" });
      return;
    }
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

  return { messages, typing, chatRef, activeConvId, conversationList, send, clearChat, openConversation, deleteConversation, openEmailWithContext };
}
