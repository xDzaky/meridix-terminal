"""Financial News Sentiment Scoring Engine (`ProsusAI/finbert` + Exponential Time Decay).

Implements PRD Section 6.6:
- s_i = P_i(positive) - P_i(negative) in [-1, +1]
- Exponential decay with half-life lambda = 6 hours:
  S_news(t) = sum_i(s_i * w_source,i * exp(-ln(2) * (t - t_i) / 6)) / sum_i(w_source,i * exp(-ln(2) * (t - t_i) / 6))
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

import numpy as np
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from src.core.schemas import ScoredNewsItem
from src.ingestion.news_calendar import RawHeadline

BULLISH_FINANCIAL_TERMS: dict[str, float] = {
    "inflows": 1.8,
    "inflow": 1.8,
    "accumulate": 1.6,
    "purchases": 1.5,
    "breakout": 1.7,
    "bullish": 1.9,
    "holds firm": 1.4,
    "softer dxy": 1.5,
    "yields edge lower": 1.8,
    "real yields lower": 1.9,
    "rate cut": 1.6,
    "liquidity expansion": 1.8,
    "reserves decline": 1.6,
    "outflows from exchanges": 1.6,
    "cushions": 1.1,
    "bolsters": 1.5,
}

BEARISH_FINANCIAL_TERMS: dict[str, float] = {
    "outflows": -1.6,
    "liquidation": -1.8,
    "hawkish": -1.8,
    "rate hike": -1.9,
    "yields surge": -1.9,
    "stronger dollar": -1.5,
    "selloff": -1.9,
    "capitulation": -1.8,
    "hack": -2.2,
    "crackdown": -1.7,
    "rejects": -1.4,
    "breakdown": -1.7,
}


class FinancialSentimentEngine:
    """Scores financial headlines via ProsusAI/finbert (if enabled) or calibrated Financial-VADER."""

    def __init__(self, use_finbert_weights: bool = False, half_life_hours: float = 6.0) -> None:
        self._half_life_hours = half_life_hours
        self._finbert_pipe: Any | None = None
        self._vader = SentimentIntensityAnalyzer()

        if use_finbert_weights:
            try:
                from transformers import pipeline  # type: ignore[import-not-found]

                self._finbert_pipe = pipeline(
                    "text-classification",
                    model="ProsusAI/finbert",
                    top_k=None,
                )
            except (ImportError, OSError, Exception):
                self._finbert_pipe = None

    def score_text(self, text: str) -> tuple[float, float, float]:
        """Return calibrated (prob_positive, prob_negative, prob_neutral) summing to 1.0."""
        if self._finbert_pipe is not None:
            try:
                preds = self._finbert_pipe(text)[0]
                by_lbl = {p["label"].lower(): float(p["score"]) for p in preds}
                p_pos = by_lbl.get("positive", 0.0)
                p_neg = by_lbl.get("negative", 0.0)
                p_neu = by_lbl.get("neutral", max(0.0, 1.0 - p_pos - p_neg))
                return (p_pos, p_neg, p_neu)
            except Exception:
                pass

        base = self._vader.polarity_scores(text)
        lowered = text.lower()
        domain_bias = 0.0
        for phrase, boost in BULLISH_FINANCIAL_TERMS.items():
            if phrase in lowered:
                domain_bias += boost
        for phrase, drag in BEARISH_FINANCIAL_TERMS.items():
            if phrase in lowered:
                domain_bias += drag

        logit_pos = 1.6 * base["pos"] + max(domain_bias, 0.0) * 0.55
        logit_neg = 1.6 * base["neg"] + max(-domain_bias, 0.0) * 0.55
        logit_neu = max(base["neu"], 0.35)

        exps = np.exp([logit_pos, logit_neg, logit_neu])
        probs = exps / np.sum(exps)
        return (float(probs[0]), float(probs[1]), float(probs[2]))

    def score_headlines(self, headlines: list[RawHeadline]) -> list[ScoredNewsItem]:
        scored: list[ScoredNewsItem] = []
        for item in headlines:
            p_pos, p_neg, p_neu = self.score_text(item.headline)
            s_i = float(np.clip(p_pos - p_neg, -1.0, 1.0))
            scored.append(
                ScoredNewsItem(
                    event_id=item.event_id,
                    published_utc=item.published_utc,
                    asset=item.asset,
                    source=item.source,
                    source_weight=item.source_weight,
                    headline=item.headline,
                    url=item.url,
                    tags=list(item.tags),
                    is_live_source=item.is_live_source,
                    prob_positive=round(p_pos, 6),
                    prob_negative=round(p_neg, 6),
                    prob_neutral=round(p_neu, 6),
                    sentiment_score=round(s_i, 6),
                )
            )
        return scored

    def aggregate_decayed_sentiment(
        self, items: list[ScoredNewsItem], now_utc: datetime | None = None
    ) -> float:
        """Compute S_news(t) with exponential decay half-life lambda = 6 hours.

        Strictly ignores any news timestamped in the future (t_i > t) to prevent look-ahead bias!
        """
        if not items:
            return 0.0
        ref = now_utc.astimezone(UTC) if (now_utc and now_utc.tzinfo) else (now_utc or datetime.now(UTC)).replace(tzinfo=UTC)
        ln2 = math.log(2.0)

        numerator = 0.0
        denominator = 0.0
        for item in items:
            if not item.is_live_source and "Offline Fallback" in item.source:
                continue  # BUG-06 Fix: Offline fallback headlines contribute 0.0 weight to S_news
            pub = (
                item.published_utc.astimezone(UTC)
                if item.published_utc.tzinfo
                else item.published_utc.replace(tzinfo=UTC)
            )
            age_hours = (ref - pub).total_seconds() / 3600.0
            if age_hours < 0.0:
                continue  # Anti-leakage guard: never include future headlines
            decay = math.exp(-ln2 * age_hours / self._half_life_hours)
            weight = item.source_weight * decay
            numerator += item.sentiment_score * weight
            denominator += weight

        if denominator <= 1e-12:
            return 0.0
        return float(np.clip(numerator / denominator, -1.0, 1.0))
