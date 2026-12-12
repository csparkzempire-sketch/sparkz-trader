"""
Immutable economic-event records: what was known, from where, and when.

Every record is append-only JSON with a SHA-256 of its canonical content (`record_id`). A correction is a NEW record
that names the one it supersedes; nothing is edited or deleted. Records whose content no longer matches their hash
are reported as TAMPERED and ignored by the evaluation.

Origin of a record (never mixed up):
  LIVE_CAPTURE           written by the running engine at the time (data/news_intel/sessions/<id>.json imported)
  PRE_RELEASE_REFERENCE  figures that provably existed before the release (e.g. committed to git before it)
  RETROSPECTIVE          information retrieved or supplied AFTER the release (official figures, later price history)
Every figure also carries its own provenance: value, kind (OFFICIAL_ACTUAL, PROVIDER_CONSENSUS, REFERENCE_ESTIMATE,
PREVIOUS_PUBLISHED, PREVIOUS_REVISED, OWNER_SUPPLIED ...), source and the time it was retrieved.

Two stores are read together: seed records shipped with the project (reports/news_perf/records.jsonl, reviewed in
git) and the local store written on this PC (data/news_perf/records.jsonl).
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import DATA_DIR, REPORTS_DIR

ORIGINS = ("LIVE_CAPTURE", "PRE_RELEASE_REFERENCE", "RETROSPECTIVE")
CATEGORIES = {"cpi": "inflation", "core_cpi": "inflation", "pce": "inflation", "ppi": "inflation", "nfp": "employment",
              "unemployment": "employment", "earnings": "employment", "gdp": "growth", "retail": "growth",
              "pmi": "growth", "fomc": "central bank", "ecb": "central bank", "boj": "central bank"}
LAGOS = ZoneInfo("Africa/Lagos")


def canonical(rec: dict) -> str:
    return json.dumps({k: v for k, v in rec.items() if k != "record_id"}, sort_keys=True, separators=(",", ":"),
                      default=str)


def digest(rec: dict) -> str:
    return hashlib.sha256(canonical(rec).encode()).hexdigest()


def event_header(key: str, name: str, country: str, currency: str, family: str, release_utc: datetime) -> dict:
    """The event's identity, with the release time in UTC and Africa/Lagos (IANA zones, never a fixed offset)."""
    if release_utc.tzinfo is None:
        raise ValueError("release time must be timezone-aware")
    r = release_utc.astimezone(timezone.utc)
    return {"key": key, "name": name, "country": country, "currency": currency, "family": family,
            "category": CATEGORIES.get(family, "other"), "release_utc": r.isoformat(),
            "release_lagos": r.astimezone(LAGOS).isoformat()}


class RecordStore:
    def __init__(self, local: Path | None = None, seed: Path | None = None, clock=lambda: datetime.now(timezone.utc)):
        self.local = local or DATA_DIR / "news_perf" / "records.jsonl"
        self.seed = seed if seed is not None else REPORTS_DIR / "news_perf" / "records.jsonl"
        self.clock = clock
        self.lock = threading.Lock()

    def append(self, record: dict) -> dict:
        """Write a new record (never overwrites). Returns it with its record_id."""
        if record.get("origin") not in ORIGINS:
            raise ValueError(f"origin must be one of {ORIGINS}")
        if not (record.get("event") or {}).get("key"):
            raise ValueError("record needs event.key")
        rec = {**record, "created_at": record.get("created_at") or self.clock().isoformat(timespec="seconds")}
        rec.pop("record_id", None)
        rec["record_id"] = digest(rec)
        with self.lock:
            if any(r["record_id"] == rec["record_id"] for r in self._read(self.local)):
                return rec                                     # identical record already stored
            self.local.parent.mkdir(parents=True, exist_ok=True)
            with open(self.local, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
        return rec

    @staticmethod
    def _read(path: Path) -> list[dict]:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for x in lines:
            if x.strip():
                try:
                    out.append(json.loads(x))
                except ValueError:
                    out.append({"record_id": None, "tampered": True, "raw": x[:200]})
        return out

    def all(self) -> list[dict]:
        """Every record from both stores, each checked against its hash."""
        out = []
        for where, path in (("seed", self.seed), ("local", self.local)):
            for r in self._read(path):
                ok = r.get("record_id") is not None and digest(r) == r["record_id"]
                out.append({**r, "_store": where, "_integrity": "OK" if ok else "TAMPERED"})
        return out

    def for_event(self, key: str) -> list[dict]:
        """Valid records of one event, oldest first; superseded ones marked."""
        recs = [r for r in self.all() if r["_integrity"] == "OK" and (r.get("event") or {}).get("key") == key]
        superseded = {r.get("supersedes") for r in recs if r.get("supersedes")}
        for r in recs:
            r["_superseded"] = r["record_id"] in superseded
        return sorted(recs, key=lambda r: r.get("created_at") or "")

    def events(self) -> list[dict]:
        seen = {}
        for r in self.all():
            if r["_integrity"] != "OK":
                continue
            ev = r.get("event") or {}
            seen.setdefault(ev.get("key"), ev)
        return sorted(seen.values(), key=lambda e: e.get("release_utc") or "")

    def tampered(self) -> list[dict]:
        return [r for r in self.all() if r["_integrity"] != "OK"]


def from_engine_session(sess: dict) -> dict:
    """A LIVE_CAPTURE record from a news-engine session file (data/news_intel/sessions/<id>.json): the figures,
    snapshots and decision timeline exactly as the engine stored them at the time."""
    rel = datetime.fromisoformat(sess["release"])
    figs = {}
    for k, f in (sess.get("figures") or {}).items():
        figs[k] = {
            "actual": {"value": f.get("actual"), "kind": f.get("actual_kind"), "source": f.get("actual_source"),
                       "retrieved_at": f.get("actual_time")},
            "forecast": {"value": f.get("forecast"), "kind": f.get("forecast_kind"), "source": f.get("forecast_source"),
                         "retrieved_at": f.get("forecast_retrieved_at")},
            "previous": {"value": f.get("previous"), "kind": f.get("previous_kind"), "source": f.get("previous_source")},
            "revised_previous": f.get("previous_revised"),
        }
    return {"origin": "LIVE_CAPTURE",
            "event": event_header(sess["id"], sess.get("title") or sess["id"], "US", sess.get("currency", "USD"), "cpi", rel),
            "figures": figs, "components": ((sess.get("actuals") or {}).get("bls") or {}).get("components"),
            "market": {"snapshots": sess.get("snapshots"), "dxy": sess.get("dxy"), "yields": "DATA UNAVAILABLE"},
            "decisions": sess.get("history") or [], "log": sess.get("log") or [],
            "provenance": {"captured_by": "news intelligence engine", "session_file": f"{sess['id']}.json",
                           "evaluated_at": sess.get("evaluated_at")}}
