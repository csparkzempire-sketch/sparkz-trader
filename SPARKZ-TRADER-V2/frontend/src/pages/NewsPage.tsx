import { useCallback, useEffect, useMemo, useState } from "react";
import { ErrorBox, Page, PageHeader, Panel } from "../components/ui";
import { Dict, get, post } from "../services/api";
import NewsIntelPanel from "./NewsIntelPanel";
import NewsPerfPanel from "./NewsPerfPanel";

// ------------------------------------------------------------------ helpers
const SECTIONS: [string, string][] = [["intel", "AI news intelligence"], ["perf", "AI news performance"], ["overview", "News overview"], ["calendar", "Economic calendar"], ["gold", "Gold market intelligence"],
  ["feed", "Live financial news"], ["ai", "AI news analysis"], ["alerts", "News alerts"], ["settings", "News settings"]];
const WHEN: [string, string][] = [["today", "Today"], ["tomorrow", "Tomorrow"], ["this_week", "This week"], ["next_week", "Next week"], ["recent", "Recently released"]];
const IMPACTS = ["High", "Medium", "Low"];
const CURS = ["USD", "EUR", "GBP", "JPY", "CNY"];
const TZS = ["Africa/Lagos", "Africa/Accra", "Africa/Nairobi", "Africa/Johannesburg", "Europe/London", "Europe/Berlin", "America/New_York", "Asia/Dubai", "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "UTC"];
const IMPACT_CLS: Record<string, string> = { High: "bg-[#e5484d]", Medium: "bg-[#f5a524]", Low: "bg-[#3fb950]", Holiday: "bg-base-border" };
const MODE_CLS: Record<string, string> = { NORMAL: "text-accent-up border-accent-up/50", CAUTION: "text-accent-warn border-accent-warn/60", RESTRICTED: "text-accent-down border-accent-down/70" };

function fmtTime(iso: string | null | undefined, tz: string, withDate = true): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return new Intl.DateTimeFormat(undefined, { timeZone: tz, hour: "2-digit", minute: "2-digit", hour12: false,
    ...(withDate ? { weekday: "short", day: "numeric", month: "short" } : {}) }).format(d);
}
function tzShort(tz: string): string {
  try { return new Intl.DateTimeFormat("en", { timeZone: tz, timeZoneName: "short" }).formatToParts(new Date()).find((p) => p.type === "timeZoneName")?.value ?? tz; }
  catch { return tz; }
}
function countdown(iso: string | null | undefined, now: number): string {
  if (!iso) return "";
  let s = Math.round((new Date(iso).getTime() - now) / 1000);
  const past = s < 0; s = Math.abs(s);
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  const t = d > 0 ? `${d}d ${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}`
    : `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}`;
  return past ? `${t} ago` : t;
}
function ago(iso: string | null | undefined, now: number): string {
  if (!iso) return "never";
  const m = Math.round((now - new Date(iso).getTime()) / 60000);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
}
function useNow(ms = 1000): number {
  const [n, setN] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setN(Date.now()), ms); return () => clearInterval(t); }, [ms]);
  return n;
}
function Impact({ i }: { i: string }) {
  return <span className="inline-flex items-center gap-1.5 text-xs"><span className={`w-2.5 h-2.5 rounded-full ${IMPACT_CLS[i] ?? "bg-base-border"}`} />{i === "High" ? "HIGH" : i === "Medium" ? "MEDIUM" : i === "Low" ? "LOW" : i}</span>;
}
function Val({ v, na = "n/a" }: { v: string | null | undefined; na?: string }) {
  return v ? <span className="font-mono-nums">{v}</span> : <span className="text-base-muted text-xs">{na}</span>;
}
function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return <button onClick={onClick} className={`px-2.5 py-1 text-xs border ${on ? "bg-accent-brand text-white border-accent-brand" : "border-base-border text-base-muted hover:text-base-text"}`}>{children}</button>;
}
function Tag({ children, tone = "" }: { children: React.ReactNode; tone?: string }) {
  return <span className={`text-[10px] uppercase tracking-wider border px-1.5 py-0.5 ${tone || "border-base-border text-base-muted"}`}>{children}</span>;
}
function Label({ children }: { children: React.ReactNode }) {
  return <span className="text-[10px] uppercase tracking-wider border border-accent-warn/60 text-accent-warn px-1.5 py-0.5">{children}</span>;
}

// ------------------------------------------------------------------ page
export default function NewsPage() {
  const [tab, setTab] = useState(() => { try { return localStorage.getItem("sparkz-news-tab") ?? "intel"; } catch { return "overview"; } });
  const [ov, setOv] = useState<Dict | null>(null);
  const [prefs, setPrefs] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const now = useNow();
  const tz: string = prefs?.display?.timezone ?? "Africa/Lagos";

  const load = useCallback(async () => {
    try { const [o, p] = await Promise.all([get("/api/news/overview"), get("/api/news/prefs")]); setOv(o); setPrefs(p); setErr(null); }
    catch (e) { setErr((e as Error).message); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 30_000); return () => clearInterval(t); }, [load]);
  useEffect(() => { try { localStorage.setItem("sparkz-news-tab", tab); } catch { /* */ } }, [tab]);

  return (
    <>
      <PageHeader title="Economic news" subtitle="Scheduled releases, released values, central banks and headlines that move gold and the dollar - from real sources, with what is not available marked as such. AI text is labelled as AI analysis, never as a forecast."
        right={ov && <span className="text-xs text-base-muted">Times in <b className="text-base-text">{tz}</b> ({tzShort(tz)})</span>} />
      <Page>
        <nav className="flex flex-wrap gap-1 -mt-2" aria-label="News sections">
          {SECTIONS.map(([k, n]) => (
            <button key={k} onClick={() => setTab(k)} className={`px-3 py-1.5 text-sm border ${tab === k ? "border-accent-brand text-base-text bg-base-tint" : "border-transparent text-base-muted hover:text-base-text"}`}>
              {n}{k === "alerts" && ov?.unread_alerts ? <span className="ml-1.5 text-[10px] bg-accent-down text-white px-1.5 rounded-full">{ov.unread_alerts}</span> : null}
            </button>
          ))}
        </nav>
        {err && <ErrorBox error={err} />}
        {ov && <SourceBanner ov={ov} now={now} />}
        {tab === "intel" && <NewsIntelPanel />}
        {tab === "perf" && <NewsPerfPanel />}
        {tab === "overview" && <NewsIntelPanel compact />}
        {tab === "overview" && <Overview ov={ov} tz={tz} now={now} onOpen={setOpen} />}
        {tab === "calendar" && <Calendar tz={tz} now={now} onOpen={setOpen} />}
        {tab === "gold" && <Gold tz={tz} now={now} onOpen={setOpen} />}
        {tab === "feed" && <Feed tz={tz} now={now} />}
        {tab === "ai" && <AiTab ov={ov} tz={tz} now={now} onOpen={setOpen} />}
        {tab === "alerts" && <Alerts tz={tz} onChange={load} />}
        {tab === "settings" && prefs && <Settings prefs={prefs} onSaved={load} now={now} />}
        {open != null && <EventDrawer id={open} tz={tz} now={now} onClose={() => setOpen(null)} />}
      </Page>
    </>
  );
}

function SourceBanner({ ov, now }: { ov: Dict; now: number }) {
  const c: Dict = ov.calendar ?? {};
  const r: Dict | undefined = (ov.risk ?? [])[0];
  return (
    <div className="flex flex-wrap gap-2 items-stretch">
      {r && <div className={`panel px-3 py-2 border ${MODE_CLS[r.mode] ?? ""}`}>
        <div className="text-[10px] uppercase tracking-wider text-base-muted">Gold robot news mode</div>
        <div className="font-semibold">{r.mode}</div>
        <div className="text-xs text-base-muted max-w-md">{r.reason}</div>
      </div>}
      <div className={`panel px-3 py-2 flex-1 min-w-[16rem] ${c.stale ? "border-accent-warn/70" : ""}`}>
        <div className="text-[10px] uppercase tracking-wider text-base-muted">Economic calendar</div>
        <div className="text-sm">{c.source ?? "no source"} · {c.last_success ? `updated ${ago(c.last_success, now)}` : "not loaded yet"}
          {c.stale && <span className="text-accent-warn font-semibold"> · STALE</span>}</div>
        {c.error && <div className="text-xs text-accent-down">Last error: {c.error}</div>}
        {c.stale && <div className="text-xs text-accent-warn">Data may be out of date. The server retries every 15 minutes; check the Settings tab for the source status.</div>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ overview
function Overview({ ov, tz, now, onOpen }: { ov: Dict | null; tz: string; now: number; onOpen: (id: number) => void }) {
  if (!ov) return <p className="text-sm text-base-muted">Loading…</p>;
  const n: Dict | null = ov.next_major;
  const s: Dict = ov.sentiment ?? {};
  const v: Dict = ov.volatility ?? {};
  const up: Dict[] = ov.upcoming_high ?? [];
  return (
    <div className="grid gap-5">
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <Card label="Upcoming high-impact events" value={String(up.length)} hint="next 8 days, all currencies" />
        <Card label="Next major release" value={n ? countdown(n.time, now) : "—"} hint={n ? `${n.currency} ${n.title} · ${fmtTime(n.time, tz)}` : "none on the calendar"} onClick={n ? () => onOpen(n.id) : undefined} />
        <Card label="Today's economic events" value={String(ov.today_count ?? 0)} hint={`${ov.today_high ?? 0} high impact`} />
        <Card label="XAUUSD news sentiment" value={s.available ? s.sentiment.toUpperCase() : "Unavailable"}
          hint={s.available ? `AI analysis of ${s.headlines} headlines · ${ago(s.created_at, now)}` : s.why} tone={s.sentiment === "bullish" ? "up" : s.sentiment === "bearish" ? "down" : ""} />
        <Card label="Market volatility (gold 1h)" value={v.available ? v.level : "Unavailable"}
          hint={v.available ? `ATR ${v.atr} vs normal ${v.normal_atr} (×${v.ratio}) · ${v.simulated ? "SIMULATED feed" : v.feed}` : v.why} tone={v.level === "HIGH" ? "down" : v.level === "ELEVATED" ? "warn" : ""} />
      </div>
      <Panel title="Upcoming high-impact events" right={<span className="text-xs text-base-muted">click an event for the details and analysis</span>}>
        {up.length ? <EventTable events={up} tz={tz} now={now} onOpen={onOpen} /> : <p className="text-sm text-base-muted">No high-impact event on the loaded calendar.</p>}
      </Panel>
    </div>
  );
}

function Card({ label, value, hint, tone = "", onClick }: { label: string; value: string; hint?: string; tone?: string; onClick?: () => void }) {
  const cls = tone === "up" ? "text-accent-up" : tone === "down" ? "text-accent-down" : tone === "warn" ? "text-accent-warn" : "";
  return (
    <div className={`panel p-3 md:p-4 min-w-0 ${onClick ? "cursor-pointer hover:bg-base-tint" : ""}`} onClick={onClick}>
      <div className="stat-label">{label}</div>
      <div className={`stat-value mt-1 font-mono-nums break-words ${cls}`}>{value}</div>
      {hint && <div className="text-[11px] text-base-muted mt-1 break-words">{hint}</div>}
    </div>
  );
}

// ------------------------------------------------------------------ calendar
function EventTable({ events, tz, now, onOpen }: { events: Dict[]; tz: string; now: number; onOpen: (id: number) => void }) {
  return (
    <div className="overflow-x-auto -mx-1">
      <table className="w-full text-sm">
        <thead><tr className="border-b border-base-border text-left text-base-muted text-[11px] uppercase tracking-wider">
          {["Time", "Countdown", "Cur.", "Impact", "Event", "Actual", "Forecast", "Previous", "Status"].map((h) => <th key={h} className="px-2 py-2 whitespace-nowrap">{h}</th>)}
        </tr></thead>
        <tbody>{events.map((e) => {
          const c: Dict = e.comparison ?? {};
          const vs = c.vs_forecast;
          return (
            <tr key={e.id} onClick={() => onOpen(e.id)} className={`border-b border-base-border/50 cursor-pointer hover:bg-base-tint ${e.impact === "High" ? "bg-[#e5484d]/[0.06]" : ""}`}>
              <td className="px-2 py-2 whitespace-nowrap font-mono-nums">{e.all_day ? "All day" : fmtTime(e.time, tz)}</td>
              <td className="px-2 py-2 whitespace-nowrap font-mono-nums text-xs">{e.seconds_to > 0 ? countdown(e.time, now) : <span className="text-base-muted">{countdown(e.time, now)}</span>}</td>
              <td className="px-2 py-2 font-semibold">{e.currency}</td>
              <td className="px-2 py-2"><Impact i={e.impact} /></td>
              <td className="px-2 py-2 min-w-[12rem]">{e.title}{e.gold_relevant && <span className="ml-2 text-[10px] text-accent-warn">GOLD</span>}</td>
              <td className="px-2 py-2 whitespace-nowrap font-semibold">
                {e.actual ? <><Val v={e.actual} />{vs === "above" ? " ▲" : vs === "below" ? " ▼" : ""}</> : <span className="text-base-muted text-xs font-normal">{e.seconds_to > 0 ? "pending" : "not available"}</span>}</td>
              <td className="px-2 py-2 whitespace-nowrap"><Val v={e.forecast} /></td>
              <td className="px-2 py-2 whitespace-nowrap"><Val v={e.previous} /></td>
              <td className="px-2 py-2 text-xs whitespace-nowrap">{e.status === "released" ? `released${vs ? ` · ${vs}` : ""}` : e.status === "due" ? "time passed" : "scheduled"}</td>
            </tr>
          );
        })}</tbody>
      </table>
    </div>
  );
}

function Calendar({ tz, now, onOpen }: { tz: string; now: number; onOpen: (id: number) => void }) {
  const [when, setWhen] = useState("this_week");
  const [imp, setImp] = useState<string[]>([]);
  const [cur, setCur] = useState<string[]>([]);
  const [d, setD] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    const q = `when=${when}&impact=${imp.length ? imp.join(",") : "all"}&currency=${cur.length ? cur.join(",") : "all"}&tz=${encodeURIComponent(tz)}`;
    get(`/api/news/calendar?${q}`).then((x) => { setD(x); setErr(null); }).catch((e) => setErr((e as Error).message));
  }, [when, imp.join(), cur.join(), tz]);
  useEffect(() => { load(); const t = setInterval(load, 60_000); return () => clearInterval(t); }, [load]);
  const tog = (xs: string[], x: string, set: (v: string[]) => void) => set(xs.includes(x) ? xs.filter((y) => y !== x) : [...xs, x]);
  const evs: Dict[] = d?.events ?? [];
  return (
    <Panel title="Economic calendar" right={<span className="text-xs text-base-muted">source: {d?.calendar?.source ?? "—"} · {tzShort(tz)}</span>}>
      <div className="flex flex-wrap gap-x-5 gap-y-2 mb-3">
        <div className="flex flex-wrap gap-1">{WHEN.map(([k, n]) => <Chip key={k} on={when === k} onClick={() => setWhen(k)}>{n}</Chip>)}</div>
        <div className="flex flex-wrap gap-1">{IMPACTS.map((i) => <Chip key={i} on={imp.includes(i)} onClick={() => tog(imp, i, setImp)}>{i} impact</Chip>)}</div>
        <div className="flex flex-wrap gap-1"><Chip on={!cur.length} onClick={() => setCur([])}>All currencies</Chip>{CURS.map((c) => <Chip key={c} on={cur.includes(c)} onClick={() => tog(cur, c, setCur)}>{c}</Chip>)}</div>
      </div>
      {err && <ErrorBox error={err} />}
      {d && !evs.length && <p className="text-sm text-base-muted">No events for this filter on the loaded calendar{d.calendar?.stale ? " (the calendar is stale or not loaded)" : ""}.</p>}
      {evs.length > 0 && <EventTable events={evs} tz={tz} now={now} onOpen={onOpen} />}
      <p className="text-xs text-base-muted mt-3">Red = high impact, orange = medium, green = low (the calendar source's rating). ▲ / ▼ = actual above / below the forecast (not good or bad by itself: open the event for what it has tended to mean for gold). "Pending" = not released yet; "not available" = released, but none of SPARKZ's sources gave the value (see Settings for FRED / FMP). Values are never estimated.</p>
    </Panel>
  );
}

// ------------------------------------------------------------------ event details + AI
function EventDrawer({ id, tz, now, onClose }: { id: number; tz: string; now: number; onClose: () => void }) {
  const [d, setD] = useState<Dict | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => get(`/api/news/events/${id}`).then(setD).catch((e) => setErr((e as Error).message)), [id]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { const f = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); }; addEventListener("keydown", f); return () => removeEventListener("keydown", f); }, [onClose]);
  const analyse = async (force = false) => {
    setBusy(true); setErr(null);
    try { await post(`/api/news/events/${id}/analyse${force ? "?force=true" : ""}`); await load(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const c: Dict = d?.comparison ?? {};
  const n: Dict | null = d?.notes ?? null;
  const a: Dict | null = d?.analysis ?? null;
  return (
    <div className="fixed inset-0 z-30 bg-black/60 flex justify-end" onClick={onClose}>
      <div className="w-full max-w-2xl h-full overflow-y-auto bg-base-bg border-l border-base-border p-5 grid gap-4 content-start" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start gap-3">
          <div className="flex-1">
            <div className="text-xs text-base-muted">{d?.currency} · {d && <Impact i={d.impact} />} · {d?.source}</div>
            <h2 className="text-2xl mt-1">{d?.title ?? "…"}</h2>
            <div className="text-sm text-base-muted">{d && (d.all_day ? "All day" : fmtTime(d.time, tz))} · {d && (d.seconds_to > 0 ? `in ${countdown(d.time, now)}` : countdown(d.time, now))}</div>
          </div>
          <button onClick={onClose} className="text-base-muted hover:text-base-text text-xl" aria-label="Close">×</button>
        </div>
        {err && <ErrorBox error={err} />}
        {d && <div className="grid grid-cols-3 gap-3">
          <Card label="Actual" value={d.actual ? `${d.actual}${c.vs_forecast === "above" ? " ▲" : c.vs_forecast === "below" ? " ▼" : ""}` : (d.seconds_to > 0 ? "Pending" : "Not available")} hint={d.actual_source ? `source: ${d.actual_source}` : undefined} />
          <Card label="Forecast" value={d.forecast ?? "n/a"} hint="consensus from the calendar source" />
          <Card label="Previous" value={d.previous ?? "n/a"} />
        </div>}
        {d && d.seconds_to <= 0 && <div className="panel p-3 text-sm">
          <div className="flex gap-2 items-center mb-1"><Tag>Rule-based reading</Tag>{c.vs_forecast && <b>{String(c.vs_forecast).toUpperCase()} {c.vs_forecast !== "in line" ? "FORECAST" : ""}</b>}</div>
          {c.reading}
        </div>}
        {n && <div className="panel p-4 text-sm grid gap-2">
          <div className="flex gap-2 items-center"><Tag>SPARKZ reference notes</Tag><span className="text-xs text-base-muted">usual reaction on gold: {n.volatility}</span></div>
          <p>{n.why}</p>
          <p><b className="text-accent-up">Has tended to support gold: </b>{n.gold_up}</p>
          <p><b className="text-accent-down">Has tended to pressure gold: </b>{n.gold_down}</p>
          <p className="text-xs text-base-muted">Also watch: {n.watch.join(" · ")}</p>
        </div>}
        <div className="panel p-4 text-sm grid gap-2">
          <div className="flex flex-wrap gap-2 items-center">
            <Label>AI analysis - not an official forecast</Label>
            {a && <span className="text-xs text-base-muted">{a.engine} · {ago(a.created_at, now)} · {a.stage === "post" ? "after the release" : "before the release"}</span>}
            <button disabled={busy} onClick={() => analyse(!!a)} className="ml-auto text-xs px-2.5 py-1 border border-base-border hover:bg-base-tint">{busy ? "Analysing…" : a ? "Re-analyse" : "Generate AI analysis"}</button>
          </div>
          {a ? <AiBlock c={a.content} /> : <p className="text-base-muted text-xs">No AI analysis yet. It uses only the values above and SPARKZ's notes; it needs an Anthropic key (Settings).</p>}
        </div>
        {(d?.history ?? []).length > 0 && <div className="text-xs text-base-muted">
          <div className="uppercase tracking-wider mb-1">Changes recorded</div>
          {(d!.history as Dict[]).map((h, i) => <div key={i}>{fmtTime(h.at, tz)} · {h.field}: {h.old ?? "—"} → {h.new ?? "—"} ({h.source})</div>)}
        </div>}
      </div>
    </div>
  );
}

function AiBlock({ c }: { c: Dict }) {
  const row = (k: string, v: React.ReactNode, cls = "") => <div><div className="text-[10px] uppercase tracking-wider text-base-muted">{k}</div><div className={cls}>{v}</div></div>;
  return (
    <div className="grid gap-2.5">
      {row("Event", c.event)}
      {row("Importance", c.importance)}
      {row("Market expectation", c.market_expectation)}
      {row("Result vs expectation", c.result_vs_expectation)}
      <div className="grid md:grid-cols-2 gap-3">
        <div className="border border-accent-up/40 p-2">{row("Possible bullish gold scenario", c.bullish_gold_scenario)}</div>
        <div className="border border-accent-down/40 p-2">{row("Possible bearish gold scenario", c.bearish_gold_scenario)}</div>
      </div>
      {row("Volatility expectation", String(c.volatility_expectation ?? "").toUpperCase(), "font-semibold")}
      {row("Market variables", (c.market_variables ?? []).join(" · "))}
      {row("AI interpretation", c.ai_interpretation, "text-base-text")}
    </div>
  );
}

// ------------------------------------------------------------------ gold intelligence
function Gold({ tz, now, onOpen }: { tz: string; now: number; onOpen: (id: number) => void }) {
  const [g, setG] = useState<Dict | null>(null);
  useEffect(() => { get("/api/news/gold").then(setG).catch(() => setG(null)); }, []);
  if (!g) return <p className="text-sm text-base-muted">Loading…</p>;
  const items: Dict[] = g.items ?? [];
  return (
    <div className="grid gap-5">
      <p className="text-sm text-base-muted max-w-4xl">{g.disclaimer}</p>
      {Object.entries(g.groups as Record<string, string>).map(([k, name]) => (
        <Panel key={k} title={`${k}. ${name}`}>
          <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">
            {items.filter((i) => i.group === k).map((i) => (
              <div key={i.family} className="border border-base-border p-3 text-sm grid gap-1.5 content-start">
                <div className="flex items-start gap-2"><b className="flex-1">{i.name}</b><Tag>{i.volatility}</Tag></div>
                <div className="text-xs">{i.next ? <button className="underline" onClick={() => onOpen(i.next.id)}>Next: {fmtTime(i.next.time, tz)} · in {countdown(i.next.time, now)} · forecast {i.next.forecast ?? "n/a"}</button>
                  : <span className="text-base-muted">Not on the loaded calendar (next 14 days)</span>}</div>
                {i.last && <div className="text-xs"><button className="underline text-base-muted" onClick={() => onOpen(i.last.id)}>Last: {i.last.title} · actual {i.last.actual ?? "not available"} · forecast {i.last.forecast ?? "n/a"}</button></div>}
                <p className="text-base-muted">{i.why}</p>
                <p><span className="text-accent-up">▲ </span>{i.gold_up}</p>
                <p><span className="text-accent-down">▼ </span>{i.gold_down}</p>
              </div>
            ))}
            {k === "C" && <div className="border border-base-border p-3 text-sm grid gap-1.5 content-start">
              <div className="flex items-start gap-2"><b className="flex-1">{g.geopolitics.name}</b><Tag>{g.geopolitics.volatility}</Tag></div>
              <p className="text-base-muted">{g.geopolitics.why}</p>
              <p><span className="text-accent-up">▲ </span>{g.geopolitics.gold_up}</p>
              <p><span className="text-accent-down">▼ </span>{g.geopolitics.gold_down}</p>
            </div>}
          </div>
        </Panel>
      ))}
      <Panel title="Latest gold-related headlines"><Headlines items={g.headlines ?? []} tz={tz} now={now} /></Panel>
    </div>
  );
}

// ------------------------------------------------------------------ news feed
function Headlines({ items, tz, now }: { items: Dict[]; tz: string; now: number }) {
  if (!items.length) return <p className="text-sm text-base-muted">No headlines loaded yet (see Settings for the feeds' status).</p>;
  return (
    <ul className="grid gap-3">
      {items.map((h) => (
        <li key={h.id} className="border-b border-base-border/50 pb-3">
          <div className="flex flex-wrap gap-2 items-center text-xs text-base-muted">
            <b className="text-base-text">{h.source}</b>
            <span>{h.time_known ? `${fmtTime(h.published_at, tz)} · ${ago(h.published_at, now)}` : `time not given by the source (seen ${ago(h.fetched_at, now)})`}</span>
            <Tag tone={h.official ? "border-accent-up/60 text-accent-up" : ""}>{h.kind}</Tag>
            <Tag>{h.category}</Tag>
            {(h.instruments ?? []).map((i: string) => <Tag key={i}>{i}</Tag>)}
          </div>
          <a href={h.url} target="_blank" rel="noopener noreferrer" className="block mt-1 font-semibold hover:underline">{h.title}</a>
          {h.summary && <p className="text-sm text-base-muted mt-1"><span className="text-[10px] uppercase tracking-wider">From the source: </span>{h.summary}</p>}
        </li>
      ))}
    </ul>
  );
}

function Feed({ tz, now }: { tz: string; now: number }) {
  const [cat, setCat] = useState("");
  const [gold, setGold] = useState(false);
  const [d, setD] = useState<Dict | null>(null);
  const load = useCallback(() => {
    get(`/api/news/feed?limit=80${cat ? `&category=${encodeURIComponent(cat)}` : ""}${gold ? "&instrument=XAUUSD" : ""}`).then(setD).catch(() => setD(null));
  }, [cat, gold]);
  useEffect(() => { load(); const t = setInterval(load, 60_000); return () => clearInterval(t); }, [load]);
  const cats = ["", "gold", "fed", "inflation", "jobs", "dollar", "central banks", "geopolitics", "growth", "official", "markets"];
  return (
    <Panel title="Live financial news" right={<span className="text-xs text-base-muted">official releases and public feeds; links open the original</span>}>
      <div className="flex flex-wrap gap-1 mb-3">
        {cats.map((c) => <Chip key={c || "all"} on={cat === c} onClick={() => setCat(c)}>{c || "All"}</Chip>)}
        <span className="mx-2" /><Chip on={gold} onClick={() => setGold(!gold)}>Gold-relevant only</Chip>
      </div>
      <Headlines items={d?.headlines ?? []} tz={tz} now={now} />
    </Panel>
  );
}

// ------------------------------------------------------------------ AI tab
function AiTab({ ov, tz, now, onOpen }: { ov: Dict | null; tz: string; now: number; onOpen: (id: number) => void }) {
  const [s, setS] = useState<Dict | null>(null);
  const [busy, setBusy] = useState(false);
  const [rec, setRec] = useState<Dict[]>([]);
  useEffect(() => {
    get("/api/news/sentiment").then(setS).catch(() => setS(null));
    get("/api/news/calendar?when=recent&impact=High").then((d) => setRec(d.events ?? [])).catch(() => setRec([]));
  }, []);
  const refresh = async () => { setBusy(true); try { setS(await get("/api/news/sentiment?refresh=true")); } finally { setBusy(false); } };
  const ai: Dict = ov?.ai ?? {};
  return (
    <div className="grid gap-5">
      <div className={`panel p-3 text-sm ${ai.available ? "" : "border-accent-warn/60"}`}>
        <Label>AI analysis - not an official forecast</Label>
        <span className="ml-2">{ai.available ? "Claude is connected. Each analysis uses only the calendar values, SPARKZ's notes and the loaded headlines; it never places trades." : `AI is not available: ${ai.why}`}</span>
      </div>
      <Panel title="XAUUSD headline sentiment" right={<button disabled={busy || !ai.available} onClick={refresh} className="text-xs px-2.5 py-1 border border-base-border hover:bg-base-tint">{busy ? "Analysing…" : "Refresh (uses AI)"}</button>}>
        {s?.available ? <div className="grid gap-2 text-sm">
          <div className="text-2xl font-semibold">{String(s.sentiment).toUpperCase()} <span className="text-base text-base-muted font-normal">score {s.score} (−100 bearish … +100 bullish for gold)</span></div>
          <ul className="list-disc pl-5">{(s.reasons ?? []).map((r: string) => <li key={r}>{r}</li>)}</ul>
          <div className="text-xs text-base-muted">{s.engine} · {ago(s.created_at, now)} · from {s.headlines} headlines</div>
          {(s.cited ?? []).length > 0 && <div className="text-xs">Headlines used: {(s.cited as Dict[]).map((h, i) => <a key={i} href={h.url} target="_blank" rel="noopener noreferrer" className="underline mr-2">[{i + 1}] {h.source}</a>)}</div>}
        </div> : <p className="text-sm text-base-muted">Not available: {s?.why ?? "…"}</p>}
      </Panel>
      <Panel title="Pre-news: upcoming high-impact releases">
        {(ov?.upcoming_high ?? []).length ? <EventTable events={ov!.upcoming_high} tz={tz} now={now} onOpen={onOpen} /> : <p className="text-sm text-base-muted">None loaded.</p>}
      </Panel>
      <Panel title="Post-news: recently released high-impact data">
        {rec.length ? <EventTable events={rec} tz={tz} now={now} onOpen={onOpen} /> : <p className="text-sm text-base-muted">None in the last 3 days on the loaded calendar.</p>}
        <p className="text-xs text-base-muted mt-2">Open an event to compare actual, forecast and previous and to generate (or read) its AI analysis. With an Anthropic key, high-impact USD releases are analysed automatically once before and once after the release (limit NEWS_AI_MAX_PER_DAY).</p>
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------------ alerts
function Alerts({ tz, onChange }: { tz: string; onChange: () => void }) {
  const [d, setD] = useState<Dict | null>(null);
  const load = useCallback(() => get("/api/news/alerts?limit=100").then(setD).catch(() => setD(null)), []);
  useEffect(() => { load(); const t = setInterval(load, 20_000); return () => clearInterval(t); }, [load]);
  const readAll = async () => { await post("/api/news/alerts/read", { ids: [] }); load(); onChange(); };
  const al: Dict[] = d?.alerts ?? [];
  return (
    <Panel title="News alerts" right={<button onClick={readAll} className="text-xs underline">mark all read</button>}>
      {!al.length && <p className="text-sm text-base-muted">No alerts yet. Choose which ones you want in News settings.</p>}
      <ul className="grid gap-2">{al.map((a) => (
        <li key={a.id} className={`border p-3 text-sm ${a.read ? "border-base-border/50 text-base-muted" : a.level === "high" ? "border-accent-down/60" : "border-accent-warn/50"}`}>
          <div className="flex gap-2 text-xs text-base-muted"><span>{fmtTime(a.created_at, tz)}</span><Tag>{a.kind}</Tag>{!a.read && <b className="text-accent-warn">NEW</b>}</div>
          <div className="font-semibold mt-1">{a.title}</div><div>{a.text}</div>
        </li>))}</ul>
      <p className="text-xs text-base-muted mt-3">Alerts appear here (and on Telegram if you switch that on). Each alert is raised once - no duplicates after a restart.</p>
    </Panel>
  );
}

// ------------------------------------------------------------------ settings
function Settings({ prefs, onSaved, now }: { prefs: Dict; onSaved: () => void; now: number }) {
  const [src, setSrc] = useState<Dict | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tzIn, setTzIn] = useState<string>(prefs.display.timezone);
  const loadSrc = () => get("/api/news/sources").then(setSrc).catch(() => setSrc(null));
  useEffect(() => { loadSrc(); }, []);
  const save = async (name: string, v: Dict) => {
    setMsg(null);
    try { await post(`/api/news/prefs/${name}`, v); setMsg("Saved."); onSaved(); } catch (e) { setMsg((e as Error).message); }
  };
  const refresh = async () => { setBusy(true); try { setSrc(await post("/api/news/refresh")); loadSrc(); onSaved(); } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); } };
  const al: Dict = prefs.alerts, po: Dict = prefs.policy;
  const tzOpts = useMemo(() => Array.from(new Set([...TZS, prefs.display.timezone])), [prefs.display.timezone]);
  const flag = (k: string, label: string) => <label key={k} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={!!al[k]} onChange={(e) => save("alerts", { [k]: e.target.checked })} />{label}</label>;
  const num = (k: string, label: string, step = 1) => (
    <label className="grid gap-1 text-sm"><span className="text-xs text-base-muted">{label}</span>
      <input type="number" step={step} defaultValue={po[k]} onBlur={(e) => save("policy", { [k]: Number(e.target.value) })} className="h-9 bg-base-bg/80 border border-base-border px-2 w-28 font-mono-nums" /></label>);
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      {msg && <div className="lg:col-span-2"><ErrorBox error={msg === "Saved." ? null : msg} />{msg === "Saved." && <p className="text-sm text-accent-up">Saved.</p>}</div>}
      <Panel title="Timezone">
        <div className="flex flex-wrap gap-2 items-center">
          <select value={tzIn} onChange={(e) => { setTzIn(e.target.value); save("display", { timezone: e.target.value }); }} className="bg-base-panel border border-base-border px-2 py-2 text-sm">
            {tzOpts.map((t) => <option key={t} value={t}>{t}</option>)}</select>
          <input placeholder="or type e.g. Europe/Paris" onKeyDown={(e) => { if (e.key === "Enter") save("display", { timezone: (e.target as HTMLInputElement).value.trim() }); }} className="h-9 bg-base-bg/80 border border-base-border px-2 text-sm" />
        </div>
        <p className="text-xs text-base-muted mt-2">Default Africa/Lagos (WAT). Every time on the page is shown in this zone; the server works in UTC.</p>
      </Panel>
      <Panel title="Alerts">
        <div className="grid gap-1.5">
          {flag("enabled", "Alerts on")}
          {flag("high_impact", "All high-impact events (currencies below)")}
          {flag("fomc", "FOMC decisions and minutes")}{flag("cpi", "CPI releases")}{flag("nfp", "NFP / jobs report")}{flag("pce", "PCE releases")}
          {flag("surprises", "Unexpected results (actual far from forecast)")}
          {flag("geopolitics", "Geopolitical headlines")}{flag("breaking", "Central bank / official headlines")}
          {flag("telegram", "Also send to Telegram")}
        </div>
        <div className="flex flex-wrap gap-1 mt-3 items-center"><span className="text-xs text-base-muted mr-1">When:</span>
          {[60, 30, 15, 5, 0].map((m) => <Chip key={m} on={(al.offsets ?? []).includes(m)} onClick={() => save("alerts", { offsets: (al.offsets ?? []).includes(m) ? al.offsets.filter((x: number) => x !== m) : [...al.offsets, m] })}>{m ? `${m} min before` : "at the release"}</Chip>)}
        </div>
        <div className="flex flex-wrap gap-1 mt-2 items-center"><span className="text-xs text-base-muted mr-1">Currencies:</span>
          {CURS.map((c) => <Chip key={c} on={(al.currencies ?? []).includes(c)} onClick={() => save("alerts", { currencies: (al.currencies ?? []).includes(c) ? al.currencies.filter((x: string) => x !== c) : [...al.currencies, c] })}>{c}</Chip>)}
        </div>
      </Panel>
      <Panel title="News trading policy (risk engine)" className="lg:col-span-2">
        <div className="grid gap-3 text-sm">
          <label className="flex items-center gap-2"><input type="checkbox" checked={!!po.enabled} onChange={(e) => save("policy", { enabled: e.target.checked })} />News protection on</label>
          <p className="text-xs text-base-muted max-w-4xl">RESTRICTED: no NEW trade inside an event's window. CAUTION: new trades of the gold robot and the multi-market robot use a smaller risk; the demo scalper waits. Open trades keep their stop loss and take profit; the news never opens, closes, enlarges a trade or removes a stop.</p>
          <div className="flex flex-wrap gap-4">{num("before", "Restricted: minutes before")}{num("after", "minutes after")}{num("caution_before", "Caution: minutes before")}{num("caution_after", "minutes after")}{num("caution_risk_scale", "Caution risk ×", 0.05)}</div>
          <label className="flex items-center gap-2"><input type="checkbox" checked={!!po.caution} onChange={(e) => save("policy", { caution: e.target.checked })} />Caution mode on</label>
          <div className="flex flex-wrap gap-1 items-center"><span className="text-xs text-base-muted mr-1">Restrict on:</span>
            {IMPACTS.map((i) => <Chip key={i} on={(po.restrict_impacts ?? []).includes(i)} onClick={() => save("policy", { restrict_impacts: (po.restrict_impacts ?? []).includes(i) ? po.restrict_impacts.filter((x: string) => x !== i) : [...po.restrict_impacts, i] })}>{i} impact</Chip>)}
          </div>
          <div className="text-xs text-base-muted">Per-event windows (minutes before / after): {Object.entries(po.events ?? {}).map(([k, v]: [string, any]) => `${k.toUpperCase()} ${v.before}/${v.after}`).join(" · ")}</div>
          <div className="flex flex-wrap gap-1 items-center"><span className="text-xs text-base-muted mr-1">Do not restrict for:</span>
            {["fomc", "cpi", "nfp", "pce", "ppi", "claims", "gdp", "retail", "ism", "fed_speech", "fomc_minutes"].map((g) => <Chip key={g} on={(po.disabled ?? []).includes(g)} onClick={() => save("policy", { disabled: (po.disabled ?? []).includes(g) ? po.disabled.filter((x: string) => x !== g) : [...(po.disabled ?? []), g] })}>{g}</Chip>)}
          </div>
          <label className="flex items-center gap-2 text-sm">If the calendar cannot be loaded:
            <select value={po.if_calendar_unavailable} onChange={(e) => save("policy", { if_calendar_unavailable: e.target.value })} className="bg-base-panel border border-base-border px-2 py-1">
              <option value="allow">allow trading (protection off, warned)</option><option value="caution">caution (smaller trades)</option><option value="restrict">restrict (no new trades)</option></select></label>
        </div>
      </Panel>
      <Panel title="Data sources" className="lg:col-span-2" right={<button disabled={busy} onClick={refresh} className="text-xs px-2.5 py-1 border border-base-border hover:bg-base-tint">{busy ? "Refreshing…" : "Refresh now"}</button>}>
        <div className="overflow-x-auto"><table className="w-full text-sm">
          <thead><tr className="text-left text-[11px] uppercase tracking-wider text-base-muted border-b border-base-border">{["Source", "Kind", "State", "Last success", "Items", "Last error"].map((h) => <th key={h} className="px-2 py-2">{h}</th>)}</tr></thead>
          <tbody>{(src?.sources ?? []).map((s: Dict) => (
            <tr key={s.name} className="border-b border-base-border/50">
              <td className="px-2 py-1.5">{s.name}</td><td className="px-2 py-1.5 text-xs">{s.kind}{s.needs_key ? " · key" : ""}</td>
              <td className={`px-2 py-1.5 text-xs font-semibold ${s.state === "ok" ? "text-accent-up" : s.state === "not configured" ? "text-base-muted" : "text-accent-warn"}`}>{s.state}</td>
              <td className="px-2 py-1.5 text-xs">{ago(s.last_success, now)}</td><td className="px-2 py-1.5 text-xs">{s.items_last}</td>
              <td className="px-2 py-1.5 text-xs text-accent-down max-w-xs truncate" title={s.last_error ?? ""}>{s.state === "failing" ? s.last_error : ""}</td>
            </tr>))}</tbody>
        </table></div>
        <p className="text-xs text-base-muted mt-2">Keys live only in the server's .env (never in this page): FRED_API_KEY (released US values, free), FMP_API_KEY (calendar with actuals, paid), FINNHUB_API_KEY (more headlines, free tier), ANTHROPIC_API_KEY or `ant auth login` (AI). AI: {src?.ai?.available ? "ready" : src?.ai?.why}.</p>
      </Panel>
    </div>
  );
}
