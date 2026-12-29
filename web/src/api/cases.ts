import type { DraftItem } from "../prepared";
import { apiFetch } from "./http";

export type Stage = "applied" | "assessment" | "interview" | "offer" | "closed";
export type Reason = "rejected" | "withdrawn" | "accepted" | "no_answer" | "completed"; // why a case is closed

/** One thing that happened, in Sherlock's words. */
export interface CaseNews {
  at: string; // when the email was sent, or when the user added it
  change: "moved" | "canceled" | "done" | null;
  says: string;
  due: string | null; // YYYY-MM-DD
  time: string | null; // HH:MM
  sender: string | null; // the address, "you", or null if the user added it here
  email_id: string | null; // null if there is no email, or the user deleted it in Gmail
}

export interface CaseLine extends CaseNews {
  id: string;
  thread_id: string | null;
  was: { due: string; time: string | null } | null; // the date it changed
  by_user: boolean;
}

/** One job application. The stage and the next date follow from its lines. */
export interface Case {
  id: string;
  company: string;
  role: string;
  stage: Stage;
  reason: Reason | null;
  lines: CaseLine[]; // the newest first
  next: { what: string; due: string | null; time: string | null; task_id: string | null } | null;
  events: { id: string; title: string; date: string; time: string | null }[]; // in the calendar with the old date. This is the new one
  quiet_days: number | null; // without news. Null if that isn't worth a word
  person: string | null; // who could be asked then
  ask_to_close: boolean;
}

/** News that Sherlock isn't sure about. Nothing changes until the user answers. */
export interface CaseQuestion {
  id: string;
  reason: "which" | "sender" | "reopen";
  company: string; // as the emails say it
  role: string;
  news: CaseNews[];
  cases: { id: string; company: string; role: string }[]; // that it could belong to
}

export interface CaseList {
  on: boolean;
  unchecked: number; // emails that still have to be read
  questions: CaseQuestion[];
  cases: Case[]; // the one with the newest news first
}

export type CaseDraft = Pick<DraftItem, "id" | "account" | "email_id" | "to" | "text">;
export type CaseDraftProblem = "nobody" | "reconnect" | "limit" | "claude";

async function send(method: string, path: string, body?: unknown): Promise<Response> {
  const res = await apiFetch(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) throw new Error(`Failed to save (${res.status})`);
  return res;
}

export async function getCases(): Promise<CaseList> {
  const res = await apiFetch("/cases");
  if (!res.ok) throw new Error(`Failed to load your cases (${res.status})`);
  return (await res.json()) as CaseList;
}

export const setCases = (on: boolean): Promise<unknown> => send("PUT", "/cases/setting", { on });

export const addCase = (company: string, role: string): Promise<unknown> => send("POST", "/cases", { company, role });

/** "open" takes back what closed the case. */
export const changeCase = (id: string, change: { stage: "completed" | "no_answer" | "open" } | { keep_open: true }): Promise<unknown> =>
  send("PATCH", `/cases/${id}`, change);

export const deleteCase = (id: string): Promise<unknown> => send("DELETE", `/cases/${id}`);

/** `answer` is the ID of a case, "new", or "none" if it isn't about an application. */
export const answerQuestion = (id: string, answer: string): Promise<unknown> => send("POST", `/cases/questions/${id}`, { answer });

/** An email that asks how the application is going. Nothing is saved or sent. */
export async function writeCaseDraft(id: string): Promise<{ draft: CaseDraft | null; problem: CaseDraftProblem | null }> {
  return (await send("POST", `/cases/${id}/draft`)).json();
}
