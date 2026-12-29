import type { DraftItem } from "../prepared";
import { apiFetch } from "./http";

export type DraftProblem = "permission" | "reconnect" | "gone" | "gmail";

/** Saves a reply from the chat as a draft in its conversation in Gmail. Returns what went wrong, or null. */
export async function saveInGmail({ id, account, email_id, text }: Pick<DraftItem, "id" | "account" | "email_id" | "text">): Promise<DraftProblem | null> {
  const res = await apiFetch("/drafts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, account, email_id, text }),
  });
  if (!res.ok) throw new Error(`Failed to save (${res.status})`);
  return (await res.json()).problem;
}
