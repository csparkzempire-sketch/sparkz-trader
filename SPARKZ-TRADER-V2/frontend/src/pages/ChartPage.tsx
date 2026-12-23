import { useCallback, useEffect, useRef, useState } from "react";
import {
  createChart, CrosshairMode, IChartApi, IPriceLine, ISeriesApi, LineStyle, SeriesMarker, Time, UTCTimestamp,
} from "lightweight-charts";
import { num } from "../components/format";
import { ErrorBox, Page, PageHeader, Panel } from "../components/ui";
import { Dict, get } from "../services/api";

const TFS = ["5m", "15m", "1h", "4h", "1d"];
const C = { up: "#5cc488", down: "#ff7068", muted: "#aa9898", line: "#4a2628", grid: "rgba(74,38,40,0.35)",
  entry: "#78bed2", warn: "#e0a64a", bg: "#120d0e", gold: "#e8c15a", level: "#9b8f8f", zone: "#f08a3c" };
const STATE_TONE: Record<string, string> = { BULLISH: "text-accent-up", BEARISH: "text-accent-down", CONSOLIDATING: "text-accent-warn" };
// lightweight-charts draws times as UTC: shift them so the axis shows this computer's local time
const SHIFT = -new Date().getTimezoneOffset() * 60;
const T = (t: number) => (t + SHIFT) as UTCTimestamp;
const store = { get: (k: string, d: string) => { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
  set: (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } } };

export default function ChartPage() {
  const [symbols, setSymbols] = useState<string[]>([]);
  const [robot, setRobot] = useState("XAUUSD");
  const [catalog, setCatalog] = useState<Record<string, { symbol: string; name: string }[]>>({});
  const [mine, setMine] = useState<string[]>(() => { try { return JSON.parse(store.get("sparkz-chart-mine", "[]")); } catch { return []; } });
  const [adding, setAdding] = useState("");
  const [symbol, setSymbol] = useState(() => store.get("sparkz-chart-symbol", ""));
  const [tf, setTf] = useState(() => store.get("sparkz-chart-tf", "1h"));
  const [data, setData] = useState<Dict | null>(null);
  const [scan, setScan] = useState<Dict | null>(null);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const drawn = useRef<{ series: ISeriesApi<"Line">[]; lines: IPriceLine[] }>({ series: [], lines: [] });
  const fitted = useRef("");
  const scanned = useRef<string | undefined>(undefined);

  useEffect(() => {
    let first = true;
    const refresh = () => get("/api/chart/symbols").then((s) => {
      setSymbols(s.symbols); setRobot(s.robot_symbol); setCatalog(s.catalog ?? {});
      if (first) {
        const known = new Set<string>([...s.symbols, ...Object.values(s.catalog ?? {}).flat().map((x: any) => x.symbol), ...mine]);
        setSymbol((cur) => (cur && known.has(cur) ? cur : s.robot_symbol));
        first = false;
      }
    }).catch((e) => setError((e as Error).message));
    refresh();
    const t = setInterval(refresh, 20_000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => { store.set("sparkz-chart-mine", JSON.stringify(mine)); }, [mine]);
  useEffect(() => { if (symbol) store.set("sparkz-chart-symbol", symbol); store.set("sparkz-chart-tf", tf); setScan(null); }, [symbol, tf]);
  const addSymbol = () => {
    const v = adding.trim().toUpperCase();
    if (!/^[A-Z0-9^][A-Z0-9.=\-^]{0,19}$/.test(v)) { setError("Type a Yahoo Finance symbol, e.g. AAPL, BTC-USD, EURUSD=X, CL=F or ^GSPC"); return; }
    if (!mine.includes(v)) setMine([...mine, v]);
    setSymbol(v); setAdding("");
  };

  const load = useCallback(async () => {
    if (!symbol) return;
    try { const d = await get(`/api/chart?symbol=${encodeURIComponent(symbol)}&tf=${tf}&bars=300`); setData(d); setError(d.error ?? null); }
    catch (e) { setError((e as Error).message); }
  }, [symbol, tf]);
  const fast = data?.feed === "MT5";
  useEffect(() => { setData(null); load(); }, [load]);
  useEffect(() => { const t = setInterval(load, fast ? 5_000 : 30_000); return () => clearInterval(t); }, [load, fast]);

  const runScan = async () => {
    setScanning(true); setError(null); scanned.current = data?.last_closed;
    try { setScan(await get(`/api/chart/scan?symbol=${encodeURIComponent(symbol)}&tf=${tf}`)); }
    catch (e) { setError((e as Error).message); setScan(null); }
    finally { setScanning(false); }
  };

  // a scan is kept up to date: when a new candle closes, scan again
  const lastClosed = data?.last_closed;
  useEffect(() => {
    if (!scan || !lastClosed) return;
    if (scanned.current && scanned.current !== lastClosed && !scanning) runScan();
    scanned.current = lastClosed;
  }, [lastClosed]);

  // the chart object, once
  useEffect(() => {
    if (!box.current) return;
    const c = createChart(box.current, {
      autoSize: true,
      layout: { background: { color: C.bg }, textColor: C.muted, fontFamily: "'Source Sans 3', system-ui, sans-serif" },
      grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: C.line },
      timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false, rightOffset: 14 },
    });
    candles.current = c.addCandlestickSeries({ upColor: C.up, downColor: C.down, borderUpColor: C.up, borderDownColor: C.down,
      wickUpColor: C.up, wickDownColor: C.down });
    chart.current = c;
    return () => { c.remove(); chart.current = null; candles.current = null; drawn.current = { series: [], lines: [] }; };
  }, []);

  // candles only
  useEffect(() => {
    const c = chart.current, s = candles.current;
    if (!c || !s) return;
    if (!data?.candles?.length) { s.setData([]); return; }
    const digits = data.digits ?? 2;
    s.applyOptions({ priceFormat: { type: "price", precision: digits, minMove: Math.pow(10, -digits) } });
    s.setData(data.candles.map((k: Dict) => ({ time: T(k.time), open: k.open, high: k.high, low: k.low, close: k.close })));
    const key = `${symbol}|${tf}`;
    if (fitted.current !== key) { c.timeScale().fitContent(); fitted.current = key; }
  }, [data]);

  // the scan's drawings: nothing until Scan is pressed
  useEffect(() => {
    const c = chart.current, s = candles.current;
    if (!c || !s) return;
    for (const x of drawn.current.series) c.removeSeries(x);
    for (const l of drawn.current.lines) s.removePriceLine(l);
    drawn.current = { series: [], lines: [] };
    s.setMarkers([]);
    const d: Dict | undefined = scan?.draw;
    // keep the entry, stop, target and the drawn path on screen
    const keep: number[] = !d ? [] : [scan?.decision?.entry, scan?.decision?.stop, scan?.decision?.target,
      scan?.decision?.trigger, d.path?.p25, d.path?.p75, scan?.pullback?.zone?.from, scan?.pullback?.zone?.to,
      scan?.pullback?.resume_trigger, scan?.pullback?.invalidation]
      .filter((v): v is number => typeof v === "number");
    s.applyOptions({ autoscaleInfoProvider: (base: () => any) => {
      const r = base();
      if (!r || !keep.length) return r;
      return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, ...keep), maxValue: Math.max(r.priceRange.maxValue, ...keep) } };
    } });
    if (!d) return;
    const digits = data?.digits ?? 2;
    const fmt = { type: "price" as const, precision: digits, minMove: Math.pow(10, -digits) };
    const seg = (pts: [number, number][], color: string, style = LineStyle.Solid, width: 1 | 2 | 3 = 1) => {
      const uniq = pts.filter((p, i) => i === 0 || p[0] > pts[i - 1][0]);
      if (uniq.length < 2) return;
      const ln = c.addLineSeries({ color, lineWidth: width, lineStyle: style, priceLineVisible: false, lastValueVisible: false,
        crosshairMarkerVisible: false, priceFormat: fmt });
      ln.setData(uniq.map(([t, v]) => ({ time: T(t), value: v })));
      drawn.current.series.push(ln);
    };
    const hline = (price: number, color: string, title: string, style = LineStyle.Dotted, width: 1 | 2 = 1) =>
      drawn.current.lines.push(s.createPriceLine({ price, color, lineWidth: width, lineStyle: style, axisLabelVisible: true, title }));

    for (const l of d.levels ?? []) hline(l.price, C.level, `S/R ×${l.touches}`, LineStyle.Dotted);
    for (const z of d.zones ?? []) {
      const col = z.kind === "demand" ? C.up : C.down;
      const end = scan!.scanned_at as number;
      seg([[z.from_time, z.high], [end, z.high]], col, LineStyle.Dashed);
      seg([[z.from_time, z.low], [end, z.low]], col, LineStyle.Dashed);
    }
    for (const tl of d.trendlines ?? []) {
      const p = tl.points as Dict[];
      seg(p.map((x) => [x.time, x.price] as [number, number]), tl.kind === "support" ? C.up : C.down, LineStyle.Solid, 2);
    }
    // the time axis counts candles, so a line into the future needs one point per future candle
    const n: number = scan?.track_record?.horizon_candles ?? 10;
    const ahead = (t0: number, v0: number, t1: number, v1: number): [number, number][] =>
      Array.from({ length: n + 1 }, (_, k) => [t0 + ((t1 - t0) * k) / n, v0 + ((v1 - v0) * k) / n]);
    if (d.range) {
      const r = d.range;
      const last = scan!.scanned_at as number;
      seg([[r.from_time, r.high], ...ahead(last, r.high, r.to_time, r.high)], C.warn, LineStyle.Solid, 2);
      seg([[r.from_time, r.low], ...ahead(last, r.low, r.to_time, r.low)], C.warn, LineStyle.Solid, 2);
    }
    if (d.path) {                 // where price went after the same reading in the past (25th / 50th / 75th percentile)
      const p = d.path;
      seg(ahead(p.from_time, p.from_price, p.to_time, p.p75), C.gold, LineStyle.Dashed);
      seg(ahead(p.from_time, p.from_price, p.to_time, p.p50), C.gold, LineStyle.Solid, 2);
      seg(ahead(p.from_time, p.from_price, p.to_time, p.p25), C.gold, LineStyle.Dashed);
    }
    const pb: Dict | undefined = scan?.pullback;          // the pullback map: zone, trigger, invalidation
    if (pb?.zone && pb?.leg) {
      const step: number = pb.timing?.seconds_per_candle ?? 3600;
      const end = Math.max(pb.timing?.pullback_ends_to ?? 0, (scan!.scanned_at as number) + n * step);
      const start = pb.leg.extreme_time as number, last = scan!.scanned_at as number;
      for (const v of [pb.zone.from, pb.zone.to]) seg([[start, v], ...ahead(last, v, end, v)], C.zone, LineStyle.Solid, 2);
      seg([[start, pb.zone.middle], ...ahead(last, pb.zone.middle, end, pb.zone.middle)], C.zone, LineStyle.Dotted);
    }
    if (pb?.resume_trigger != null && pb.phase === "PULLBACK")
      hline(pb.resume_trigger, C.up, `pullback over on a close ${pb.trend === "UP" ? "above" : "below"}`, LineStyle.Dashed, 2);
    if (pb?.invalidation != null && pb.phase !== "NO_TREND")
      hline(pb.invalidation, C.down, "trend breaks here", LineStyle.Dashed);
    const dec: Dict | undefined = scan?.decision;
    if (dec?.entry != null) {
      hline(dec.entry, C.entry, `ENTRY ${dec.action}`, LineStyle.Solid, 2);
      hline(dec.stop, C.down, "STOP LOSS", LineStyle.Solid, 2);
      hline(dec.target, C.up, "TAKE PROFIT", LineStyle.Solid, 2);
    } else if (dec?.status === "WAIT") {
      if (dec.zone) { hline(dec.zone[0], C.warn, "zone", LineStyle.Dashed); hline(dec.zone[1], C.warn, "zone", LineStyle.Dashed); }
      else if (dec.trigger != null) hline(dec.trigger, C.warn, `${dec.action} confirms here`, LineStyle.Dashed, 2);
      if (dec.stop != null) hline(dec.stop, C.down, "stop would go here", LineStyle.Dotted);
    }
    const markers: SeriesMarker<Time>[] = [];
    for (const w of d.swings ?? []) markers.push({ time: T(w.time), position: w.kind === "high" ? "aboveBar" : "belowBar",
      color: C.gold, shape: "circle", size: 0.4, text: w.label });
    for (const e of d.structure ?? []) markers.push({ time: T(e.time), position: e.direction === "UP" ? "belowBar" : "aboveBar",
      color: e.direction === "UP" ? C.up : C.down, shape: e.direction === "UP" ? "arrowUp" : "arrowDown", text: e.type });
    markers.sort((a, b) => (a.time as number) - (b.time as number));
    s.setMarkers(markers);
  }, [scan, data?.digits]);

  const digits = data?.digits ?? 2;
  return (
    <>
      <PageHeader title="Chart" subtitle="A clean chart. Press Scan and SPARKZ reads the whole chart: the direction, every strategy (supply &amp; demand, price action, support &amp; resistance, trendlines ...), whether an entry is CONFIRMED or still forming, and where the entry, stop loss and take profit go." />
      <Page>
        <div className="flex flex-wrap items-center gap-2">
          <select value={symbol} onChange={(e) => setSymbol(e.target.value)} aria-label="Market"
            className="bg-base-panel border border-base-border px-3 py-2 text-sm font-semibold max-w-[16rem]">
            <optgroup label="Your MT5 (live broker prices)">
              {(symbols.length ? symbols : [robot]).map((s) => <option key={s} value={s}>{s}{s === robot ? " (robot)" : ""}</option>)}
            </optgroup>
            {Object.entries(catalog).map(([cat, items]) => (
              <optgroup key={cat} label={`${cat} · Yahoo`}>
                {items.map((x) => <option key={x.symbol} value={x.symbol}>{x.name} ({x.symbol})</option>)}
              </optgroup>
            ))}
            {mine.length > 0 && <optgroup label="My symbols · Yahoo">{mine.map((m) => <option key={m} value={m}>{m}</option>)}</optgroup>}
            {symbol && ![...symbols, robot, ...mine, ...Object.values(catalog).flat().map((x) => x.symbol)].includes(symbol) && <option value={symbol}>{symbol}</option>}
          </select>
          <form className="flex" onSubmit={(e) => { e.preventDefault(); addSymbol(); }}>
            <input value={adding} onChange={(e) => setAdding(e.target.value)} placeholder="any symbol, e.g. NVDA"
              aria-label="Add a symbol" className="bg-base-panel border border-base-border px-2 py-2 text-sm w-40" />
            <button type="submit" className="px-3 py-2 text-sm border border-l-0 border-base-border text-base-muted hover:text-base-text">Add</button>
          </form>
          <div className="flex border border-base-border" role="group" aria-label="Timeframe">
            {TFS.map((t) => (
              <button key={t} onClick={() => setTf(t)}
                className={`px-3 py-2 text-sm ${tf === t ? "bg-accent-brand text-white font-semibold" : "text-base-muted hover:text-base-text"}`}>{t}</button>
            ))}
          </div>
          <button onClick={runScan} disabled={scanning || !data?.candles?.length} className="btn-primary px-5">
            {scanning ? "Scanning…" : scan ? "Scan again" : "Scan this chart"}
          </button>
          {scan && <button className="text-xs underline text-base-muted" onClick={() => setScan(null)}>clear</button>}
          <span className="text-xs text-base-muted ml-auto">
            {data?.tick ? `bid ${num(data.tick.bid, digits)} · ask ${num(data.tick.ask, digits)} · ` : ""}
            {data?.feed === "YAHOO" ? <span className="text-accent-warn">Yahoo · delayed for stocks &amp; futures · chart only · </span>
              : data?.feed === "MT5" ? <span className="text-accent-up">MT5 live · </span> : null}
            updates every {fast ? 5 : 30} s
          </span>
        </div>
        {error && <ErrorBox error={error} />}
        <div className="panel p-0 overflow-hidden"><div ref={box} className="h-[420px] md:h-[560px] w-full" /></div>
        {scan ? <ScanResult s={scan} digits={digits} /> : (
          <p className="text-sm text-base-muted">The chart is empty on purpose. Press <b>Scan this chart</b> to read it.</p>
        )}
      </Page>
    </>
  );
}

const DEC_STYLE: Record<string, [string, string]> = {
  CONFIRMED: ["border-accent-up", "ENTRY CONFIRMED"], CAUTION: ["border-accent-warn", "CONFIRMED, BUT RISKY"],
  WAIT: ["border-accent-warn", "WAIT - SETUP FORMING"], NO_TRADE: ["border-base-border", "NO TRADE"],
};
const STATUS_TONE: Record<string, string> = { CONFIRMED: "text-accent-up", WAITING: "text-accent-warn", NONE: "text-base-muted" };

function Decision({ s, digits }: { s: Dict; digits: number }) {
  const d: Dict = s.decision ?? {};
  const [border, title] = DEC_STYLE[d.status] ?? DEC_STYLE.NO_TRADE;
  const tone = d.action === "BUY" ? "text-accent-up" : d.action === "SELL" ? "text-accent-down" : "";
  return (
    <div className={`panel border-2 ${border} p-5`}>
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="stat-label">{s.symbol} {s.timeframe} · what the market says now</span>
        <span className="text-xs text-base-muted ml-auto">re-scans by itself when a new candle closes</span>
      </div>
      <p className="mt-2 text-3xl font-semibold">{title}{d.action && <> · <span className={tone}>{d.action}</span></>}</p>
      <p className="mt-2 text-base max-w-4xl">{d.say}</p>
      {d.entry != null && <div className="grid grid-cols-3 gap-3 mt-4 max-w-xl text-sm">
        <div><p className="stat-label">Entry</p><p className="font-mono-nums text-xl">{num(d.entry, digits)}</p></div>
        <div><p className="stat-label">Stop loss</p><p className="font-mono-nums text-xl text-accent-down">{num(d.stop, digits)}</p></div>
        <div><p className="stat-label">Take profit</p><p className="font-mono-nums text-xl text-accent-up">{num(d.target, digits)}</p></div>
      </div>}
      {(d.agree ?? []).length > 0 && <p className="text-sm text-base-muted mt-2">Also confirming {d.action}: {d.agree.join(", ")}.</p>}
      <p className="text-xs text-base-muted mt-3">Market: <b className={STATE_TONE[s.state] ?? ""}>{s.state}</b> · size the trade so the stop loss costs at most 0.5-1% of your account.</p>
    </div>
  );
}

function Setups({ s, digits }: { s: Dict; digits: number }) {
  const rows: Dict[] = s.setups ?? [];
  return (
    <Panel title="Every strategy on this chart, right now">
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Every strategy on this chart">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-base-muted text-xs">
            <th className="py-1 pr-3">Strategy</th><th className="pr-3">Now</th><th className="pr-3">What to do</th><th className="pr-3 text-right">Its record on this chart</th>
          </tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.strategy} className="border-t border-base-border/50 align-top">
              <td className="py-1.5 pr-3 whitespace-nowrap">{r.label}</td>
              <td className={`pr-3 font-semibold whitespace-nowrap ${STATUS_TONE[r.status] ?? ""}`}>{r.status === "NONE" ? "—" : `${r.status} ${r.action}`}</td>
              <td className="pr-3">
                {r.status === "CONFIRMED" && <>entry {num(r.entry, digits)} · stop {num(r.stop, digits)} · target {num(r.target, digits)} ({r.candles_ago === 0 ? "last candle" : `${r.candles_ago} candles ago`})
                  {!r.with_trend && <span className="text-accent-warn"> · does not suit the market's state</span>}</>}
                {r.status === "WAITING" && <>wait for {r.wait_for}{!r.with_trend && <span className="text-accent-warn"> · does not suit the market's state</span>}</>}
                {r.status === "NONE" && <span className="text-base-muted">{r.missed ?? "nothing near"}</span>}
              </td>
              <td className={`text-right whitespace-nowrap font-mono-nums ${r.record_word === "made money" ? "text-accent-up" : r.record_word === "lost money" ? "text-accent-down" : "text-base-muted"}`}>
                {r.record?.samples ? `${r.record_word} · ${r.record.avg_r_net >= 0 ? "+" : ""}${r.record.avg_r_net}R × ${r.record.samples}` : "untested"}
              </td>
            </tr>))}</tbody>
        </table>
      </div>
      <p className="text-xs text-base-muted mt-2">CONFIRMED = the strategy's entry candle has closed and the trade is still on. WAITING = price is near the setup; the confirming candle has not closed yet.
        Record = the same rule on this chart's past candles, R per trade after the spread (1R = the risk to the stop).</p>
    </Panel>
  );
}

const PHASE: Record<string, [string, string]> = {
  IMPULSE: ["moving with the trend", "border-accent-up"], PULLBACK: ["pullback in progress", "border-accent-warn"],
  BROKEN: ["trend broken", "border-accent-down"], NO_TREND: ["no clear trend", "border-base-border"],
};
const lagosAt = (t?: number) => t == null ? "—" : new Date(t * 1000).toLocaleString("en-GB", { timeZone: "Africa/Lagos",
  weekday: "short", hour: "2-digit", minute: "2-digit" });

/** Trend phase + where pullbacks on this chart usually stopped, how long they took, and how often the trend resumed. */
function Pullback({ p, digits }: { p: Dict; digits: number }) {
  const [phase, border] = PHASE[p.phase] ?? PHASE.NO_TREND;
  const bull = p.trend === "UP";
  const h: Dict | null = p.history ?? null, c: Dict | null = p.calibration ?? null, t: Dict | null = p.timing ?? null;
  const word = p.trend === "UP" ? "BULLISH" : p.trend === "DOWN" ? "BEARISH" : "NO TREND";
  return (
    <Panel title="Trend and pullback map" right={<span className="text-xs text-base-muted">from this chart's own past pullbacks</span>}>
      <div className={`border-l-4 ${border} pl-4`}>
        <p className="text-2xl font-semibold"><span className={bull ? "text-accent-up" : p.trend === "DOWN" ? "text-accent-down" : ""}>{word}</span>
          <span className="text-base-text"> · {phase}</span></p>
        <p className="mt-1 text-base max-w-4xl">{p.summary}</p>
      </div>
      {p.leg && <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 mt-4 text-sm">
        <div><p className="stat-label">Last leg</p><p className="font-mono-nums">{num(p.leg.start, digits)} → {num(p.leg.extreme, digits)}</p>
          <p className="text-xs text-base-muted">{p.retracement_pct}% retraced now · deepest {p.deepest_so_far_pct}%</p></div>
        <div><p className="stat-label">Usual pullback zone</p>{p.zone
          ? <><p className="font-mono-nums text-accent-warn">{num(p.zone.from, digits)} – {num(p.zone.to, digits)}</p>
              <p className="text-xs text-base-muted">{p.zone.depth_p25_pct}–{p.zone.depth_p75_pct}% of the leg · middle {num(p.zone.middle, digits)}</p></>
          : <><p className="font-mono-nums">{num(p.fib?.["38.2"], digits)} – {num(p.fib?.["61.8"], digits)}</p>
              <p className="text-xs text-base-muted">38.2–61.8% (not enough history for a zone)</p></>}</div>
        <div><p className="stat-label">Pullback usually ends</p>{t
          ? <><p className="font-mono-nums">{lagosAt(t.pullback_ends_from)} – {lagosAt(t.pullback_ends_to)}</p>
              <p className="text-xs text-base-muted">{t.pullback_candles_p25}–{t.pullback_candles_p75} candles after the {bull ? "high" : "low"} · Lagos time</p></>
          : <p className="text-base-muted">—</p>}</div>
        <div><p className="stat-label">Trend resumes / breaks</p>
          <p className="font-mono-nums">{p.resume_trigger != null ? <>close {bull ? "above" : "below"} <span className="text-accent-up">{num(p.resume_trigger, digits)}</span></> : "—"}</p>
          <p className="font-mono-nums text-xs">breaks on a close {bull ? "below" : "above"} <span className="text-accent-down">{num(p.invalidation, digits)}</span></p></div>
      </div>}
      {h && <p className="text-sm mt-4">Backtest on this chart: <b>{h.episodes}</b> past {bull ? "bullish" : "bearish"} pullbacks. The trend made a new {bull ? "high" : "low"} afterwards in
        {" "}<b className="font-mono-nums">{h.resume_pct}%</b> ({h.resumed}), the pullback broke the trend in {h.reversed}
        {h.resume_candles_p50 != null && <>; when it resumed, the new {bull ? "high" : "low"} came a median <b>{h.resume_candles_p50}</b> candles after the pullback's {bull ? "low" : "high"}</>}.
        {h.resume_pct < 60 && <span className="text-accent-warn"> Close to a coin flip: the zone shows where pullbacks usually end, not that the trend will continue.</span>}</p>}
      {c && <p className="text-xs text-base-muted mt-2">Zone test (walk-forward, each pullback against a zone built only from earlier ones): the low landed inside the zone in
        {" "}<b className="text-base-text">{c.inside_pct}%</b> of {c.tested} pullbacks (about 50% is right for a middle-half zone), stopped before it in {c.stopped_before_pct}%, went deeper in {c.went_deeper_pct}%.</p>}
      <p className="text-xs text-base-muted mt-2">The trend here comes from market structure (the last break of a swing high or low); the market state in the box above uses
        moving averages, so the two can differ for a while after a turn.</p>
      <p className="text-xs text-base-muted mt-1">On the chart: orange band = the usual pullback zone (dotted = its middle) · green dashed = the close that ends the pullback · red dashed = where the trend breaks.</p>
    </Panel>
  );
}

function ScanResult({ s, digits }: { s: Dict; digits: number }) {
  const tr: Dict = s.track_record ?? {};
  const when = new Date((s.scanned_at as number) * 1000).toLocaleString();
  return (
    <div className="grid gap-5">
    <Decision s={s} digits={digits} />
    {s.pullback && !s.pullback.error && <Pullback p={s.pullback} digits={digits} />}
    <Setups s={s} digits={digits} />
    <div className="grid gap-5 lg:grid-cols-2">
      <Panel title="The market's direction" right={<span className="text-xs text-base-muted">{s.symbol} {s.timeframe} · {s.candles_scanned} candles · last closed {when}</span>}>
        <p className={`text-3xl font-semibold ${STATE_TONE[s.state] ?? ""}`}>{s.state}</p>
        <p className="text-sm text-base-muted mt-1">for the last {s.state_for_candles} candle{s.state_for_candles === 1 ? "" : "s"} · higher timeframes agreeing: {s.timeframe === "1d" ? "1d is the highest timeframe" : s.higher_timeframes_agree}
          {(s.higher_timeframes ?? []).length > 0 && <> ({(s.higher_timeframes as Dict[]).map((h) => `${h.timeframe} ${h.state.toLowerCase()}`).join(", ")})</>}</p>
        <ul className="mt-3 text-sm list-disc pl-5 space-y-0.5">{(s.evidence ?? []).map((e: string) => <li key={e}>{e}</li>)}</ul>
        <div className="mt-4 border-t border-base-border pt-3 text-sm">
          <p className="stat-label">Was this reading right before, on this chart?</p>
          {tr.hit_rate_pct != null ? <>
            <p className="mt-1"><b className="font-mono-nums">{tr.hit_rate_pct}%</b> of {tr.samples} past {s.state.toLowerCase()} readings: {tr.measure}.
              {" "}Any candle at all: <b className="font-mono-nums">{tr.base_rate_pct}%</b>.</p>
            <p className={`mt-1 font-semibold ${tr.edge_pts >= 5 && tr.samples >= 30 ? "text-accent-up" : tr.edge_pts <= -5 ? "text-accent-down" : "text-accent-warn"}`}>{tr.verdict}</p>
          </> : <p className="mt-1 text-base-muted">No past cases on this chart.</p>}
          {s.draw?.path && <p className="mt-2 text-xs text-base-muted">Gold lines on the chart: where price was {tr.horizon_candles} candles after the past {s.state.toLowerCase()} readings
            (middle line = typical, dashed = 1 in 4 went further / less far), sized to today's volatility. Not a forecast.</p>}
        </div>
      </Panel>

      <Panel title="Read this before you trade">
        <ul className="text-sm list-disc pl-5 space-y-1">{(s.notes ?? []).map((n: string) => <li key={n}>{n}</li>)}</ul>
        <p className="text-xs text-base-muted mt-3">On the chart: dotted grey = support / resistance (×touches) · green / red dashed = demand / supply zones ·
          solid green / red = trendlines · orange = the range · HH / HL / LH / LL = swing points · arrows = BOS / CHoCH · blue / red / green = entry / stop / target.</p>
      </Panel>
    </div>
    </div>
  );
}
