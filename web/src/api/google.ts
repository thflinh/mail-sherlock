import { apiFetch } from "./http";

/** lost: the user turned it on, but Sherlock may not open the calendar anymore. */
export type GoogleState = "off" | "on" | "lost";
/** google: Google didn't answer, or said no for another reason. */
export type GoogleProblem = "off" | "lost" | "google";

export interface GoogleEvent {
  id: string;
  title: string;
  start: string; // with its time zone
  end: string;
}

const WHY: Record<GoogleProblem, string> = {
  google: "Google didn't answer. You can make the change there yourself.",
  lost: "Sherlock can't open your Google Calendar anymore. You can connect it again in the settings.",
  off: "Google Calendar is off in the settings. You can make the change there yourself.",
};

/** For the answer to a changed event. Sherlock's own calendar has the change in any case, so this isn't an error. */
export function tellIfGoogleMissedIt({ googleProblem }: { googleProblem?: GoogleProblem }): void {
  if (googleProblem) window.alert(`Sherlock's calendar has this change, but Google Calendar doesn't.\n\n${WHY[googleProblem]}`);
}

/** What the user's Google Calendar has in the hour after `start`. */
export async function getSameTime(start: Date): Promise<{ events: GoogleEvent[]; googleProblem?: GoogleProblem }> {
  const res = await apiFetch(`/google-calendar?${new URLSearchParams({ start: start.toISOString() })}`);
  if (!res.ok) throw new Error(`Failed to load (${res.status})`);
  return res.json();
}

/** Turning it on goes to Google's page if the permission is missing. */
export async function setGoogleCalendar(on: boolean): Promise<void> {
  const res = await apiFetch("/google-calendar", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on }) });
  if (!res.ok) throw new Error(`Failed to save (${res.status})`);
  if ((await res.json()).problem) window.location.href = "/auth/login?calendar=1";
}
