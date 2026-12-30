import { apiFetch } from "./http";

export type TaskStatus = "open" | "done" | "removed";

/** One of the emails behind a task. The sender is "you" if the user's own email closed or moved it. */
export interface TaskEmail {
  id: string;
  sender: string;
  stored: boolean; // whether the page can still open it
}

export interface Task {
  id: string;
  kind: "task" | "appointment" | "waiting";
  what: string;
  why: string | null;
  due: string | null; // YYYY-MM-DD
  time: string | null; // HH:MM
  quote: string;
  sender: string;
  email_id: string;
  emails: (TaskEmail & { subject: string })[]; // all it comes from, first the one above
  moved: { due: string; time: string | null; email: TaskEmail } | null; // the date before, and the email that changed it
  question: { email: TaskEmail; quote: string } | null; // someone else's email says that it's over, so the user decides
  // Only for "waiting": who the user asked, and how many days ago.
  to?: string[];
  days?: number;
  case?: { id: string; company: string } | null; // the job application it belongs to
}

/** What was closed in the last 7 days. */
export interface DoneTask {
  id: string;
  kind: Task["kind"];
  what: string;
  due: string | null;
  time: string | null;
  at: string; // when it was closed
  email: TaskEmail | null; // why Sherlock closed it, or null if the user ticked it
}

export interface TaskList {
  on: boolean;
  unchecked: number; // emails that still have to be checked
  tasks: Task[]; // only open ones
  done: DoneTask[]; // the newest first
  closed: { id: string; status: "done" | "removed" }[]; // the others that are still stored
}

export interface DailySetting {
  on: boolean;
  days: "all" | "weekdays";
}

export async function getTasks(): Promise<TaskList> {
  const res = await apiFetch("/tasks");
  if (!res.ok) throw new Error(`Failed to load tasks (${res.status})`);
  return (await res.json()) as TaskList;
}

async function send(method: string, path: string, body: unknown): Promise<void> {
  const res = await apiFetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`Failed to save (${res.status})`);
}

export function setTaskFinding(on: boolean): Promise<void> {
  return send("PUT", "/tasks/setting", { on });
}

export function setDailyMessage(setting: DailySetting): Promise<void> {
  return send("PUT", "/chat/daily/setting", setting);
}

export function setTaskStatus(id: string, status: TaskStatus): Promise<void> {
  return send("PATCH", `/tasks/${id}`, { status });
}

/** The email in its question is wrong: the task isn't over. A "Yes" is the same as the tick. */
export function keepTaskOpen(id: string, emailId: string): Promise<void> {
  return send("POST", `/tasks/${id}/not-over`, { email_id: emailId });
}

/** Give a task the date back that it had before Sherlock moved it. */
export function moveTaskBack(id: string): Promise<void> {
  return send("POST", `/tasks/${id}/move-back`, {});
}
