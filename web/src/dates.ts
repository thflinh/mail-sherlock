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

/** "Today", "Yesterday", or a day like "Wed, Dec 23". */
export function nameOfDay(dateStr: string): string {
  const now = new Date();
  if (dateStr === toLocalDateStr(now)) return "Today";
  if (dateStr === toLocalDateStr(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1))) return "Yesterday";
  return parseLocalDate(dateStr).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

/** An email's date, for example "Dec 25, 2026". */
export function formatEmailDate(raw: string | undefined): string {
  if (!raw) return "";
  try {
    const d = new Date(raw);
    if (isNaN(d.getTime())) return raw;
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  } catch {
    return raw;
  }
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
