"""
SUMI - the shared, machine-readable engine result. Every intelligence engine is adapted to this shape so the
orchestrator never has to guess what an engine meant.

  direction   BULLISH | BEARISH | NEUTRAL | MIXED | UNAVAILABLE
  status      AVAILABLE | INSUFFICIENT_DATA | STALE_DATA | ERROR | SHADOW_ONLY
              (SHADOW_ONLY = the engine ran and has a view, but its strategy is not validated to trade)
An UNAVAILABLE direction is never read as NEUTRAL: missing information stays missing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

DIRECTIONS = ("BULLISH", "BEARISH", "NEUTRAL", "MIXED", "UNAVAILABLE")
STATUSES = ("AVAILABLE", "INSUFFICIENT_DATA", "STALE_DATA", "ERROR", "SHADOW_ONLY")
GROUPS = {"A": "price action and candlesticks", "B": "chart geometry and market structure",
          "C": "quantitative and statistical", "D": "economic and fundamental", "E": "cross-market",
          "F": "historical conditional"}


@dataclass
class EngineResult:
    engine: str
    group: str                         # A..F (or "S" for a tradable strategy engine)
    instrument: str
    analysis_time: str                 # ISO UTC
    model_version: str
    status: str
    direction: str
    strength: str | None               # the engine's own label (WEAK..VERY_STRONG), not a probability
    timeframe: str | None
    horizon: str | None
    supporting: list = field(default_factory=list)
    conflicting: list = field(default_factory=list)
    data_quality: str = "UNKNOWN"
    invalidation: list = field(default_factory=list)
    validation: str = "NOT_VALIDATED"  # historical validation status of the engine's signals
    signal: dict | None = None         # an actionable BUY / SELL with its plan, when the engine has one
    pending: dict | None = None        # a developing setup: what must happen, level, timeframe, expiry, invalidation
    detail: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.direction not in DIRECTIONS:
            raise ValueError(f"direction {self.direction!r}")
        if self.status not in STATUSES:
            raise ValueError(f"status {self.status!r}")
        if self.status in ("INSUFFICIENT_DATA", "STALE_DATA", "ERROR"):
            self.direction = "UNAVAILABLE"

    def to_dict(self) -> dict:
        return asdict(self)


def unavailable(engine: str, group: str, instrument: str, t: str, version: str, status: str, why: str) -> EngineResult:
    return EngineResult(engine, group, instrument, t, version, status, "UNAVAILABLE", None, None, None,
                        conflicting=[why], data_quality=status)
