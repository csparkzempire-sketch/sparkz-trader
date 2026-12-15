"""
SPARKZ QUANT - position size from the broker's own specification (MT5 symbol_info, exact symbol only).

  loss per lot at the stop = (|entry - stop| + spread + slippage) / tick_size x tick_value + 2 x commission per lot
  lots                     = floor(equity x risk % / loss per lot / lot step) x lot step
  minimum lot              if that is below the broker's minimum lot, the minimum lot is used ONLY when it still loses
                           no more than MAX risk % (the existing risk rule, RISK_TOO_HIGH otherwise) - never more
  margin                   lots x contract size x price / account leverage must fit the free margin
  swap                     shown per night for the side (broker swap in points x tick value per point); not added to
                           the stop loss (it depends on how long the trade is held)
Nothing is rounded up to make a trade possible. Missing broker numbers -> sizing NOT_AVAILABLE (never guessed).
"""

from __future__ import annotations

import math


def size(side: str, entry: float, stop: float, *, spec: dict | None, equity: float | None, risk_percent: float,
         max_risk_percent: float, spread: float = 0.0, slippage: float = 0.0, commission_per_lot_side: float = 0.0,
         free_margin: float | None = None, leverage: float | None = None, min_lot: float | None = None,
         lot_step: float | None = None) -> dict:
    if spec is None:
        return {"status": "NOT_AVAILABLE", "ok": None, "detail": "no MT5 specification reported for this exact symbol"}
    ts, tv, cs = spec.get("tick_size"), spec.get("tick_value"), spec.get("contract_size")
    vmin = spec.get("volume_min") or min_lot
    vstep = spec.get("volume_step") or lot_step
    for name, v in (("tick_size", ts), ("tick_value", tv), ("contract_size", cs), ("minimum lot", vmin), ("lot step", vstep)):
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            return {"status": "NOT_AVAILABLE", "ok": None, "detail": f"broker {name} missing or invalid ({v!r})"}
    if equity is None or equity <= 0:
        return {"status": "NOT_AVAILABLE", "ok": None, "detail": "no account equity reported by MT5"}
    dist = abs(entry - stop)
    if dist <= 0:
        return {"status": "REJECTED", "ok": False, "code": "STOP_INVALID", "detail": "stop is not away from the entry"}
    per_lot = (dist + spread + slippage) / ts * tv + 2 * commission_per_lot_side
    budget, cap = equity * risk_percent / 100, equity * max_risk_percent / 100
    lots = math.floor(budget / per_lot / vstep + 1e-9) * vstep
    note = ""
    if lots < vmin:
        if vmin * per_lot > cap:
            return {"status": "REJECTED", "ok": False, "code": "RISK_TOO_HIGH",
                    "detail": f"the minimum lot {vmin:g} would lose {vmin * per_lot:,.2f} at the stop, more than "
                              f"{max_risk_percent:g}% of equity ({cap:,.2f}): rejected, the size is not forced"}
        lots, note = vmin, f" (minimum lot; loses {vmin * per_lot / equity:.2%} of equity, within the {max_risk_percent:g}% cap)"
    lots = round(lots, 8)
    out = {"status": "OK", "ok": True, "lots": lots, "loss_at_stop": round(lots * per_lot, 2),
           "risk_percent_of_equity": round(100 * lots * per_lot / equity, 3), "loss_per_lot": round(per_lot, 2),
           "costs_included": {"spread": spread, "slippage": slippage, "commission_per_lot_side": commission_per_lot_side},
           "detail": f"{lots:g} lot risks {lots * per_lot:,.2f}{note}"}
    if leverage and leverage > 0:
        margin = lots * cs * entry / leverage
        out["margin_required"] = round(margin, 2)
        if free_margin is not None and margin > free_margin:
            return {**out, "status": "REJECTED", "ok": False, "code": "MARGIN",
                    "detail": f"needs {margin:,.2f} margin, only {free_margin:,.2f} free"}
    sw = spec.get("swap_long" if side == "BUY" else "swap_short")
    if sw is not None and (spec.get("swap_mode_name") or "").upper() in ("POINTS", "SWAP_BY_POINTS") and spec.get("point"):
        out["swap_per_night"] = round(sw * spec["point"] / ts * tv * lots, 2)
    return out
