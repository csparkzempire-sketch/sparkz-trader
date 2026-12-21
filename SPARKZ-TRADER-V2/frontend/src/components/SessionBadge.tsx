import { useEffect, useState } from "react";
import { nextChange, SESSIONS, sessionState, untilText } from "./sessions";

const lagos = (t: Date, withDay = false) => t.toLocaleString("en-GB", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit",
  ...(withDay ? { weekday: "short" } : {}) });

const DOT: Record<string, string> = {
  highest: "bg-accent-up shadow-[0_0_10px_rgb(var(--c-up))]", high: "bg-accent-up", moderate: "bg-accent-warn",
  quiet: "bg-base-muted", closed: "bg-accent-down",
};
const WORD: Record<string, string> = { highest: "Highest activity", high: "High activity", moderate: "Moderate activity",
  quiet: "Quiet", closed: "Closed" };

/** Which forex session is on now, what that usually means, and what changes next (times in Lagos). */
export default function SessionBadge() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const id = setInterval(() => setNow(new Date()), 30_000); return () => clearInterval(id); }, []);
  const s = sessionState(now);
  const next = nextChange(now);
  const sameDay = next && lagos(next.at, true).slice(0, 3) === lagos(now, true).slice(0, 3);
  return (
    <section aria-label="Trading session" className="border border-base-border bg-base-panel/85 px-4 py-3 mb-5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="flex items-center gap-2.5 min-w-0">
          <span aria-hidden="true" className={`inline-block w-3 h-3 rounded-full ${DOT[s.activity]}`} />
          <span className="text-[11px] uppercase tracking-[0.14em] text-base-muted">Session now</span>
          <span className="font-semibold text-base">{s.label}</span>
          <span className="text-xs text-base-muted">· {WORD[s.activity]}</span>
        </div>
        <div className="flex flex-wrap gap-1.5" role="list" aria-label="Forex centres">
          {SESSIONS.map((x) => {
            const on = s.open.includes(x.name);
            return (
              <span key={x.name} role="listitem" title={`${x.name}: ${x.open}:00-${x.close}:00 local time, Monday to Friday`}
                className={`text-xs px-2 py-0.5 border ${on ? "border-accent-up/70 text-accent-up font-semibold" : "border-base-border text-base-muted"}`}>
                {x.name} {on ? "open" : "closed"}
              </span>
            );
          })}
          {s.goldBreak && <span className="text-xs px-2 py-0.5 border border-accent-warn text-accent-warn font-semibold">Gold break</span>}
        </div>
        <span className="ml-auto text-xs text-base-muted font-mono-nums">Lagos {lagos(now)}</span>
      </div>
      <p className="text-sm text-base-text/85 mt-2">{s.note}</p>
      {next && (
        <p className="text-xs text-base-muted mt-1">
          Next: <span className="text-base-text">{next.text}</span> in {untilText(now, next.at)} ({lagos(next.at, !sameDay)} Lagos)
        </p>
      )}
    </section>
  );
}
