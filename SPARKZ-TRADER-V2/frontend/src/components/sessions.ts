// The forex trading sessions, by each financial centre's own clock (so summer / winter time changes are automatic).
// Hours are the usual forex convention: Sydney 07-16, Tokyo 09-18, London 08-17, New York 08-17 local time, Monday to
// Friday. The forex week runs from Sunday 17:00 to Friday 17:00 New York time; gold also pauses daily 17:00-18:00
// New York time. Holidays are not included.

export type SessionName = "Sydney" | "Tokyo" | "London" | "New York";

export const SESSIONS: { name: SessionName; tz: string; open: number; close: number }[] = [
  { name: "Sydney", tz: "Australia/Sydney", open: 7, close: 16 },
  { name: "Tokyo", tz: "Asia/Tokyo", open: 9, close: 18 },
  { name: "London", tz: "Europe/London", open: 8, close: 17 },
  { name: "New York", tz: "America/New_York", open: 8, close: 17 },
];

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const fmt = new Map<string, Intl.DateTimeFormat>();

/** Weekday (0 = Sunday) and hour as a decimal, on the clock of `tz`. */
export function localClock(t: Date, tz: string): { day: number; hour: number } {
  let f = fmt.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", { timeZone: tz, weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    fmt.set(tz, f);
  }
  const p = Object.fromEntries(f.formatToParts(t).map((x) => [x.type, x.value]));
  return { day: DAYS.indexOf(p.weekday), hour: Number(p.hour) + Number(p.minute) / 60 };
}

/** The forex market as a whole: closed from Friday 17:00 to Sunday 17:00 New York time. */
export function forexOpen(t: Date): boolean {
  const { day, hour } = localClock(t, "America/New_York");
  if (day === 6) return false;
  if (day === 5 && hour >= 17) return false;
  if (day === 0 && hour < 17) return false;
  return true;
}

export function sessionOpen(s: (typeof SESSIONS)[number], t: Date): boolean {
  if (!forexOpen(t)) return false;
  const { day, hour } = localClock(t, s.tz);
  return day >= 1 && day <= 5 && hour >= s.open && hour < s.close;
}

/** Gold's daily pause, 17:00-18:00 New York time, Monday to Thursday. */
export function goldBreak(t: Date): boolean {
  const { day, hour } = localClock(t, "America/New_York");
  return day >= 1 && day <= 4 && hour >= 17 && hour < 18;
}

export type SessionState = {
  open: SessionName[];
  forexOpen: boolean;
  goldBreak: boolean;
  activity: "highest" | "high" | "moderate" | "quiet" | "closed";
  label: string;        // e.g. "London + New York overlap"
  note: string;         // what that usually means for trading
};

export function sessionState(t: Date): SessionState {
  const open = SESSIONS.filter((s) => sessionOpen(s, t)).map((s) => s.name);
  const fx = forexOpen(t);
  const has = (n: SessionName) => open.includes(n);
  let activity: SessionState["activity"], label: string, note: string;
  if (!fx) {
    activity = "closed"; label = "Weekend: forex closed";
    note = "Forex and gold are closed until Sunday evening. Crypto still trades.";
  } else if (has("London") && has("New York")) {
    activity = "highest"; label = "London + New York overlap";
    note = "Usually the busiest hours: the biggest moves and tightest spreads, and most US news comes out now.";
  } else if (has("Tokyo") && has("London")) {
    activity = "high"; label = "Tokyo + London overlap";
    note = "London is opening: volume picks up and moves often start here.";
  } else if (has("London")) {
    activity = "high"; label = "London session";
    note = "The largest forex centre: high volume, especially for EUR, GBP and gold.";
  } else if (has("New York")) {
    activity = "high"; label = "New York session";
    note = "US hours: USD pairs, gold and US indices move most. Activity fades after London closes.";
  } else if (has("Tokyo")) {
    activity = "moderate"; label = has("Sydney") ? "Sydney + Tokyo" : "Tokyo session";
    note = "Asian hours: JPY, AUD and NZD pairs are most active; gold is often in a range.";
  } else if (has("Sydney")) {
    activity = "quiet"; label = "Sydney session";
    note = "Usually the quietest hours: wider spreads and fewer clean moves.";
  } else {
    activity = "quiet"; label = "Between sessions";
    note = "No major centre is open: low volume and wider spreads.";
  }
  const gb = goldBreak(t);
  if (gb) note = "Gold is in its daily break (about 1 hour): no gold trading until it reopens. " + note;
  return { open, forexOpen: fx, goldBreak: gb, activity, label, note };
}

/** The next change (a session opening or closing, or the weekend closure), searched in 5-minute steps up to 3 days,
 * with plain words: "London closes", "Sydney opens", "Forex opens for the week". */
export function nextChange(t: Date): { at: Date; state: SessionState; text: string } | null {
  const now = sessionState(t);
  const key = (s: SessionState) => `${s.forexOpen}|${s.open.join(",")}`;
  const start = Math.ceil(t.getTime() / 300_000) * 300_000;
  for (let ms = start; ms <= t.getTime() + 3 * 86_400_000; ms += 300_000) {
    const s = sessionState(new Date(ms));
    if (key(s) === key(now)) continue;
    let text: string;
    if (now.forexOpen && !s.forexOpen) text = "Forex closes for the weekend";
    else if (!now.forexOpen && s.forexOpen) text = "Forex opens for the week";
    else {
      const opened = s.open.filter((n) => !now.open.includes(n));
      const closed = now.open.filter((n) => !s.open.includes(n));
      text = [...closed.map((n) => `${n} closes`), ...opened.map((n) => `${n} opens`)].join(", ");
    }
    return { at: new Date(ms), state: s, text };
  }
  return null;
}

export function untilText(from: Date, to: Date): string {
  const min = Math.max(0, Math.round((to.getTime() - from.getTime()) / 60_000));
  const d = Math.floor(min / 1440), h = Math.floor((min % 1440) / 60), m = min % 60;
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}
