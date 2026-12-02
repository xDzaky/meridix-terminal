"""Decoupled XAU/USD Microstructure Alpha Engine (`src/strategies/xau_alpha_v2.py`).

Implements PRD v4 Section 2:
- Hard Gate #1: Strict Liquidity Session Killzone Filter
  - London Killzone: 07:00 - 10:30 UTC
  - NY / London Overlap Killzone: 12:30 - 16:30 UTC
  - Hard Block: 00:00 - 06:59 UTC (Asian Range Building) & 16:31 - 23:59 UTC (Late NY & Rollover)
- Hard Gate #2: Anti-Chasing Session Anchored VWAP Distance Filter (`d_VWAP <= 1.6`)
- Setup A (`XAU_SWEEP`): Asian High/Low & PDH/PDL wick sweep (`wick_ratio >= 0.40`) + reversal confirmation
- Setup B (`XAU_PULLBACK`): Clean HTF Trend (`EMA50/EMA200`, `ADX > 22`) + VWAP/EMA20 pullback + Asymmetric Short Guard (`LONG >= +35`, `SHORT <= -50`)
- Exits: TP1 (40% @ >= 1.0R -> True BEP), TP2 (40% @ 2.2R), TP3 Runner (20% SuperTrend(10,3), auto-flatten 20:45 UTC).
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from src.core.schemas import AssetSymbol, OHLCVBar
from src.quant.indicators import anchored_vwap, atr, ema, rsi, supertrend
from src.quant.levels import adx
from src.strategies.base import StrategySignal


def is_in_xau_killzone(ts: datetime) -> tuple[bool, str]:
    """Check PRD v4 Section 2.1 strict UTC killzones."""
    mins = ts.hour * 60 + ts.minute
    if 7 * 60 <= mins <= 10 * 60 + 30:
        return True, "LONDON_KILLZONE"
    if 12 * 60 + 30 <= mins <= 16 * 60 + 30:
        return True, "NY_OVERLAP_KILLZONE"
    if mins < 7 * 60:
        return False, "ASIAN_RANGE_BUILD"
    return False, "LATE_NY_ROLLOVER_BLOCK"


def _compute_session_levels(bars: list[OHLCVBar]) -> tuple[float | None, float | None, float | None, float | None]:
    """Compute causal `(asian_high, asian_low, pdh, pdl)` using ONLY bars strictly before current bar."""
    if len(bars) < 2:
        return None, None, None, None
    cur_date = bars[-1].timestamp_utc.date()
    asian_h: list[float] = []
    asian_l: list[float] = []
    prev_day_bars: list[OHLCVBar] = []
    prev_date = None

    for b in reversed(bars[:-1]):
        d = b.timestamp_utc.date()
        if d == cur_date:
            if 0 <= b.timestamp_utc.hour <= 6:
                asian_h.append(b.high)
                asian_l.append(b.low)
        else:
            if prev_date is None:
                prev_date = d
            if d == prev_date:
                prev_day_bars.append(b)
            else:
                break

    a_hi = max(asian_h) if asian_h else None
    a_lo = min(asian_l) if asian_l else None
    pdh = max(b.high for b in prev_day_bars) if prev_day_bars else None
    pdl = min(b.low for b in prev_day_bars) if prev_day_bars else None
    return a_hi, a_lo, pdh, pdl


class XAUAlphaV2:
    """Single Strategy Kernel for Spot Gold (`XAU/USD`), shared by Backtest, Paper, and 24/7 Live."""

    asset: AssetSymbol = AssetSymbol.XAUUSD
    warmup_bars: int = 220

    def __init__(
        self,
        max_vwap_distance_atr: float = 1.6,
        min_sweep_wick_ratio: float = 0.40,
        long_score_threshold: float = 35.0,
        short_score_threshold: float = -50.0,
    ) -> None:
        self.max_vwap_distance_atr = max_vwap_distance_atr
        self.min_sweep_wick_ratio = min_sweep_wick_ratio
        self.long_score_threshold = long_score_threshold
        self.short_score_threshold = short_score_threshold

    def _flat(
        self,
        bar: OHLCVBar,
        atr_val: float,
        st_line: float,
        regime: str,
        score: float,
        reason: str,
        features: dict[str, float | str | bool | None],
    ) -> StrategySignal:
        return StrategySignal(
            timestamp_utc=bar.timestamp_utc,
            asset=self.asset,
            action="FLAT",
            setup_name="NONE",
            score=round(score, 2),
            regime=regime,
            entry_price=bar.close,
            stop_loss=bar.close,
            tp1_price=bar.close,
            tp2_price=bar.close,
            tp1_pct=0.40,
            tp2_pct=0.40,
            runner_pct=0.20,
            atr_14=round(atr_val, 4),
            trailing_mode="SUPERTREND",
            trailing_level=round(st_line, 2) if st_line > 0 else None,
            force_flatten_utc_hour=20,
            blocked_reason=reason,
            features_snapshot=features,
        )

    def on_bar_close(self, bars: list[OHLCVBar], macro_score: float = 0.0) -> StrategySignal:
        """Evaluate closed-bar Gold signal using identical code in Backtest, Demo, and Live."""
        bar = bars[-1]
        n = len(bars)
        if n < 60 or not bar.is_closed:
            return self._flat(bar, bar.close * 0.002, 0.0, "WARMUP", 0.0, "INSUFFICIENT_BARS", {})

        highs = np.array([b.high for b in bars], dtype=np.float64)
        lows = np.array([b.low for b in bars], dtype=np.float64)
        closes = np.array([b.close for b in bars], dtype=np.float64)
        vols = np.array([max(b.volume, 1.0) for b in bars], dtype=np.float64)

        atr_arr = atr(highs, lows, closes, 14)
        atr_val = max(float(atr_arr[-1]), bar.close * 0.0008)
        e9 = ema(closes, 9)
        e20 = ema(closes, 20)
        e50 = ema(closes, 50)
        e200 = ema(closes, 200)
        adx_arr = adx(highs, lows, closes, 14)
        adx_val = float(adx_arr[-1])
        rsi_arr = rsi(closes, 14)
        rsi_val = float(rsi_arr[-1])
        st_line_arr, st_dir_arr = supertrend(highs, lows, closes, period=10, multiplier=3.0)
        st_line = float(st_line_arr[-1])
        st_dir = int(st_dir_arr[-1])

        # Session Anchored VWAP (reset at 00:00 UTC daily)
        reset_mask = np.zeros(n, dtype=bool)
        for idx in range(1, n):
            if bars[idx].timestamp_utc.date() != bars[idx - 1].timestamp_utc.date():
                reset_mask[idx] = True
        vwap_arr = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
        vwap_val = float(vwap_arr[-1])
        d_vwap = abs(bar.close - vwap_val) / atr_val

        # Relative volume (RVOL)
        rvol = float(vols[-1] / max(float(np.mean(vols[-21:-1])), 1e-6))

        # HTF trend alignment (EMA 50 vs EMA 200 + Close vs EMA 50)
        htf_bull = bar.close > e50[-1] and e50[-1] > e200[-1]
        htf_bear = bar.close < e50[-1] and e50[-1] < e200[-1]
        htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if bar.close > e50[-1] else -0.35))

        in_kz, session_tag = is_in_xau_killzone(bar.timestamp_utc)
        a_hi, a_lo, pdh, pdl = _compute_session_levels(bars)
        regime = "TRENDING" if adx_val >= 22.0 else "RANGING"

        features: dict[str, float | str | bool | None] = {
            "session": session_tag,
            "in_killzone": in_kz,
            "vwap": round(vwap_val, 2),
            "d_vwap": round(d_vwap, 3),
            "adx": round(adx_val, 2),
            "rsi": round(rsi_val, 2),
            "rvol": round(rvol, 2),
            "htf_bias": round(htf_bias, 2),
            "macro_score": round(macro_score, 3),
            "asian_high": a_hi,
            "asian_low": a_lo,
            "pdh": pdh,
            "pdl": pdl,
        }

        # Composite score (-100 .. +100) for telemetry & RankIC diagnostics
        raw_score = (
            35.0 * htf_bias
            + 20.0 * st_dir
            + 25.0 * float(np.clip(macro_score, -1.0, 1.0))
            + 12.0 * (1.0 if bar.close >= vwap_val else -1.0)
            + 8.0 * float(np.clip((rsi_val - 50.0) / 25.0, -1.0, 1.0))
        )
        raw_score = float(np.clip(raw_score, -100.0, 100.0))

        # Hard Gate #1: Strict Killzone Filter
        if not in_kz:
            return self._flat(bar, atr_val, st_line, regime, raw_score, f"OUTSIDE_KILLZONE ({session_tag})", features)

        # Hard Gate #2: Anti-Chasing VWAP Distance Filter
        if d_vwap > self.max_vwap_distance_atr:
            return self._flat(bar, atr_val, st_line, regime, raw_score, f"VWAP_OVEREXTENDED (d={d_vwap:.2f})", features)

        # ------------------------------------------------------------------
        # Setup A: Session / PDH-PDL Liquidity Sweep + Structure Shift (XAU_SWEEP)
        # ------------------------------------------------------------------
        bar_range = max(bar.high - bar.low, 1e-6)
        upper_wick = (bar.high - max(bar.open, bar.close)) / bar_range
        lower_wick = (min(bar.open, bar.close) - bar.low) / bar_range
        key_highs = [lvl for lvl in (a_hi, pdh) if lvl is not None]
        key_lows = [lvl for lvl in (a_lo, pdl) if lvl is not None]

        # Bullish Sweep (sweep below AsianLow/PDL + strong lower wick + close back above level)
        swept_low = any(bar.low < lvl and bar.close > lvl for lvl in key_lows)
        if swept_low and lower_wick >= self.min_sweep_wick_ratio and (rvol >= 1.10 or bar.close > e9[-1]):
            # If counter-trend vs 1D/EMA200, require macro confirmation
            if htf_bear and macro_score < 0.05:
                return self._flat(bar, atr_val, st_line, regime, raw_score, "SWEEP_COUNTER_TREND_NO_MACRO", features)
            sl_dist = max(bar.close - (bar.low - 0.35 * atr_val), 1.6 * atr_val)
            sl_px = round(bar.close - sl_dist, 2)
            tp1_px = round(max(vwap_val, bar.close + 1.05 * sl_dist), 2)
            tp2_px = round(bar.close + 2.20 * sl_dist, 2)
            return StrategySignal(
                timestamp_utc=bar.timestamp_utc,
                asset=self.asset,
                action="LONG",
                setup_name="XAU_SWEEP",
                score=round(max(raw_score, 45.0), 2),
                regime=regime,
                entry_price=bar.close,
                stop_loss=sl_px,
                tp1_price=tp1_px,
                tp2_price=tp2_px,
                tp1_pct=0.40,
                tp2_pct=0.40,
                runner_pct=0.20,
                atr_14=round(atr_val, 4),
                risk_multiplier=1.10 if macro_score > 0.15 else 1.0,
                trailing_mode="SUPERTREND",
                trailing_level=round(st_line, 2),
                force_flatten_utc_hour=20,
                features_snapshot=features,
            )

        # Bearish Sweep (sweep above AsianHigh/PDH + strong upper wick + close back below level)
        swept_high = any(bar.high > lvl and bar.close < lvl for lvl in key_highs)
        if swept_high and upper_wick >= self.min_sweep_wick_ratio and (rvol >= 1.10 or bar.close < e9[-1]):
            if htf_bull and macro_score > -0.10:
                return self._flat(bar, atr_val, st_line, regime, raw_score, "SWEEP_SHORT_COUNTER_TREND_NO_MACRO", features)
            sl_dist = max((bar.high + 0.35 * atr_val) - bar.close, 1.6 * atr_val)
            sl_px = round(bar.close + sl_dist, 2)
            tp1_px = round(min(vwap_val, bar.close - 1.05 * sl_dist), 2)
            tp2_px = round(bar.close - 2.20 * sl_dist, 2)
            return StrategySignal(
                timestamp_utc=bar.timestamp_utc,
                asset=self.asset,
                action="SHORT",
                setup_name="XAU_SWEEP",
                score=round(min(raw_score, -55.0), 2),
                regime=regime,
                entry_price=bar.close,
                stop_loss=sl_px,
                tp1_price=tp1_px,
                tp2_price=tp2_px,
                tp1_pct=0.40,
                tp2_pct=0.40,
                runner_pct=0.20,
                atr_14=round(atr_val, 4),
                risk_multiplier=1.0,
                trailing_mode="SUPERTREND",
                trailing_level=round(st_line, 2),
                force_flatten_utc_hour=20,
                features_snapshot=features,
            )

        # ------------------------------------------------------------------
        # Setup B: HTF Trend Pullback to VWAP / EMA20 (XAU_PULLBACK)
        # ------------------------------------------------------------------
        if adx_val > 22.0 and d_vwap <= 1.25:
            # Long Pullback: HTF Bullish + RSI pullback/resume + close > EMA9 + score >= +35
            near_pullback_long = (bar.low <= max(vwap_val, e20[-1]) + 0.45 * atr_val) and (bar.close > e9[-1])
            if (
                htf_bull
                and st_dir > 0
                and near_pullback_long
                and 38.0 <= rsi_val <= 62.0
                and raw_score >= self.long_score_threshold
                and macro_score >= -0.15
            ):
                sl_dist = max(2.0 * atr_val, bar.close - min(bar.low, vwap_val) + 0.45 * atr_val)
                sl_px = round(bar.close - sl_dist, 2)
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="LONG",
                    setup_name="XAU_PULLBACK",
                    score=round(raw_score, 2),
                    regime=regime,
                    entry_price=bar.close,
                    stop_loss=sl_px,
                    tp1_price=round(bar.close + 1.05 * sl_dist, 2),
                    tp2_price=round(bar.close + 2.25 * sl_dist, 2),
                    tp1_pct=0.40,
                    tp2_pct=0.40,
                    runner_pct=0.20,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=1.15 if macro_score > 0.15 else 1.0,
                    trailing_mode="SUPERTREND",
                    trailing_level=round(st_line, 2),
                    force_flatten_utc_hour=20,
                    features_snapshot=features,
                )

            # Short Pullback: Asymmetric Short Guard (score <= -50 AND 1D bearish / bearish macro)
            near_pullback_short = (bar.high >= min(vwap_val, e20[-1]) - 0.45 * atr_val) and (bar.close < e9[-1])
            if (
                htf_bear
                and st_dir < 0
                and near_pullback_short
                and 38.0 <= rsi_val <= 62.0
                and raw_score <= self.short_score_threshold
                and macro_score <= -0.05
            ):
                sl_dist = max(2.0 * atr_val, max(bar.high, vwap_val) - bar.close + 0.45 * atr_val)
                sl_px = round(bar.close + sl_dist, 2)
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="SHORT",
                    setup_name="XAU_PULLBACK",
                    score=round(raw_score, 2),
                    regime=regime,
                    entry_price=bar.close,
                    stop_loss=sl_px,
                    tp1_price=round(bar.close - 1.05 * sl_dist, 2),
                    tp2_price=round(bar.close - 2.25 * sl_dist, 2),
                    tp1_pct=0.40,
                    tp2_pct=0.40,
                    runner_pct=0.20,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=1.0,
                    trailing_mode="SUPERTREND",
                    trailing_level=round(st_line, 2),
                    force_flatten_utc_hour=20,
                    features_snapshot=features,
                )

        return self._flat(bar, atr_val, st_line, regime, raw_score, "NO_SETUP_CONFLUENCE", features)
