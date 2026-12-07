"""
Every open SPARKZ position in MT5, from the bridge's account report, and closing ONE of them (phone app, dashboard,
the margin guard). Positions SPARKZ did not open are never listed or touched.

  the gold robot          account["positions"]           (magic 26112026)
  the multi-market robot  account["approved_positions"]  (magic 26112027): closed through its proposal, so its
                                                         record stays right
  the scalper (demo)      account["scalp_positions"]     (magic 26112028)

Other positions are closed with a CLOSE_TICKET order (owner "manual"); the robot that owned them sees the position
gone at the next account report and books it, as when you close a trade in MT5 yourself. Closing never opens.
"""

from __future__ import annotations

import itertools
import threading
from datetime import datetime, timezone

ORDER_BASE = 4_000_000_000          # order ids of manual closes (robot ids are small, approvals 2e9+, scalper 3e9+)
_seq = itertools.count(1)
_lock = threading.Lock()
RESULTS: list[dict] = []            # the latest manual-close results, newest last


class PositionError(ValueError):
    pass


def list_positions(book, approvals=None) -> list[dict]:
    acc = book.account_report() or {}
    by_ticket = {}
    if approvals is not None:
        for p in list(approvals.proposals.values()):
            if p.get("ticket") and p.get("status") in ("OPEN", "CLOSING"):
                by_ticket[int(p["ticket"])] = p
    out = []
    for src, key in (("gold robot", "positions"), ("multi-market robot", "approved_positions"),
                     ("scalper (demo)", "scalp_positions")):
        for p in acc.get(key) or []:
            t = int(p["ticket"])
            prop = by_ticket.get(t)
            out.append({"ticket": t, "source": src, "symbol": p.get("symbol") or acc.get("symbol"),
                        "side": p.get("side"), "volume": p.get("volume"), "price_open": p.get("price_open"),
                        "sl": p.get("sl") or None, "tp": p.get("tp") or None, "profit": p.get("profit"),
                        "proposal": prop["id"] if prop else None,
                        "closing": bool(prop and prop.get("status") == "CLOSING") or _pending(book, t)})
    return sorted(out, key=lambda x: -x["ticket"])          # newest first (MT5 tickets grow)


def _pending(book, ticket: int) -> bool:
    return any(o.get("kind") == "CLOSE_TICKET" and int(o.get("ticket", -1)) == ticket
               for o in book.open_orders(owner=None))


def close_position(ticket: int, book, approvals=None, via: str = "phone app") -> dict:
    ticket = int(ticket)
    pos = {p["ticket"]: p for p in list_positions(book, approvals)}
    p = pos.get(ticket)
    if p is None:
        raise PositionError(f"no open SPARKZ position #{ticket} in MT5's latest report")
    if p["closing"]:
        return {**p, "message": "already closing"}
    if p["proposal"] is not None and approvals is not None:
        approvals.close(p["proposal"], via)
        return {**p, "closing": True, "message": f"closing through the multi-market robot (#{p['proposal']})"}
    acc = book.account_report() or {}
    if "close_any" not in (acc.get("features") or []):
        raise PositionError("the MT5 bridge is an older version that can only close positions as a whole: restart "
                            "SPARKZ with START_SPARKZ.bat after updating, or close the trade in MT5")
    with _lock:
        oid = ORDER_BASE + next(_seq)
    book.add({"id": oid, "owner": "manual", "kind": "CLOSE_TICKET", "any": True, "symbol": p["symbol"],
              "ticket": ticket, "created_at": datetime.now(timezone.utc).isoformat(), "via": via})
    return {**p, "closing": True, "message": f"close sent to MT5 ({p['source']})"}


def close_newest(book, approvals=None, via: str = "margin guard") -> str | None:
    pos = [p for p in list_positions(book, approvals) if not p["closing"]]
    if not pos:
        return None
    p = pos[0]
    close_position(p["ticket"], book, approvals, via)
    return f"#{p['ticket']} {p['side']} {p['volume']:g} {p['symbol']} ({p['source']})"


def collect_results(book) -> list[dict]:
    """Manual-close results from the bridge (kept: the last 20)."""
    new = book.take_results("manual")
    with _lock:
        RESULTS.extend({"ticket": r["order"].get("ticket"), "status": r.get("status"), "message": r.get("message"),
                        "price": r.get("price")} for r in new)
        del RESULTS[:-20]
        return list(RESULTS)
