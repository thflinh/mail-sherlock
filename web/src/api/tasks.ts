import { apiFetch } from "./http";

export type TaskStatus = "open" | "done" | "removed";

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
  // Only for "waiting": who the user asked, and how many days ago.
  to?: string[];
  days?: number;
  case?: { id: string; company: string } | null; // the job application it belongs to
}

export interface TaskList {
  on: boolean;
  unchecked: number; // emails that still have to be checked
  tasks: Task[]; // only open ones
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
