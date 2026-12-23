import { useEffect, useMemo, useState } from "react";
import { nextChange, SESSIONS, sessionState, untilText } from "../components/sessions";
import { buzz, Dict, get, post, setKey } from "./api";
import { clock, Curve, day, Icon, isNum, money, px, Row, Sheet, signed, Stat, tone } from "./ui";

type Ctx = { s: Dict | null; reload: () => void; say: (m: string) => void };

const STATE_CLS: Record<string, string> = { RUNNING: "run", PAUSED: "pause", STOPPED: "stop", "EMERGENCY STOP": "emergency" };

function StatePill({ state }: { state?: string }) {
  return <span className={`pill ${STATE_CLS[state ?? ""] ?? ""}`}><span className={`dot ${state === "RUNNING" ? "on" : ""}`} />{state ?? "…"}</span>;
}

// ------------------------------------------------------------------ Home
export function HomeScreen({ s, go }: Ctx & { go: (t: any) => void }) {
  const a: Dict = s?.account ?? {};
  const cur = a.currency ?? "";
  const pos: Dict[] = s?.positions ?? [];
  const floating = pos.reduce((t, p) => t + (isNum(p.profit) ? p.profit : 0), 0);
  return (
    <>
      {s?.problem && <div className="banner">Not trading: {s.problem}</div>}
      {a.source !== "MT5" && <div className="banner info">{a.source === "PAPER" ? "Paper account: the server runs SIMULATION, no orders reach MT5." : "Waiting for the MT5 account report (bridge window running with --trade?)."}</div>}
      <section className="card hero">
        <h3>Equity</h3>
        <div className="big num">{money(a.equity)}<span className="cur">{cur}</span></div>
        <div className="grid3" style={{ marginTop: 14 }}>
          <Stat l="Balance" v={money(a.balance)} />
          <Stat l="Floating" v={signed(a.floating ?? floating)} cls={tone(a.floating ?? floating)} />
          <Stat l="Today" v={signed(a.daily)} cls={tone(a.daily)} />
        </div>
      </section>
      <SessionCard />
      <section className="card" onClick={() => go("bot")} role="button">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <div><h3 style={{ marginBottom: 6 }}>Robot</h3><StatePill state={s?.bot?.state} /></div>
          <span className="gold" style={{ fontSize: 13, fontWeight: 600 }}>Control ›</span>
        </div>
        <p className="muted" style={{ margin: "10px 0 0", fontSize: 13.5 }}>{s?.activity?.[0]?.text ?? "No activity yet."}</p>
      </section>
      <div className="grid2">
        <section className="card" style={{ marginBottom: 14 }}>
          <h3>{s?.symbol ?? "XAUUSD"}</h3>
          <div className="num" style={{ fontSize: 22, fontWeight: 700 }}>{px(s?.price?.bid)}</div>
          <div className="muted num" style={{ fontSize: 12.5 }}>ask {px(s?.price?.ask)}{isNum(s?.price?.bid) && isNum(s?.price?.ask) ? ` · spread ${(s!.price.ask - s!.price.bid).toFixed(2)}` : ""}</div>
        </section>
        <section className="card" style={{ marginBottom: 14 }} onClick={() => go("trade")} role="button">
          <h3>Open trades</h3>
          <div className="num" style={{ fontSize: 22, fontWeight: 700 }}>{pos.length}</div>
          <div className={`num ${tone(floating)}`} style={{ fontSize: 12.5 }}>{pos.length ? signed(floating) : "none open"}</div>
        </section>
      </div>
      <section className="card">
        <h3>Robots</h3>
        {(s?.bot?.robots ?? []).map((r: Dict) => <Row key={r.id} k={r.name} v={<span style={{ fontSize: 12.5 }}>{String(r.status ?? "—").slice(0, 60)}</span>} />)}
      </section>
      <section className="card">
        <h3>Account</h3>
        <Row k="Type" v={a.type ?? "—"} cls={a.type === "REAL" ? "down" : "gold"} />
        <Row k="Server" v={a.server || "—"} />
        <Row k="Margin level" v={isNum(a.margin_level) ? `${money(a.margin_level)} %` : "—"} />
        <Row k="Free margin" v={money(a.free_margin)} />
      </section>
    </>
  );
}

// ------------------------------------------------------------------ Bot (AI control centre)
type Action = { path: string; title: string; text: string; kind: "gold" | "dark" | "red"; close?: boolean };

export function BotScreen({ s, reload, say }: Ctx) {
  const st: string = s?.bot?.state ?? "";
  const [ask, setAsk] = useState<Action | null>(null);
  const [closePos, setClosePos] = useState<boolean>(!!s?.bot?.emergency_close_positions);
  const [busy, setBusy] = useState(false);
  const real = s?.account?.type === "REAL";
  const A: Record<string, Action> = {
    start: { path: "start", title: "Start trading?", kind: "gold", text: `The robots may open new trades again${real ? " on your REAL account" : ""}.` },
    pause: { path: "pause", title: "Pause trading?", kind: "dark", text: "No new trades until you resume. Open trades keep their stop loss and take profit in MT5." },
    resume: { path: "resume", title: "Resume trading?", kind: "gold", text: "The robots may open new trades again." },
    stop: { path: "stop", title: "Stop the robots?", kind: "dark", text: "No new trades until START, and the scalper is switched off. Open trades are not abandoned: they keep their stop loss and take profit." },
    emergency: { path: "emergency-stop", title: "EMERGENCY STOP", kind: "red", close: true, text: "Blocks every new order at once and cancels orders not yet sent to MT5." },
  };
  const run = async (a: Action) => {
    setBusy(true); buzz(20);
    try {
      const q = a.close ? `?close_positions=${closePos}` : "";
      const r = await post(`/api/bot/${a.path}${q}`);
      const closed = r?.emergency?.closing?.length ? ` Closing: ${r.emergency.closing.join(", ")}.` : "";
      say(`${r.state ?? "Done"}.${closed}`);
      reload();
    } catch (e) { say((e as Error).message); } finally { setBusy(false); setAsk(null); }
  };
  const live = st === "RUNNING";
  const sc: Dict | null = s?.scalper ?? null;
  const scalper = async () => {
    setBusy(true); buzz();
    try { await post(`/api/scalper/${sc?.running ? "stop" : "start"}`); say(sc?.running ? "Scalper stopped." : "Scalper started (demo accounts only)."); reload(); }
    catch (e) { say((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <>
      <section className="card hero" style={{ textAlign: "center" }}>
        <div className={`emblem ${live ? "live" : ""}`}>
          <div className={`ring ${live ? "spin" : ""}`} /><div className="core">{Icon.bolt}</div>
        </div>
        <div className="brand" style={{ fontSize: 15, marginBottom: 6 }}>SPARKZ AI ENGINE</div>
        <StatePill state={st} />
        <p className="muted" style={{ fontSize: 12.5, margin: "10px 0 16px" }}>{s?.bot?.by ? `${s.bot.by} · ${day(s.bot.since)}` : "Runs on your PC with MT5: the phone only sends commands."}</p>
        <div className="btns">
          {(st === "STOPPED" || st === "EMERGENCY STOP") && <button className="btn gold" disabled={busy} onClick={() => setAsk(A.start)}>{Icon.play}Start</button>}
          {st === "PAUSED" && <button className="btn gold" disabled={busy} onClick={() => setAsk(A.resume)}>{Icon.play}Resume</button>}
          {st === "RUNNING" && <button className="btn dark" disabled={busy} onClick={() => setAsk(A.pause)}>{Icon.pause}Pause</button>}
          {(st === "RUNNING" || st === "PAUSED") && <button className="btn dark" disabled={busy} onClick={() => setAsk(A.stop)}>{Icon.stop}Stop</button>}
        </div>
        {st !== "EMERGENCY STOP" && <button className="btn red" style={{ marginTop: 10 }} disabled={busy} onClick={() => setAsk(A.emergency)}>{Icon.alert}Emergency stop</button>}
      </section>
      <DirectionCard say={say} />
      <section className="card">
        <h3>What the AI decided</h3>
        {(s?.decisions ?? []).map((d: Dict, i: number) => (
          <div key={i} className="row" style={{ alignItems: "flex-start" }}>
            <span className="k" style={{ minWidth: 92 }}>{d.robot}</span>
            <span style={{ textAlign: "right", fontSize: 13.5 }}>
              <b className={d.action === "BUY" ? "up" : d.action === "SELL" ? "down" : "gold"}>{d.action ?? "WAIT"}</b>
              {(d.reasons ?? []).filter(Boolean).slice(0, 2).map((r: string, j: number) => <div key={j} className="muted" style={{ fontSize: 12.5 }}>{r}</div>)}
            </span>
          </div>
        ))}
      </section>
      <IndicatorCard d={(s?.decisions ?? [])[0]} />
      <RulesCard r={(s?.decisions ?? [])[0]?.rules} />
      {sc && (
        <section className="card">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <div><h3 style={{ marginBottom: 4 }}>Scalper · demo only</h3><div style={{ fontSize: 13 }} className="muted">next lot {money(sc.next_lot)}</div></div>
            {sc.enabled === false
              ? <span className="muted" style={{ fontSize: 12.5 }}>off (SCALPER=off)</span>
              : <button className={`btn ${sc.running ? "dark" : "gold"}`} style={{ width: "auto", padding: "10px 16px" }} disabled={busy} onClick={scalper}>{sc.running ? "Stop" : "Start"}</button>}
          </div>
          <p className="muted" style={{ fontSize: 13, margin: "10px 0 0" }}>{sc.status}</p>
        </section>
      )}
      <section className="card">
        <h3>Live activity</h3>
        <ul className="feed">
          {(s?.activity ?? []).slice(0, 25).map((x: Dict, i: number) => (
            <li key={i}><time>{clock(x.time)}</time><span><b>{x.robot}</b>{x.text}</span></li>
          ))}
          {!(s?.activity ?? []).length && <li><time /><span className="muted">Nothing yet.</span></li>}
        </ul>
      </section>
      {ask && (
        <Sheet onClose={() => setAsk(null)}>
          <h2 className={ask.kind === "red" ? "down" : ""}>{ask.title}</h2>
          <p>{ask.text}</p>
          {ask.close && (
            <label className="check"><input type="checkbox" checked={closePos} onChange={(e) => setClosePos(e.target.checked)} />
              <span>Also close every open SPARKZ trade now<br /><span className="muted" style={{ fontSize: 12.5 }}>Trades you opened yourself in MT5 are never touched.</span></span></label>
          )}
          <div className="btns">
            <button className="btn ghost" onClick={() => setAsk(null)}>Cancel</button>
            <button className={`btn ${ask.kind}`} disabled={busy} onClick={() => run(ask)}>Confirm</button>
          </div>
        </Sheet>
      )}
    </>
  );
}

// ------------------------------------------------------------------ Trade (MT5 style)
export function TradeScreen({ s, reload, say }: Ctx) {
  const a: Dict = s?.account ?? {};
  const pos: Dict[] = s?.positions ?? [];
  const [open, setOpen] = useState<number | null>(null);
  const [closing, setClosing] = useState<Dict | null>(null);
  const [busy, setBusy] = useState(false);
  const closeOne = async (p: Dict) => {
    setBusy(true); buzz(20);
    try { const r = await post(`/api/positions/${p.ticket}/close`); say(r.message ?? "Close sent to MT5."); reload(); }
    catch (e) { say((e as Error).message); } finally { setBusy(false); setClosing(null); }
  };
  const floating = isNum(a.floating) ? a.floating : pos.reduce((t, p) => t + (isNum(p.profit) ? p.profit : 0), 0);
  return (
    <>
      <div className="mt-head"><span className={`num ${tone(floating)}`}>{signed(floating)} {a.currency ?? ""}</span></div>
      <section className="card">
        <Row k="Balance" v={money(a.balance)} />
        <Row k="Equity" v={money(a.equity)} />
        <Row k="Margin" v={money(a.margin)} />
        <Row k="Free margin" v={money(a.free_margin)} />
        <Row k="Margin level (%)" v={isNum(a.margin_level) ? money(a.margin_level) : "—"} />
      </section>
      <section className="card">
        <h3>Positions</h3>
        {!pos.length && <div className="empty">No SPARKZ trade is open.</div>}
        {pos.map((p, i) => {
          const buy = String(p.side).toUpperCase() === "BUY";
          return (
            <div key={`${p.ticket ?? i}`} className="pos" onClick={() => setOpen(open === i ? null : i)} role="button">
              <div><span className="sym">{p.symbol}</span><span className={`side ${buy ? "blue" : "down"}`}>{buy ? "buy" : "sell"} {money(p.volume)}</span><span className="tag">{p.robot}</span></div>
              <div className={`pl num ${tone(p.profit)}`}>{signed(p.profit)}</div>
              <div className="px num">{px(p.price_open)} → {px(p.price_current)}</div>
              {open === i && (
                <div className="more num">
                  <span>S/L {px(p.sl || null)}</span><span>T/P {px(p.tp || null)}</span>
                  <span>Ticket {p.ticket ?? "—"}</span><span>{p.comment ?? ""}</span>
                  {p.ticket != null && <button className="btn dark" style={{ gridColumn: "1 / -1", marginTop: 8 }}
                    onClick={(e) => { e.stopPropagation(); setClosing(p); }}>Close this position</button>}
                </div>
              )}
            </div>
          );
        })}
      </section>
      <p className="muted" style={{ fontSize: 12, textAlign: "center" }}>From MT5 every few seconds. Stop loss and take profit live in MT5 itself. Tap a position to close it alone.</p>
      {closing && (
        <Sheet onClose={() => setClosing(null)}>
          <h2>Close this position?</h2>
          <p>{String(closing.side).toUpperCase()} {money(closing.volume)} {closing.symbol} · ticket {closing.ticket} · now {signed(closing.profit)} {a.currency ?? ""}.
            Closed at the market price. The other trades stay open.</p>
          <div className="btns">
            <button className="btn ghost" onClick={() => setClosing(null)}>Cancel</button>
            <button className="btn red" disabled={busy} onClick={() => closeOne(closing)}>Close it</button>
          </div>
        </Sheet>
      )}
    </>
  );
}

const DIRS: [string, string][] = [["auto", "AUTO"], ["buy_only", "BUY only"], ["sell_only", "SELL only"]];

function DirectionCard({ say }: { say: (m: string) => void }) {
  const [g, setG] = useState<Dict | null>(null);
  const [busy, setBusy] = useState(false);
  const [askReset, setAskReset] = useState(false);
  const load = () => get("/api/positions").then((d) => setG(d.guard)).catch(() => setG(null));
  useEffect(() => { load(); const t = setInterval(load, 15_000); return () => clearInterval(t); }, []);
  if (!g) return null;
  const set = async (d: string) => {
    if (d === g.direction) return;
    setBusy(true); buzz(15);
    try { await post("/api/settings", { changes: { TRADE_DIRECTION: d } }); say(`Trade direction: ${DIRS.find((x) => x[0] === d)?.[1]}. Open trades are not changed.`); load(); }
    catch (e) { say((e as Error).message); } finally { setBusy(false); }
  };
  const lv = g.margin_level;
  const low = isNum(lv) && g.min_level && lv < g.min_level;
  const ag: Dict | null = g.account ?? null;
  const resetPeak = async () => {
    setBusy(true); buzz(20);
    try { await post("/api/positions/guard/reset-peak"); say("Account guard reset."); load(); }
    catch (e) { say((e as Error).message); } finally { setBusy(false); setAskReset(false); }
  };
  return (
    <section className="card">
      <h3>Trade direction</h3>
      <div className="chips" role="group" aria-label="Trade direction">
        {DIRS.map(([k, n]) => <button key={k} disabled={busy} className={g.direction === k ? "on" : ""} onClick={() => set(k)}>{n}</button>)}
      </div>
      <p className="muted" style={{ fontSize: 12.5, margin: 0 }}>
        {g.direction === "auto" ? "Every robot follows its own analysis (BUY in an uptrend, SELL in a downtrend)."
          : g.direction === "buy_only" ? "No robot opens a SELL. BUY trades only when the analysis agrees."
          : "No robot opens a BUY. SELL trades only when the analysis agrees."}
      </p>
      <div className="row" style={{ marginTop: 10 }}><span className="k">Margin level</span>
        <span className={`v num ${low ? "down" : ""}`}>{isNum(lv) ? `${money(lv, 0)} %` : "no trade open"}</span></div>
      <p className="muted" style={{ fontSize: 12, margin: "4px 0 0" }}>Margin guard: no new trade below {money(g.min_level, 0)} %; below {money(g.alert_level, 0)} % the newest SPARKZ trade is closed and you are told.</p>
      {ag && <>
        <h3 style={{ marginTop: 16 }}>Account guard</h3>
        <div className="row"><span className="k">Today (limit {money(ag.daily_loss_limit_pct, 1)} %)</span><span className="v num">{isNum(ag.equity) ? `−${money(ag.daily_loss_pct, 2)} %` : "no MT5 report"}</span></div>
        <div className="row"><span className="k">From the high point (limit {money(ag.max_drawdown_pct, 1)} %)</span><span className="v num">{isNum(ag.equity) ? `−${money(ag.drawdown_pct, 2)} %` : "—"}</span></div>
        {ag.problem && <p className="down" style={{ fontSize: 13, margin: "8px 0" }}>{ag.problem}</p>}
        <p className="muted" style={{ fontSize: 12, margin: "4px 0 8px" }}>Measured on MT5 equity for all robots together and saved on the PC, so a restart does not reset it. Open trades are never closed by it.</p>
        <button className="btn dark" disabled={busy} onClick={() => setAskReset(true)}>Reset the high point</button>
      </>}
      {askReset && (
        <Sheet onClose={() => setAskReset(false)}>
          <h2>Reset the account guard?</h2>
          <p>The drawdown is measured again from today's equity ({money(ag?.equity)}). Do this after you have checked what went wrong, or after a deposit or withdrawal. It is written in the event log and told to Telegram.</p>
          <div className="btns">
            <button className="btn ghost" onClick={() => setAskReset(false)}>Cancel</button>
            <button className="btn gold" disabled={busy} onClick={resetPeak}>Reset</button>
          </div>
        </Sheet>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ History
export function HistoryScreen({ h }: { h: Dict | null }) {
  const [f, setF] = useState("All");
  const rows: Dict[] = h?.trades ?? [];
  const robots = useMemo(() => ["All", ...Array.from(new Set(rows.map((r) => r.robot)))], [rows]);
  const shown = f === "All" ? rows : rows.filter((r) => r.robot === f);
  if (!h) return <div className="empty">Loading history…</div>;
  return (
    <>
      <div className="chips">{robots.map((r) => <button key={r} className={f === r ? "on" : ""} onClick={() => setF(r)}>{r}</button>)}</div>
      {!shown.length && <div className="empty">No closed trade yet.</div>}
      {shown.map((t, i) => {
        const buy = String(t.side).toUpperCase() === "BUY";
        return (
          <section key={i} className="card" style={{ padding: 14 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8 }}>
              <div><b>{t.symbol}</b> <span className={buy ? "blue" : "down"}>{buy ? "buy" : "sell"} {money(t.lots)}</span><span className="tag">{t.robot}</span></div>
              <b className={`num ${tone(t.profit)}`} style={{ fontSize: 17 }}>{signed(t.profit)}</b>
            </div>
            <div className="muted num" style={{ fontSize: 12.5, marginTop: 6 }}>
              {px(t.entry)}{isNum(t.exit) ? ` → ${px(t.exit)}` : ""} · {day(t.closed_at)}{isNum(t.minutes) ? ` · ${t.minutes >= 60 ? `${(t.minutes / 60).toFixed(1)} h` : `${Math.round(t.minutes)} min`}` : ""}
            </div>
            <div className="muted" style={{ fontSize: 12.5 }}>{[t.reason, t.strategy].filter(Boolean).join(" · ")}</div>
          </section>
        );
      })}
    </>
  );
}

// ------------------------------------------------------------------ Stats
export function StatsScreen({ h }: { h: Dict | null }) {
  if (!h) return <div className="empty">Loading…</div>;
  const a: Dict = h.analytics ?? {};
  const wr = isNum(a.win_rate_pct) ? a.win_rate_pct : 0;
  const C = 2 * Math.PI * 52;
  return (
    <>
      <section className="card hero" style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <svg width="124" height="124" viewBox="0 0 124 124" role="img" aria-label={`Win rate ${wr}%`}>
          <circle cx="62" cy="62" r="52" stroke="rgba(214,175,55,.15)" strokeWidth="10" fill="none" />
          <circle cx="62" cy="62" r="52" stroke="#d6af37" strokeWidth="10" fill="none" strokeLinecap="round"
            strokeDasharray={`${(C * wr) / 100} ${C}`} transform="rotate(-90 62 62)" />
          <text x="62" y="60" textAnchor="middle" fill="#f6dc84" fontSize="24" fontWeight="700">{isNum(a.win_rate_pct) ? `${Math.round(wr)}%` : "—"}</text>
          <text x="62" y="80" textAnchor="middle" fill="#8f8676" fontSize="11">win rate</text>
        </svg>
        <div>
          <div className="muted" style={{ fontSize: 12, letterSpacing: ".1em", textTransform: "uppercase" }}>Net profit</div>
          <div className={`big num ${tone(a.net_profit)}`} style={{ fontSize: 28 }}>{signed(a.net_profit)}</div>
          <div className="muted num" style={{ fontSize: 13 }}>{a.trades ?? 0} trades · {a.wins ?? 0} won · {a.losses ?? 0} lost</div>
        </div>
      </section>
      <div className="grid2" style={{ marginBottom: 14 }}>
        <Stat l="Profit factor" v={isNum(a.profit_factor) ? a.profit_factor.toFixed(2) : "—"} />
        <Stat l="Max drawdown" v={isNum(a.max_drawdown) ? `${money(a.max_drawdown)}${isNum(a.max_drawdown_pct) ? ` (${a.max_drawdown_pct}%)` : ""}` : "—"} cls="down" />
        <Stat l="Average win" v={signed(a.avg_win)} cls="up" />
        <Stat l="Average loss" v={signed(a.avg_loss)} cls="down" />
      </div>
      <section className="card">
        <h3>Equity curve (closed trades)</h3>
        <Curve points={a.equity_curve ?? []} />
      </section>
      <section className="card">
        <h3>By robot</h3>
        {Object.entries(a.by_robot ?? {}).map(([k, v]: [string, any]) => (
          <Row key={k} k={k} v={<span>{v.trades} trades · <span className={tone(v.net)}>{signed(v.net)}</span></span>} />
        ))}
        {!Object.keys(a.by_robot ?? {}).length && <div className="empty">No closed trade yet.</div>}
      </section>
    </>
  );
}

// ------------------------------------------------------------------ Settings
export function SettingsSheet({ s, onClose, say }: Ctx & { onClose: () => void }) {
  const [ap, setAp] = useState<Dict | null>(null);
  const [st, setSt] = useState<Dict | null>(null);
  const [live, setLive] = useState<Dict | null>(null);
  const reload = () => {
    get("/api/approvals").then(setAp).catch(() => setAp(null));
    get("/api/settings").then(setSt).catch(() => setSt(null));
    get("/api/live").then(setLive).catch(() => setLive(null));
  };
  useEffect(reload, []);
  const setMode = async (sym: string, mode: string) => {
    buzz();
    try { await post(`/api/approvals/markets/${encodeURIComponent(sym)}`, { mode }); setAp(await get("/api/approvals")); say(`${sym}: ${mode}`); }
    catch (e) { say((e as Error).message); }
  };
  const a: Dict = s?.account ?? {};
  return (
    <Sheet onClose={onClose}>
      <h2>Settings</h2>
      <p>Every change is checked by the SPARKZ server, applies at once, is kept after a restart and is sent to your Telegram.</p>
      <LiveCard live={live} reload={reload} say={say} />
      <section className="card">
        <h3>Account</h3>
        <Row k="Account" v={a.type ?? "—"} cls={a.type === "REAL" ? "down" : "gold"} />
        <Row k="Broker server" v={a.server || "—"} />
        <Row k="Orders" v={s?.execution_mode ?? "—"} />
        <Row k="Emergency stop closes trades" v={s?.bot?.emergency_close_positions ? "yes" : "no (ask each time)"} />
      </section>
      {(st?.groups ?? []).map((g: Dict) => <SettingsGroup key={g.name} g={g} onSaved={(v) => { setSt(v); say(`${g.name}: saved`); }} say={say} />)}
      <section className="card">
        <h3>Multi-market robot · markets</h3>
        {(ap?.market_modes ?? []).map((m: Dict) => (
          <div key={m.symbol} className="row">
            <span className="k">{m.symbol}{m.robot_market ? " (gold robot)" : ""}</span>
            <div className="seg" style={{ width: 180 }}>
              {["off", "ask", "auto"].map((x) => (
                <button key={x} className={m.mode === x ? "on" : ""} disabled={m.robot_market} onClick={() => setMode(m.symbol, x)}>{x}</button>
              ))}
            </div>
          </div>
        ))}
        {!(ap?.market_modes ?? []).length && <div className="empty">No market from the MT5 bridge yet.</div>}
      </section>
      <section className="card">
        <h3>App</h3>
        <p className="muted" style={{ fontSize: 13, margin: "0 0 12px" }}>Install: Android Chrome menu ⋮ → "Install app". iPhone Safari → Share → "Add to Home Screen".</p>
        <div className="btns">
          <a className="btn dark" href="/" style={{ textDecoration: "none" }}>Full dashboard</a>
          <button className="btn ghost" onClick={() => { setKey(""); location.reload(); }}>Sign out</button>
        </div>
        <button className="btn ghost" style={{ marginTop: 10 }} onClick={async () => {
          if (!window.confirm("Sign out every phone and browser? Everyone must log in again.")) return;
          try { await post("/api/auth/logout-all"); } catch { /* already out */ }
          setKey(""); location.reload();
        }}>Sign out everywhere</button>
      </section>
    </Sheet>
  );
}

function SettingsGroup({ g, onSaved, say }: { g: Dict; onSaved: (v: Dict) => void; say: (m: string) => void }) {
  const [vals, setVals] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const changed = Object.keys(vals).filter((k) => vals[k] !== String(g.items.find((i: Dict) => i.key === k)?.value ?? ""));
  const save = async () => {
    setBusy(true); buzz();
    try { const r = await post("/api/settings", { changes: Object.fromEntries(changed.map((k) => [k, vals[k]])) }); setVals({}); onSaved(r); }
    catch (e) { say((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <section className="card">
      <h3>{g.name}</h3>
      {g.items.map((i: Dict) => {
        const v = vals[i.key] ?? String(i.value ?? "");
        return (
          <div key={i.key} style={{ padding: "8px 0", borderBottom: "1px solid var(--line)" }}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 10, alignItems: "center", flexWrap: i.kind === "markets" ? "wrap" : "nowrap" }}>
              <label htmlFor={i.key} className="k" style={{ fontSize: 13.5, color: "var(--muted)" }}>{i.label}{i.changed ? <span className="tag">changed</span> : null}</label>
              {i.kind === "choice" ? (
                <select id={i.key} className="field" style={{ width: 130, margin: 0, padding: 8 }} value={v} onChange={(e) => setVals({ ...vals, [i.key]: e.target.value })}>
                  {i.choices.map((c: string) => <option key={c} value={c}>{c}</option>)}
                </select>
              ) : (
                <input id={i.key} className="field num" style={{ width: i.kind === "markets" ? "100%" : 110, flexShrink: 0, margin: 0, padding: 8, textAlign: i.kind === "markets" ? "left" : "right" }}
                  inputMode={i.kind === "markets" ? "text" : "decimal"} value={v} onChange={(e) => setVals({ ...vals, [i.key]: e.target.value })} />
              )}
            </div>
            {i.help && <div className="muted" style={{ fontSize: 11.5, marginTop: 4 }}>{i.help}</div>}
          </div>
        );
      })}
      {changed.length > 0 && (
        <div className="btns" style={{ marginTop: 12 }}>
          <button className="btn ghost" onClick={() => setVals({})}>Undo</button>
          <button className="btn gold" disabled={busy} onClick={save}>Save {changed.length}</button>
        </div>
      )}
    </section>
  );
}

function LiveCard({ live, reload, say }: { live: Dict | null; reload: () => void; say: (m: string) => void }) {
  const [ask, setAsk] = useState(false);
  const [pw, setPw] = useState("");
  const [word, setWord] = useState("");
  const [busy, setBusy] = useState(false);
  if (!live) return null;
  const on = async () => {
    setBusy(true); buzz(30);
    try { await post("/api/live/on", { password: pw, confirm: word }); say("REAL MONEY trading is ON"); setAsk(false); reload(); }
    catch (e) { say((e as Error).message); } finally { setBusy(false); setPw(""); setWord(""); }
  };
  const off = async () => {
    setBusy(true); buzz();
    try { await post("/api/live/off"); say("Real money OFF: demo only"); reload(); } catch (e) { say((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <section className="card" style={live.live ? { borderColor: "rgba(255,107,107,.6)" } : undefined}>
      <h3>Real money</h3>
      {live.live ? (
        <>
          <div className="banner" style={{ marginBottom: 10 }}>REAL MONEY trading is ON: the gold robot and the multi-market robot may trade your real account (the scalper never).</div>
          <button className="btn gold" disabled={busy} onClick={off}>Back to demo only</button>
        </>
      ) : (
        <>
          <Row k="Now" v="OFF: demo accounts only" cls="up" />
          <Row k="Armed on the PC" v={live.armed ? "yes" : "no"} />
          <Row k="Confirmed in window 2" v={live.bridge_confirmed ? "yes" : "no"} />
          {live.why_not
            ? <p className="muted" style={{ fontSize: 12.5, margin: "8px 0 0" }}>Not available: {live.why_not}.</p>
            : <button className="btn red" style={{ marginTop: 10 }} disabled={busy} onClick={() => setAsk(true)}>Switch to REAL money</button>}
        </>
      )}
      {ask && (
        <Sheet onClose={() => setAsk(false)}>
          <h2 className="down">Switch to REAL money?</h2>
          <p>The gold robot and the multi-market robot will trade the real account MT5 is logged into. You can lose money. Telegram is told.</p>
          <input className="field" type="password" autoComplete="current-password" placeholder="Dashboard password" value={pw} onChange={(e) => setPw(e.target.value)} />
          <input className="field" placeholder="Type LIVE to confirm" autoCapitalize="characters" value={word} onChange={(e) => setWord(e.target.value)} />
          <div className="btns">
            <button className="btn ghost" onClick={() => setAsk(false)}>Cancel</button>
            <button className="btn red" disabled={busy || !pw || word !== "LIVE"} onClick={on}>Confirm</button>
          </div>
        </Sheet>
      )}
    </section>
  );
}

function IndicatorCard({ d }: { d?: Dict }) {
  const t: Dict | null = d?.indicators ?? null;
  if (!t) return null;
  const n = (v: unknown) => (isNum(v) ? px(v) : "—");
  return (
    <section className="card">
      <h3>Gold robot · indicators ({d?.rules ? "daily candles" : "closed candles"})</h3>
      <div className="grid3" style={{ marginBottom: 10 }}>
        <Stat l="EMA 20" v={n(t.ema20)} /><Stat l="EMA 50" v={n(t.ema50)} /><Stat l="EMA 200" v={n(t.ema200)} />
        <Stat l="RSI 14" v={isNum(t.rsi) ? t.rsi.toFixed(0) : "—"} cls={isNum(t.rsi) ? (t.rsi >= 70 || t.rsi <= 30 ? "gold" : "") : ""} />
        <Stat l="MACD" v={isNum(t.macd_hist) ? signed(t.macd_hist) : "—"} cls={tone(t.macd_hist)} />
        <Stat l="ATR 14" v={n(t.atr)} />
        <Stat l="BB upper" v={n(t.bb_upper)} /><Stat l="Support" v={n(t.support)} cls="up" /><Stat l="Resistance" v={n(t.resistance)} cls="down" />
      </div>
      <ul className="feed">{(t.read ?? []).map((x: string, i: number) => <li key={i} style={{ gridTemplateColumns: "14px 1fr" }}><span className="gold">•</span><span>{x}</span></li>)}</ul>
    </section>
  );
}

function RulesCard({ r }: { r?: Dict }) {
  if (!r) return null;
  return (
    <section className="card">
      <h3>Risk manager · every trade must pass</h3>
      <Row k="Risk per trade" v={`${r.risk_percent}% of equity (max ${r.max_risk_percent}%)`} />
      <Row k={`Trades this session (${String(r.session ?? "").split(" ").slice(1).join(" ")})`} v={`${r.session_trades} of ${r.max_trades_per_session}`} />
      <Row k="Losing trades in a row" v={`${r.loss_streak} (pause at ${r.max_consecutive_losses || "off"})`} cls={r.paused_until ? "down" : ""} />
      {r.paused_until && <p className="muted" style={{ fontSize: 12.5, margin: "8px 0 0" }}>Paused after losses until {day(r.paused_until)}.</p>}
      <p className="muted" style={{ fontSize: 12.5, margin: "8px 0 0" }}>No martingale, no grid, no averaging down, never without a stop loss. Lots come only from your equity and the stop distance.</p>
    </section>
  );
}

/** The forex session on now (components/sessions.ts), the same as the dashboard's Live page badge. */
function SessionCard() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const id = setInterval(() => setNow(new Date()), 30_000); return () => clearInterval(id); }, []);
  const st = sessionState(now);
  const next = nextChange(now);
  const dot = { highest: "var(--up)", high: "var(--up)", moderate: "var(--gold)", quiet: "var(--muted)", closed: "var(--down)" }[st.activity];
  const lagos = (t: Date) => t.toLocaleString("en-GB", { timeZone: "Africa/Lagos", weekday: "short", hour: "2-digit", minute: "2-digit" });
  return (
    <section className="card" aria-label="Trading session">
      <h3>Session now</h3>
      <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700, fontSize: 16 }}>
        <span aria-hidden="true" style={{ width: 10, height: 10, borderRadius: 99, background: dot, display: "inline-block" }} />
        {st.label}
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, margin: "10px 0" }}>
        {SESSIONS.map((x) => {
          const on = st.open.includes(x.name);
          return <span key={x.name} style={{ fontSize: 12, padding: "3px 9px", borderRadius: 99, border: `1px solid ${on ? "rgba(61,220,151,0.5)" : "var(--line)"}`,
            color: on ? "var(--up)" : "var(--muted)", fontWeight: on ? 700 : 500 }}>{x.name}</span>;
        })}
        {st.goldBreak && <span style={{ fontSize: 12, padding: "3px 9px", borderRadius: 99, border: "1px solid var(--gold)", color: "var(--gold)", fontWeight: 700 }}>Gold break</span>}
      </div>
      <p className="muted" style={{ margin: 0, fontSize: 13 }}>{st.note}</p>
      {next && <p className="muted" style={{ margin: "6px 0 0", fontSize: 12.5 }}>Next: <span style={{ color: "var(--text)" }}>{next.text}</span> in {untilText(now, next.at)} ({lagos(next.at)} Lagos)</p>}
    </section>
  );
}
