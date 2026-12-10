"""strategy_decisions: every hybrid-selector decision with its full explanation (kept for later review)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models import Base


class StrategyDecision(Base):
    __tablename__ = "strategy_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    timeframe: Mapped[str] = mapped_column(String(8))
    account: Mapped[str] = mapped_column(String(12))               # real / demo / simulation
    proposed: Mapped[str] = mapped_column(String(24))
    selected: Mapped[str] = mapped_column(String(24), index=True)  # TREND_FOLLOWING / SCALPING / RANGE_STRATEGY / NO_TRADE
    regime: Mapped[str] = mapped_column(String(20))
    side: Mapped[str | None] = mapped_column(String(4), nullable=True)
    source: Mapped[str] = mapped_column(String(40), default="")
    detail: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (Index("ix_strategy_decisions_symbol_time", "symbol", "time"),)
