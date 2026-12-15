"""
SUMI - common historical memory. Append-only JSON lines under data/sumi/ (restart-safe: everything is re-read from
disk; nothing lives only in memory):

  decisions.jsonl   every unified decision (once per closed M15 candle or when the decision changes): time, versions,
                    snapshot hash, engine results, groups, condition, decision, plan, risk authorisation
  snapshots/        the exact snapshot of each recorded decision (gzip) -> replay(decision) re-runs the orchestrator
                    on it and must give the same decision
  shadow.jsonl      shadow signals (engine, side, plan, time) and, after review, their outcome
  risk.jsonl        risk rejections
The other memories stay where they are and are listed in catalogue(): candlestick and chart-pattern memories,
quant observations, news-performance records, trade history (database) - each keeps its own format and versions.
Outcomes are filled in offline (review): nothing here changes production logic.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from app.config import DATA_DIR, REPORTS_DIR
from app.sumi import snapshot as S

ROOT = DATA_DIR / "sumi"


class Memory:
    def __init__(self, root: Path | None = None):
        self.root = root or ROOT
        self.lock = threading.Lock()
        self._last = {}
        for d in self.read("decisions"):                     # restart recovery: the last decision per instrument
            self._last[d["instrument"]] = d

    def _p(self, name: str) -> Path:
        return self.root / f"{name}.jsonl"

    def _append(self, name: str, obj: dict) -> None:
        with self.lock:
            p = self._p(name)
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a") as fh:
                fh.write(json.dumps(obj, default=str) + "\n")

    def read(self, name: str, limit: int | None = None) -> list[dict]:
        try:
            lines = self._p(name).read_text().splitlines()
        except OSError:
            return []
        out = []
        for x in lines[-limit:] if limit else lines:
            try:
                out.append(json.loads(x))
            except ValueError:
                continue                                     # a half-written line after a crash is skipped
        return out

    def record(self, a: dict, snap: dict) -> bool:
        """Store when the M15 candle or the decision changed since the last record for this instrument."""
        m15 = ((snap.get("quality") or {}).get("15m") or {}).get("last")
        prev = self._last.get(a["instrument"])
        if prev and prev.get("m15_candle") == m15 and prev.get("decision") == a.get("decision") and \
                prev.get("reason_code") == a.get("reason_code"):
            return False
        S.save(snap, self.root)
        rec = {"id": f"{a['instrument']}:{snap['hash']}", "instrument": a["instrument"], "time": a["analysis_time"],
               "m15_candle": m15, "snapshot": snap["hash"], "versions": a.get("versions"), "orchestrator": a.get("version"),
               "decision": a.get("decision"), "reason_code": a.get("reason_code"), "explanation": a.get("explanation"),
               "groups": {g: v["direction"] for g, v in (a.get("groups") or {}).items()},
               "condition": (a.get("condition") or {}).get("all"), "plan": a.get("plan"),
               "engines": [{k: e.get(k) for k in ("engine", "status", "direction", "strength", "timeframe", "validation")}
                           for e in a.get("engines") or []],
               "risk": (a.get("risk_authorisation") or {}).get("first_failure")}
        self._append("decisions", rec)
        self._last[a["instrument"]] = rec
        for s in a.get("shadow_signals") or []:
            self._append("shadow", {"time": a["analysis_time"], "instrument": a["instrument"], "snapshot": snap["hash"],
                                    "engine": s.get("engine"), "strategy": s.get("strategy"), "side": s.get("side"),
                                    "plan": s.get("plan"), "outcome": None})
        if a.get("reason_code") == "RISK_REJECTED":
            self._append("risk", {"time": a["analysis_time"], "instrument": a["instrument"], "detail": a.get("explanation"),
                                  "checks": (a.get("risk_authorisation") or {}).get("checks")})
        return True

    def replay(self, rec_id: str, **kw) -> dict:
        """Re-run the orchestrator on the stored snapshot of a decision and compare."""
        from app.sumi.orchestrator import assess
        rec = next((d for d in self.read("decisions") if d["id"] == rec_id), None)
        if rec is None:
            return {"found": False}
        snap = S.load(rec["snapshot"], self.root)
        if snap is None:
            return {"found": True, "snapshot": "missing"}
        a = assess(snap, **kw)
        same_versions = a.get("versions") == rec.get("versions")
        return {"found": True, "recorded": rec["decision"], "replayed": a["decision"],
                "reproduced": a["decision"] == rec["decision"] and a["reason_code"] == rec["reason_code"],
                "same_code_versions": same_versions, "replay_reason": a["reason_code"]}


def catalogue() -> dict:
    """Where every memory lives (one index; each store keeps its own format)."""
    def size(p: Path) -> int | None:
        try:
            return p.stat().st_size
        except OSError:
            return None
    items = {"sumi_decisions": ROOT / "decisions.jsonl", "sumi_shadow_signals": ROOT / "shadow.jsonl",
             "sumi_risk_rejections": ROOT / "risk.jsonl", "quant_observations": DATA_DIR / "quant" / "observations.jsonl",
             "candlestick_memory_15m": DATA_DIR / "candlestick" / "memory_XAUUSD_15m.json.gz",
             "chart_pattern_memory_15m": DATA_DIR / "chart_patterns" / "memory_XAUUSD_15m.json.gz",
             "quant_analogues_1h": DATA_DIR / "quant" / "analogues_XAUUSD_1h.npz",
             "news_performance_records": REPORTS_DIR / "news_perf" / "records.jsonl",
             "quant_model_registry": REPORTS_DIR / "quant" / "model_registry.json"}
    return {k: {"path": str(v), "bytes": size(v)} for k, v in items.items()} | {
        "trades": {"path": "database (trades table)", "bytes": None}}
