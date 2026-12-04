import { useCallback, useEffect, useRef, useState } from "react";
import {
  createChart, CrosshairMode, IChartApi, IPriceLine, ISeriesApi, LineStyle, SeriesMarker, Time, UTCTimestamp,
} from "lightweight-charts";
import { num } from "../components/format";
import { ErrorBox, Page, PageHeader, Panel } from "../components/ui";
import { Dict, get } from "../services/api";

const TFS = ["5m", "15m", "1h", "4h", "1d"];
const NAMES: Record<string, string> = {
  trend_following: "Trend following", market_structure: "Market structure", support_resistance: "Support & resistance",
  supply_demand: "Supply & demand", trendline_break: "Trendline break", sr_flip: "S/R flip", range_trading: "Range trading",
  liquidity_sweep: "Liquidity sweep", scalping_momentum: "Scalping momentum",
};
const C = { up: "#5cc488", down: "#ff7068", muted: "#aa9898", line: "#4a2628", grid: "rgba(74,38,40,0.35)",
  entry: "#78bed2", warn: "#e0a64a", bg: "#120d0e", gold: "#e8c15a", level: "#9b8f8f" };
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
    setScanning(true); setError(null);
    try { setScan(await get(`/api/chart/scan?symbol=${encodeURIComponent(symbol)}&tf=${tf}`)); }
    catch (e) { setError((e as Error).message); setScan(null); }
    finally { setScanning(false); }
  };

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
    const keep: number[] = !d ? [] : [scan?.plan?.entry, scan?.plan?.stop, scan?.plan?.target, d.path?.p25, d.path?.p75]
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
    const plan: Dict | undefined = scan?.plan;
    if (plan?.entry != null) {
      hline(plan.entry, C.entry, `ENTRY ${plan.action}`, LineStyle.Solid, 2);
      hline(plan.stop, C.down, "STOP LOSS", LineStyle.Solid, 2);
      hline(plan.target, C.up, "TAKE PROFIT", LineStyle.Solid, 2);
    } else if (plan?.breakout_above != null) {
      hline(plan.breakout_above, C.warn, "range top", LineStyle.Dashed);
      hline(plan.breakout_below, C.warn, "range bottom", LineStyle.Dashed);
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
      <PageHeader title="Chart" subtitle="A clean chart. Press Scan and SPARKZ reads the whole chart: trend or range, the strategy that fits, where the entry and stop loss go, and how often that reading was right on this market's own history." />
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

function ScanResult({ s, digits }: { s: Dict; digits: number }) {
  const tr: Dict = s.track_record ?? {};
  const p: Dict | null = s.plan ?? null;
  const st: Dict = s.strategy ?? {};
  const a: Dict | null = s.assistant ?? null;
  const rec: Dict = p?.record ?? {};
  const when = new Date((s.scanned_at as number) * 1000).toLocaleString();
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Panel title="1 · What the market is doing" right={<span className="text-xs text-base-muted">{s.symbol} {s.timeframe} · {s.candles_scanned} candles · last closed {when}</span>}>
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

      <Panel title="2 · Your entry and stop loss">
        {p && p.action !== "WAIT" ? <>
          <p className={`text-2xl font-semibold ${p.action === "BUY" ? "text-accent-up" : "text-accent-down"}`}>{p.action} <span className="text-sm text-base-muted font-normal">({p.order} order)</span></p>
          <div className="grid grid-cols-3 gap-3 mt-3 text-sm">
            <div><p className="stat-label">Entry</p><p className="font-mono-nums text-lg">{num(p.entry, digits)}</p></div>
            <div><p className="stat-label">Stop loss</p><p className="font-mono-nums text-lg text-accent-down">{num(p.stop, digits)}</p></div>
            <div><p className="stat-label">Take profit</p><p className="font-mono-nums text-lg text-accent-up">{num(p.target, digits)}</p></div>
          </div>
          <p className="text-xs text-base-muted mt-1">risk {num(p.risk_distance, digits)} ({p.risk_atr} ATR) · reward : risk {p.risk_reward}</p>
        </> : <p className="text-2xl font-semibold text-accent-warn">WAIT — no trade now</p>}
        <p className="stat-label mt-4">How it was worked out</p>
        <ul className="mt-1 text-sm list-disc pl-5 space-y-0.5">{(p?.how ?? []).map((h: string) => <li key={h}>{h}</li>)}</ul>
        <div className="mt-4 border-t border-base-border pt-3 text-sm">
          <p className="stat-label">The same plan on this chart's past {s.state.toLowerCase()} candles</p>
          {rec.samples ? <p className="mt-1 font-mono-nums">{rec.samples} trades · target first {rec.hit_rate_pct}% · {rec.avg_r_net >= 0 ? "+" : ""}{rec.avg_r_net}R per trade after the spread</p>
            : <p className="mt-1 text-base-muted">no past trades to replay</p>}
          <p className={`mt-1 font-semibold ${p?.tested_ok ? "text-accent-up" : p?.tested_ok === false ? "text-accent-down" : "text-accent-warn"}`}>{p?.verdict}</p>
        </div>
      </Panel>

      <Panel title="3 · The strategy that fits">
        <p className="text-sm">For a <b>{s.state.toLowerCase()}</b> market: {st.for_this_state}.</p>
        {st.best_fit && <p className="text-sm mt-2">Best-fitting strategy on this chart right now: <b>{NAMES[st.best_fit] ?? st.best_fit}</b>{st.best_fit_pct != null ? ` (${st.best_fit_pct}% fit)` : ""}.</p>}
        {(st.ranking ?? []).length > 0 && <table className="mt-3 text-sm w-full"><tbody>
          {(st.ranking as Dict[]).map((r) => <tr key={r.strategy} className="border-t border-base-border/50">
            <td className="py-1">{NAMES[r.strategy] ?? r.strategy}</td><td className="py-1 text-right font-mono-nums">{r.fit_pct}%</td></tr>)}
        </tbody></table>}
        {a && <div className="mt-4 border-t border-base-border pt-3 text-sm">
          <p className="stat-label">Second opinion: the assistant (all its strategies, every timeframe)</p>
          <p className="mt-1">{a.action}{a.confidence_pct != null ? ` · ${a.confidence_pct}% agreement` : ""}{a.strategy ? ` · ${NAMES[a.strategy] ?? a.strategy} on ${a.timeframe}` : ""}
            {a.entry != null ? ` · entry ${num(a.entry, digits)} · stop ${num(a.stop, digits)} · target ${num(a.target, digits)}` : ""}</p>
          {a.history?.samples ? <p className="text-xs text-base-muted mt-1">that setup's past record: {a.history.samples} trades, target first {a.history.hit_rate_pct}%, {a.history.avg_r_net}R per trade</p> : null}
        </div>}
      </Panel>

      <Panel title="4 · Read this before you trade">
        <ul className="text-sm list-disc pl-5 space-y-1">{(s.notes ?? []).map((n: string) => <li key={n}>{n}</li>)}</ul>
        <p className="text-xs text-base-muted mt-3">On the chart: dotted grey = support / resistance (×touches) · green / red dashed = demand / supply zones ·
          solid green / red = trendlines · orange = the range · HH / HL / LH / LL = swing points · arrows = BOS / CHoCH · blue / red / green = entry / stop / target.</p>
      </Panel>
    </div>
  );
}
