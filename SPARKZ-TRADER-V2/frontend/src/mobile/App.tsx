import { useCallback, useEffect, useRef, useState } from "react";
import { AuthError, Dict, get, getKey, setKey } from "./api";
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

  useEffect(() => {
    load();
    const t = setInterval(() => { if (document.visibilityState === "visible") load(); }, 3000);
    const v = () => { if (document.visibilityState === "visible") load(); };
    document.addEventListener("visibilitychange", v);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", v); };
  }, [load]);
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
        <img className="logo" src="/icons/icon-192.png" alt="" />
        <div className="brand">SPARKZ TRADER<small>{s?.symbol ?? "XAUUSD"} · AI</small></div>
        <div className="grow" />
        {type && <span className={`badge ${type === "REAL" ? "real" : ""}`}>{type}</span>}
        <span className={`dot ${s ? (acc.connected ? "on" : "off") : ""}`} title={acc.connected ? "connected" : "not connected"} />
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
  const [k, setK] = useState(getKey());
  return (
    <div className="app login">
      <img src="/icons/icon-512.png" alt="" />
      <div className="brand" style={{ fontSize: 24 }}>SPARKZ TRADER</div>
      <p className="muted" style={{ margin: "8px 0 22px" }}>Enter your SPARKZ dashboard password.</p>
      <form onSubmit={(e) => { e.preventDefault(); setKey(k); onDone(); }}>
        <input className="field" type="password" autoComplete="current-password" placeholder="Password" value={k} onChange={(e) => setK(e.target.value)} autoFocus />
        <button className="btn gold" type="submit">Unlock</button>
      </form>
    </div>
  );
}
