// Days without a clock time are "YYYY-MM-DD" in the user's own time zone.

export function parseLocalDate(dateStr: string): Date {
  const [y, m, d] = dateStr.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function toLocalDateStr(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/** The day of a task or an event, with its time if it has one: "Wed, Jan 6 · 14:30". */
export function formatDay(dateStr: string, time: string | null | undefined): string {
  const day = parseLocalDate(dateStr).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  return time ? `${day} · ${time}` : day;
}

/** "Today", "Yesterday", or a day like "Wed, Dec 23". */
export function nameOfDay(dateStr: string): string {
  const now = new Date();
  if (dateStr === toLocalDateStr(now)) return "Today";
  if (dateStr === toLocalDateStr(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1))) return "Yesterday";
  return parseLocalDate(dateStr).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

/** "just now", "4 min ago", "3h ago", or the date. */
export function ago(d: Date): string {
  const sec = Math.floor((Date.now() - d.getTime()) / 1000);
  if (sec < 45) return "just now";
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} min ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  return d.toLocaleDateString();
}

/** When an email was sent, for example "Dec 25, 3:10 PM". */
export function formatEmailDate(raw: string): string {
  const at = new Date(raw);
  if (isNaN(at.getTime())) return raw;
  return at.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

/** An email's time if it came today, its weekday in the last 6 days, or its date: "3:10 PM", "Thu", "Dec 14". */
export function formatShortDate(raw: string | undefined): string {
  const at = new Date(raw ?? "");
  if (isNaN(at.getTime())) return "";
  const today = new Date();
  const days = Math.round((new Date(today).setHours(0, 0, 0, 0) - new Date(at).setHours(0, 0, 0, 0)) / 86400000);
  if (days === 0) return at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  return at.toLocaleDateString("en-US", days > 0 && days < 7 ? { weekday: "short" } : { month: "short", day: "numeric" });
}
