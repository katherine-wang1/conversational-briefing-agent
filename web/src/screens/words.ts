/** Small copy helpers: the parked screens read like a sentence, not a dashboard. */

const NUMBERS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve"];

/** 6 -> "Six"; larger numbers stay numeric. */
export function spokenCount(n: number): string {
  return NUMBERS[n] ?? String(n);
}

/** Seconds -> "about four minutes", "under a minute". */
export function spokenMinutes(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds)) return "";
  const min = Math.round(seconds / 60);
  if (seconds < 50) return "under a minute";
  if (min <= 1) return "about a minute";
  const word = NUMBERS[min]?.toLowerCase() ?? String(min);
  return `about ${word} minutes`;
}

/** "2026-11-27" -> "Friday, November 27" (local date of the brief; today when missing). */
export function longDate(isoDate?: string | null): string {
  const d = isoDate ? new Date(`${isoDate}T12:00:00`) : new Date();
  if (Number.isNaN(d.getTime())) return isoDate ?? "";
  return d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
}

/** "Good morning" / "Good afternoon" / "Good evening". */
export function greeting(now = new Date()): string {
  const h = now.getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

/** "Kate Wang" -> "Kate"; empty or missing -> "". */
export function firstName(displayName?: string | null): string {
  return (displayName ?? "").trim().split(/\s+/)[0] ?? "";
}
