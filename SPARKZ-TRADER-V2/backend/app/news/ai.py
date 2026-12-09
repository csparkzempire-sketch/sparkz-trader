"""
AI news analysis with Claude (Anthropic API). Optional: without ANTHROPIC_API_KEY (or an `ant auth login` profile)
nothing is generated and the page says so; the hand-written reference notes (gold_notes.py) are shown instead.

The model gets ONLY facts SPARKZ has from its sources (event, time, impact, forecast, previous, actual, their
source) plus the reference notes, and is told not to add numbers, forecasts or news of its own. Its answer is
structured JSON, stored in news_analysis with the model id and the values it was based on, and always shown labelled
"AI analysis - not an official forecast". It has no access to orders: the news centre never trades.

  ANTHROPIC_API_KEY       the key (or sign in with `ant auth login`)
  NEWS_AI=on|off          default on when credentials exist
  NEWS_AI_MODEL           default claude-opus-5-5
  NEWS_AI_MAX_PER_DAY     default 40 analyses a day (cost cap)
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

MODEL = "claude-opus-5-5"

EVENT_SCHEMA = {
    "type": "object",
    "properties": {
        "event": {"type": "string", "description": "What is scheduled or what happened, using only the given facts."},
        "importance": {"type": "string", "description": "Why a gold trader should care."},
        "market_expectation": {"type": "string",
                               "description": "Only the forecast given in the facts; say 'no forecast available' if none."},
        "result_vs_expectation": {"type": "string",
                                  "description": "If an actual is given: above / below / in line with the forecast, "
                                                 "and by how much. Otherwise 'not released yet'."},
        "bullish_gold_scenario": {"type": "string"},
        "bearish_gold_scenario": {"type": "string"},
        "volatility_expectation": {"type": "string", "enum": ["low", "moderate", "high", "very high"]},
        "market_variables": {"type": "array", "items": {"type": "string"}},
        "ai_interpretation": {"type": "string", "description": "Concise, plain trading language, 2-4 sentences."},
        "facts_used": {"type": "array", "items": {"type": "string"},
                       "description": "Each fact from the input this analysis relies on."},
    },
    "required": ["event", "importance", "market_expectation", "result_vs_expectation", "bullish_gold_scenario",
                 "bearish_gold_scenario", "volatility_expectation", "market_variables", "ai_interpretation",
                 "facts_used"],
    "additionalProperties": False,
}

SENTIMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "sentiment": {"type": "string", "enum": ["bullish", "bearish", "mixed", "neutral"]},
        "score": {"type": "integer", "description": "-100 (very bearish for gold) to 100 (very bullish)"},
        "reasons": {"type": "array", "items": {"type": "string"},
                    "description": "Each reason must cite a headline from the list by its number, e.g. '[3] ...'."},
        "headlines_used": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["sentiment", "score", "reasons", "headlines_used"],
    "additionalProperties": False,
}

SYSTEM = """You are the news analyst inside SPARKZ, a gold (XAUUSD) trading dashboard. You explain economic releases \
and headlines to a retail trader in plain trading language.

Rules - they matter more than anything else:
- Use ONLY the facts in the user message. Never add economic figures, forecasts, analyst opinions, quotes, dates or \
news that are not in the message. If something is missing, say it is not available.
- Keep facts (values from the sources), forecasts (the consensus given) and scenarios (what could happen) clearly \
separate. Scenarios are conditional ("if ... then gold could ...").
- Never say a reaction will happen; say what has tended to happen and that price must confirm it. Markets often react \
to the details, revisions and guidance more than the headline number, and they can price news in beforehand.
- Do not give trade instructions (no entries, lot sizes or "buy now"). The trading robot has its own rules.
- Be concise."""


class NewsAI:
    def __init__(self, env=os.environ, client=None, clock=lambda: datetime.now(timezone.utc)):
        self.enabled = env.get("NEWS_AI", "on").strip().lower() not in ("off", "0", "false", "no")
        self.model = env.get("NEWS_AI_MODEL", MODEL).strip() or MODEL
        try:
            self.max_per_day = max(0, int(env.get("NEWS_AI_MAX_PER_DAY", "40")))
        except ValueError:
            self.max_per_day = 40
        from pathlib import Path
        profile = Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "anthropic"   # `ant auth login`
        self.has_key = bool(env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN") or client is not None
                            or env.get("ANTHROPIC_PROFILE") or profile.is_dir())
        self._client = client
        self.clock = clock
        self.used: dict[str, int] = {}
        self.last_error: str | None = None

    # ------------------------------------------------------------------ availability
    def available(self) -> tuple[bool, str]:
        if not self.enabled:
            return False, "AI analysis is off (NEWS_AI=off)"
        if self._client is None:
            try:
                import anthropic  # noqa: F401
            except ImportError:
                return False, "the 'anthropic' package is not installed (pip install -r requirements.txt)"
            if not self.has_key:
                return False, ("no Anthropic credentials: run `ant auth login` on this PC, or set ANTHROPIC_API_KEY "
                               "in .env (see the README)")
        day = self.clock().strftime("%Y-%m-%d")
        if self.used.get(day, 0) >= self.max_per_day:
            return False, f"today's AI limit is used ({self.max_per_day}, NEWS_AI_MAX_PER_DAY)"
        return True, "ready"

    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(max_retries=2, timeout=90.0)
        return self._client

    # ------------------------------------------------------------------ calls
    def _ask(self, prompt: str, schema: dict, max_tokens: int = 3000) -> dict:
        ok, why = self.available()
        if not ok:
            raise RuntimeError(why)
        import anthropic
        day = self.clock().strftime("%Y-%m-%d")
        self.used[day] = self.used.get(day, 0) + 1
        try:
            r = self.client().beta.messages.create(
                model=self.model, max_tokens=max_tokens, system=SYSTEM,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
        except anthropic.AuthenticationError:
            self.last_error = "the Anthropic API key was refused (check ANTHROPIC_API_KEY)"
            raise RuntimeError(self.last_error)
        except anthropic.RateLimitError:
            self.last_error = "Anthropic rate limit reached; try again later"
            raise RuntimeError(self.last_error)
        except anthropic.APIStatusError as e:
            self.last_error = f"Anthropic API error {e.status_code}"
            raise RuntimeError(self.last_error)
        except anthropic.APIConnectionError:
            self.last_error = "cannot reach the Anthropic API (network)"
            raise RuntimeError(self.last_error)
        if r.stop_reason == "refusal":
            self.last_error = "the model declined this request"
            raise RuntimeError(self.last_error)
        if r.stop_reason == "max_tokens":
            self.last_error = "the analysis was cut off (max_tokens)"
            raise RuntimeError(self.last_error)
        text = next((b.text for b in r.content if b.type == "text"), "")
        self.last_error = None
        out = json.loads(text)
        out["_model"] = getattr(r, "model", self.model)
        return out

    def analyse_event(self, ev: dict, note: dict | None, headlines: list[dict]) -> dict:
        facts = [f"Event: {ev['title']}", f"Currency / country: {ev['currency']}",
                 f"Scheduled: {ev['time']} (UTC)", f"Impact (calendar rating): {ev['impact']}",
                 f"Forecast (consensus from the calendar source): {ev.get('forecast') or 'not available'}",
                 f"Previous: {ev.get('previous') or 'not available'}",
                 f"Actual: {ev.get('actual') or 'not released yet / not available'}"
                 + (f" (source: {ev['actual_source']})" if ev.get('actual') and ev.get('actual_source') else ""),
                 f"Calendar source: {ev.get('source')}"]
        ref = ""
        if note:
            ref = (f"\nSPARKZ reference notes for this kind of release (general relationships, not about this release):\n"
                   f"- Why it matters: {note['why']}\n- Conditions that have tended to support gold: {note['gold_up']}\n"
                   f"- Conditions that have tended to pressure gold: {note['gold_down']}\n"
                   f"- Usual size of the reaction on gold: {note['volatility']}\n"
                   f"- Variables to watch: {', '.join(note['watch'])}")
        hl = ""
        if headlines:
            hl = "\nRecent headlines from SPARKZ's feeds (titles only, may be unrelated):\n" + "\n".join(
                f"- {h['title']} ({h['source']}, {h['published'] or 'time unknown'})" for h in headlines[:12])
        stage = "after the release" if ev.get("actual") else "before the release"
        prompt = (f"Analyse this economic event for a gold (XAUUSD) trader, {stage}.\n\nFacts:\n" + "\n".join(
            f"- {f}" for f in facts) + ref + hl +
            "\n\nAnswer in the JSON format. Use only these facts; where a value is not available say so.")
        return self._ask(prompt, EVENT_SCHEMA)

    def sentiment(self, headlines: list[dict]) -> dict:
        lines = "\n".join(f"[{i}] {h['title']} ({h['source']}, {h['published'] or 'time unknown'})"
                          for i, h in enumerate(headlines[:40], 1))
        prompt = ("Rate the overall tone of these recent headlines FOR GOLD (XAUUSD) - not a forecast, just what the "
                  "headlines themselves suggest. Cite the headline numbers you rely on; ignore unrelated ones.\n\n" + lines)
        return self._ask(prompt, SENTIMENT_SCHEMA, max_tokens=2000)
