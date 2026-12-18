import { useCallback, useEffect, useRef, useState } from "react";
import { AuthError, Dict, get, getKey, login } from "./api";
import { BotScreen, HistoryScreen, HomeScreen, SettingsSheet, StatsScreen, TradeScreen } from "./screens";
import { Icon } from "./ui";

type Tab = "home" | "bot" | "trade" | "history" | "stats";
const TABS: [Tab, string, JSX.Element][] = [["home", "Home", Icon.home], ["bot", "Bot", Icon.bot], ["trade", "Trade", Icon.trade],
  ["history", "History", Icon.history], ["stats", "Stats", Icon.stats]];

export default function App() {
  const [tab, setTab] = useState<Tab>(() => {
    try { return (sessionStorage.getItem("sparkz-tab") as Tab) || "home"; } catch { return "home"; }
  });
  const [s, setS] = useState<Dict | null>(null);
  const [hist, setHist] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [auth, setAuth] = useState(false);
  const [settings, setSettings] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const lastOk = useRef<number>(0);

  const load = useCallback(async () => {
    try {
      const r = await get("/api/mobile/summary");
      setS(r); setErr(null); setAuth(false); lastOk.current = Date.now();
    } catch (e) {
      if (e instanceof AuthError) setAuth(true);
      else setErr(Date.now() - lastOk.current > 15_000 ? "No connection to your SPARKZ server. Is the PC on and SPARKZ running?" : null);
    }
  }, []);
  const loadHist = useCallback(async () => {
    try { setHist(await get("/api/mobile/history")); } catch (e) { if (e instanceof AuthError) setAuth(true); }
  }, []);

  // live: a WebSocket pushes every change within a second; polling every 5 s only while it is down
  const [live, setLive] = useState(false);
  useEffect(() => {
    let ws: WebSocket | null = null, stop = false, retry: ReturnType<typeof setTimeout> | null = null;
    const open = () => {
      if (stop) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws/mobile?token=${encodeURIComponent(getKey())}`);
      ws.onopen = () => setLive(true);
      ws.onmessage = (m) => { try { setS(JSON.parse(m.data)); setErr(null); setAuth(false); lastOk.current = Date.now(); } catch { /* ignore */ } };
      ws.onclose = (e) => {
        setLive(false);
        if (e.code === 4401) { setAuth(true); return; }
        retry = setTimeout(open, 3000);
      };
    };
    open();
    load();
    const t = setInterval(() => { if (document.visibilityState === "visible" && ws?.readyState !== WebSocket.OPEN) load(); }, 5000);
    const v = () => { if (document.visibilityState === "visible" && ws?.readyState !== WebSocket.OPEN) { ws?.close(); open(); } };
    document.addEventListener("visibilitychange", v);
    return () => { stop = true; if (retry) clearTimeout(retry); ws?.close(); clearInterval(t); document.removeEventListener("visibilitychange", v); };
  }, [load, auth]);
  useEffect(() => {
    if (tab !== "history" && tab !== "stats") return;
    loadHist();
    const t = setInterval(() => { if (document.visibilityState === "visible") loadHist(); }, 30_000);
    return () => clearInterval(t);
  }, [tab, loadHist]);
  useEffect(() => { try { sessionStorage.setItem("sparkz-tab", tab); } catch { /* ignore */ } }, [tab]);
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 3500); return () => clearTimeout(t); }, [toast]);

  if (auth) return <Login onDone={() => { setAuth(false); load(); }} />;

  const acc: Dict = s?.account ?? {};
  const type = acc.type as string | undefined;
  const ctx = { s, reload: load, say: setToast };
  return (
    <div className="app">
      <header className="top">
        <img className="logo" src="/icons/icon-192.png" alt="SPARKZ Trader logo" width={34} height={34} />
        <div className="brand">SPARKZ TRADER<small>{s?.symbol ?? "XAUUSD"} · AI</small></div>
        <div className="grow" />
        {type && <span className={`badge ${type === "REAL" ? "real" : ""}`}>{type}</span>}
        <span className={`dot ${s ? (acc.connected ? "on" : "off") : ""}`} title={`${acc.connected ? "MT5 connected" : "MT5 not connected"}${live ? " · live" : " · polling"}`} />
        <button className="iconbtn" aria-label="Settings" onClick={() => setSettings(true)} style={{ width: 38 }}>
          <span style={{ width: 20, height: 20, display: "grid" }}>{Icon.gear}</span>
        </button>
      </header>
      {err && <div className="banner">{err}</div>}
      {!s ? <div className="empty">Connecting to SPARKZ…</div> : !s.ready ? <div className="empty">SPARKZ is starting…</div> : (
        <>
          {tab === "home" && <HomeScreen {...ctx} go={setTab} />}
          {tab === "bot" && <BotScreen {...ctx} />}
          {tab === "trade" && <TradeScreen {...ctx} />}
          {tab === "history" && <HistoryScreen h={hist} />}
          {tab === "stats" && <StatsScreen h={hist} />}
        </>
      )}
      <div className="tabs">
        <nav>
          {TABS.map(([id, name, icon]) => (
            <button key={id} className={tab === id ? "on" : ""} onClick={() => setTab(id)} aria-current={tab === id ? "page" : undefined}>
              {icon}{name}
            </button>
          ))}
        </nav>
      </div>
      {settings && <SettingsSheet {...ctx} onClose={() => setSettings(false)} />}
      {toast && <div className="toast" role="status">{toast}</div>}
    </div>
  );
}

function Login({ onDone }: { onDone: () => void }) {
  const [k, setK] = useState("");
  const [trap, setTrap] = useState("");          // spam trap: hidden field only bots fill in
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!k.trim()) { setErr("Enter the dashboard password."); return; }
    setBusy(true);
    const why = await login(k, trap).catch(() => "no connection to SPARKZ");
    setBusy(false);
    if (why) { setErr(why); setK(""); } else onDone();
  };
  return (
    <div className="app login">
      <img src="/icons/icon-192.png" alt="SPARKZ Trader logo" width={92} height={92} />
      <h1 className="brand" style={{ fontSize: 24, margin: 0 }}>SPARKZ TRADER</h1>
      <p className="muted" style={{ margin: "8px 0 22px" }}>Enter your SPARKZ dashboard password.</p>
      <form onSubmit={(e) => { e.preventDefault(); submit(); }} noValidate>
        <label htmlFor="m-password" className="sr-only">Password</label>
        <input id="m-password" className="field" type="password" autoComplete="current-password" placeholder="Password" required maxLength={200}
          value={k} onChange={(e) => { setK(e.target.value); if (err) setErr(null); }} aria-invalid={!!err} autoFocus />
        <div aria-hidden="true" style={{ position: "absolute", left: -10000, width: 1, height: 1, overflow: "hidden" }}>
          <label htmlFor="m-website">Website</label>
          <input id="m-website" type="text" tabIndex={-1} autoComplete="off" value={trap} onChange={(e) => setTrap(e.target.value)} />
        </div>
        {err && <div className="banner" role="alert">{err}</div>}
        <button className="btn gold" type="submit" disabled={busy}>{busy ? "Checking…" : "Unlock"}</button>
      </form>
      <p className="muted" style={{ fontSize: 12, marginTop: 18 }}>5 wrong passwords lock this device for 15 minutes, and you get a Telegram alert.</p>
      <p className="muted" style={{ fontSize: 12 }}><a href="/privacy" className="gold">Privacy</a> · <a href="/terms" className="gold">Terms</a></p>
    </div>
  );
}
