import { toLocalDateStr } from "../dates";
import type { useChat } from "../useChat";
import Postmark from "./Postmark";

/** The server saves times in UTC without saying so. */
function timeOf(updatedAt: string): Date {
  return new Date(/Z|[+-]\d\d:\d\d$/.test(updatedAt) ? updatedAt : `${updatedAt}Z`);
}

/** The saved chats, under a postmark for each day. */
export default function HistoryPanel({ chat, onOpen }: { chat: ReturnType<typeof useChat>; onOpen: () => void }) {
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  const chats = chat.conversationList.map((c) => ({ ...c, at: timeOf(c.updated_at) })).sort((a, b) => b.at.getTime() - a.at.getTime());
  const groupOf = (at: Date) => ({ [toLocalDateStr(today)]: "Today", [toLocalDateStr(yesterday)]: "Yesterday" })[toLocalDateStr(at)] ?? "Earlier";

  return (
    <div className="db-sidebar-panel">
      {chats.length === 0 && <div className="db-side-empty">No chats yet</div>}
      {["Today", "Yesterday", "Earlier"].map((group) => {
        const inGroup = chats.filter((c) => groupOf(c.at) === group);
        const oldest = inGroup[inGroup.length - 1]?.at;
        return oldest && (
          <section key={group} className="db-history" aria-label={group}>
            <div className="db-history-head">
              <Postmark lines={[group === "Earlier" ? "since" : oldest.toLocaleDateString("en-US", { weekday: "short" }), String(oldest.getDate()), oldest.toLocaleDateString("en-US", { month: "short" })]} />
              <h3>{group}</h3>
              <span className="db-waves" />
            </div>
            {inGroup.map((c) => (
              <div key={c.id} className={`db-history-item${c.id === chat.activeConvId ? " active" : ""}`}>
                <button type="button" onClick={() => chat.openConversation(c.id).then(onOpen).catch(() => {})}>
                  <span>{c.title || "New chat"}</span>
                  <small>{group === "Earlier" ? c.at.toLocaleDateString("en-US", { month: "short", day: "numeric" }) : c.at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}</small>
                </button>
                <button type="button" className="db-history-del" onClick={() => chat.deleteConversation(c.id)} aria-label={`Delete the chat: ${c.title}`} title="Delete">×</button>
              </div>
            ))}
          </section>
        );
      })}
    </div>
  );
}
