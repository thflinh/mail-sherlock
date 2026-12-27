import { apiFetch } from "./http";

export type LearnProblem = "few" | "reconnect" | "gmail" | "claude" | "limit";

/** Saves how the user writes, for drafts. An empty note deletes the saved one. */
export async function saveStyleNote(note: string): Promise<void> {
  const res = await apiFetch("/style", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note }),
  });
  if (!res.ok) throw new Error(`Failed to save (${res.status})`);
}

/** A note about how the user writes, from emails they sent, or what went wrong. It isn't saved. */
export async function learnStyleNote(): Promise<{ note: string; problem: null } | { note: null; problem: LearnProblem }> {
  const res = await apiFetch("/style/learn", { method: "POST" });
  if (!res.ok) throw new Error(`Failed to learn (${res.status})`);
  return res.json();
}
