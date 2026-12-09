"""
News centre tables (SQLite through the app's existing SQLAlchemy Base, created at start like every other table).

  news_sources           every data source: kind, whether it needs a key, last success / last error
  economic_events        one row per scheduled release (dedupe key: provider-independent `key`), latest values
  news_event_history     every change of an event's forecast / previous / actual, with where it came from
  financial_news         headlines (dedupe: url), never invented: only what a source published
  news_analysis          AI (or rule-based) analyses, per event or headline, labelled with model and time
  news_alerts            alerts that were raised (dedupe: unique key per event and timing)
  news_user_preferences  timezone, alert choices, news-trading policy (one row per name, JSON value)
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models import Base


class NewsSource(Base):
    __tablename__ = "news_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16))                      # calendar / actuals / news / ai
    url: Mapped[str] = mapped_column(String(300), default="")
    needs_key: Mapped[bool] = mapped_column(Boolean, default=False)
    configured: Mapped[bool] = mapped_column(Boolean, default=False)
    last_success: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    items_last: Mapped[int] = mapped_column(Integer, default=0)


class EconomicEvent(Base):
    __tablename__ = "economic_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(160), unique=True)          # date|currency|normalised title
    title: Mapped[str] = mapped_column(String(160))
    country: Mapped[str] = mapped_column(String(8), default="")
    currency: Mapped[str] = mapped_column(String(8), index=True)
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)   # UTC
    all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    impact: Mapped[str] = mapped_column(String(12), index=True)        # High / Medium / Low / Holiday
    forecast: Mapped[str | None] = mapped_column(String(32), nullable=True)
    previous: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actual: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actual_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    family: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)   # cpi, nfp, fomc, ...
    source: Mapped[str] = mapped_column(String(64))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_economic_events_time_impact", "time", "impact"),)


class EventHistory(Base):
    __tablename__ = "news_event_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("economic_events.id"), index=True)
    field: Mapped[str] = mapped_column(String(16))                     # forecast / previous / actual / time / impact
    old: Mapped[str | None] = mapped_column(String(64), nullable=True)
    new: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FinancialNews(Base):
    __tablename__ = "financial_news"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(600), unique=True)
    title: Mapped[str] = mapped_column(String(400))
    source: Mapped[str] = mapped_column(String(64), index=True)
    official: Mapped[bool] = mapped_column(Boolean, default=False)     # a central bank / statistics agency
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)    # the source's own description
    category: Mapped[str] = mapped_column(String(32), default="markets")
    instruments: Mapped[list] = mapped_column(JSON, default=list)


class NewsAnalysis(Base):
    __tablename__ = "news_analysis"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("economic_events.id"), nullable=True, index=True)
    news_id: Mapped[int | None] = mapped_column(ForeignKey("financial_news.id"), nullable=True, index=True)
    stage: Mapped[str] = mapped_column(String(16))                     # pre / post / headline / sentiment
    basis: Mapped[str] = mapped_column(String(200))                    # what it was built from (values at the time)
    engine: Mapped[str] = mapped_column(String(64))                    # model id, or "rules"
    content: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class NewsAlert(Base):
    __tablename__ = "news_alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    dedupe: Mapped[str] = mapped_column(String(200), unique=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("economic_events.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(24))                      # before / released / surprise / headline
    minutes_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(String(12), default="info")     # info / warning / high
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    sent_telegram: Mapped[bool] = mapped_column(Boolean, default=False)


class NewsPreference(Base):
    __tablename__ = "news_user_preferences"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("name"),)
