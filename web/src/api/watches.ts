import { apiFetch } from "./http";

/** An email the user expects. Sherlock looks for it in new mail while it is running. */
export interface Watch {
  id: string;
  what: string;
  every: boolean; // tell the user about every such email, not only the first
  status: "running" | "found" | "stopped" | "over"; // over: its 30 days have passed
  started_at: string;
  ends_at: string; // of its 30 days
  ended_at: string | null; // null while it is running
  checked_at: string | null; // when all new mail was last compared with it
  proposal_id: string; // the proposal in the chat that it comes from
  news: WatchEvent[]; // the oldest first
}

/** An email that the user was told about. The subject and the sender are null once the email is no longer stored. */
export interface WatchEvent {
  email_id: string;
  fit: "clear" | "maybe" | "other";
  at: string;
  subject: string | null;
  sender: string | null;
}

/** "limit": the user already has as many as can run. */
export type WatchProblem = "limit" | null;

export async function getWatches(): Promise<Watch[]> {
  const res = await apiFetch("/watches");
  if (!res.ok) throw new Error(`Failed to load what you're waiting for (${res.status})`);
  return ((await res.json()) as { watches: Watch[] }).watches;
}

async function send(method: string, path: string, body: unknown): Promise<WatchProblem> {
  const res = await apiFetch(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) throw new Error(`Failed to save (${res.status})`);
  return ((await res.json()) as { problem: WatchProblem }).problem;
}

/** `since` is when Sherlock looked for the email and it wasn't there. */
export function startWatch(proposal: { id: string; what: string; every: boolean; since: string }): Promise<WatchProblem> {
  return send("POST", "/watches", { proposal_id: proposal.id, what: proposal.what, every: proposal.every, since: proposal.since });
}

/** Stop it, or let one that has ended go on for another 30 days. */
export function changeWatch(id: string, running: boolean): Promise<WatchProblem> {
  return send("PATCH", `/watches/${id}`, { running });
}
