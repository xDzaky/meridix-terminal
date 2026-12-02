"""4-Regime Gold Playbook (`src/strategies/xau_alpha_v3.py`).

Implements PRD v5 Section 3 (Regime Router eliminating Filter Starvation):
1. `XAU_BREAKOUT` (Volatility Squeeze / Trend Day): Donchian(20) breakout + rising ADX + macro support
   -> SL 1.6*ATR, TP1 25% @ +1.5R + BEP, TP2 40% @ +3.0R, Runner 35% Chandelier Exit
2. `XAU_SWEEP_SMT` (Manipulation / Sweep Day): Asian/PDH/PDL wick sweep >= 38% in Killzone
   -> SL Sweep + 0.3*ATR (min 1.6*ATR), TP1 30% @ +1.2R + BEP, TP2 50% @ +2.5R, Runner 20% SuperTrend
3. `XAU_VWAP_MEANREV` (Low-Vol Range Day): ADX < 18 & KER < 0.22, extreme +-1.8 sigma VWAP + RSI extreme
   -> SL 1.4*ATR, TP1 60% @ VWAP, TP2 40% @ Opposite Band (no runner)
4. `XAU_SWING_4H` (Multi-Day Macro Swing): 1D/4H aligned + FRED DFII10/DXY supportive, pullback to EMA20
   -> SL 2.0*ATR, TP1 25% @ +2.0R + BEP, TP2 35% @ +3.5R, Runner 40% SuperTrend (overnight swap accounted)
"""

from __future__ import annotations

import numpy as np

from src.core.schemas import AssetSymbol, OHLCVBar
from src.quant.indicators import anchored_vwap, atr, ema, rsi, supertrend
from src.quant.levels import adx
from src.quant.regime import chandelier_exit, kaufman_efficiency_ratio
from src.strategies.base import StrategySignal
from src.strategies.xau_alpha_v2 import _compute_session_levels, is_in_xau_killzone


class XAUAlphaV3:
    """4-Regime Gold Strategy Router (`OR` across 4 specialized playbooks)."""

    asset: AssetSymbol = AssetSymbol.XAUUSD
    warmup_bars: int = 220

    def __init__(self, sl_atr_scale: float = 1.0, adx_scale: float = 1.0) -> None:
        # Perturbation multipliers for Gate G3 (+-15% stability testing)
        self.sl_atr_scale = sl_atr_scale
        self.adx_scale = adx_scale

    def _flat(
        self,
        bar: OHLCVBar,
        atr_val: float,
        trail_lvl: float,
        regime: str,
        score: float,
        reason: str,
        features: dict[str, float],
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
            tp1_pct=0.25,
            tp2_pct=0.40,
            runner_pct=0.35,
            atr_14=round(atr_val, 4),
            trailing_mode="SUPERTREND",
            trailing_level=round(trail_lvl, 2) if trail_lvl > 0 else None,
            blocked_reason=reason,
            features_snapshot=features,
        )

    def on_bar_close(self, bars: list[OHLCVBar], macro_score: float = 0.0) -> StrategySignal:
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
        adx_rising = adx_val > float(adx_arr[-4]) if n >= 5 else False
        rsi_arr = rsi(closes, 14)
        rsi_val = float(rsi_arr[-1])
        ker_val = float(kaufman_efficiency_ratio(closes, 20)[-1])
        st_line_arr, st_dir_arr = supertrend(highs, lows, closes, period=10, multiplier=3.0)
        st_line = float(st_line_arr[-1])
        st_dir = int(st_dir_arr[-1])
        ce_long_arr, ce_short_arr = chandelier_exit(highs, lows, closes, period=22, multiplier=3.0)

        # Daily Anchored VWAP + rolling std for Mean-Reversion bands
        reset_mask = np.zeros(n, dtype=bool)
        for idx in range(1, n):
            if bars[idx].timestamp_utc.date() != bars[idx - 1].timestamp_utc.date():
                reset_mask[idx] = True
        vwap_arr = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
        vwap_val = float(vwap_arr[-1])
        vwap_std = max(float(np.std(closes[-20:] - vwap_arr[-20:])), atr_val * 0.5)
        vwap_z = (bar.close - vwap_val) / vwap_std
        d_vwap = abs(bar.close - vwap_val) / atr_val
        rvol = float(vols[-1] / max(float(np.mean(vols[-21:-1])), 1e-6))

        htf_bull = bar.close > e50[-1] and e50[-1] > e200[-1]
        htf_bear = bar.close < e50[-1] and e50[-1] < e200[-1]
        htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if bar.close > e50[-1] else -0.35))

        raw_score = float(
            np.clip(
                32.0 * htf_bias
                + 20.0 * st_dir
                + 28.0 * float(np.clip(macro_score, -1.0, 1.0))
                + 12.0 * (1.0 if bar.close >= vwap_val else -1.0)
                + 8.0 * float(np.clip((rsi_val - 50.0) / 25.0, -1.0, 1.0)),
                -100.0,
                100.0,
            )
        )

        # Numeric entry context vector for Loss Autopsy & Meta-Labeler
        features: dict[str, float] = {
            "adx": round(adx_val, 3),
            "ker_20": round(ker_val, 4),
            "d_vwap": round(d_vwap, 4),
            "rsi": round(rsi_val, 3),
            "rvol": round(rvol, 3),
            "macro_score": round(macro_score, 4),
            "htf_bias": round(htf_bias, 3),
            "score_abs": round(abs(raw_score), 2),
        }

        # Rollover spread protection (20:30 - 22:59 UTC hard block)
        if 21 <= bar.timestamp_utc.hour <= 22:
            return self._flat(bar, atr_val, st_line, "ROLLOVER", raw_score, "ROLLOVER_SPREAD_BLOCK", features)

        in_kz, _ = is_in_xau_killzone(bar.timestamp_utc)
        in_active_london_ny = 7 <= bar.timestamp_utc.hour <= 17
        a_hi, a_lo, pdh, pdl = _compute_session_levels(bars)
        macro_mult = 1.15 if abs(macro_score) >= 0.15 else 1.0

        # ------------------------------------------------------------------
        # PLAYBOOK 1: Volatility Squeeze / Trend Day Breakout (`XAU_BREAKOUT`)
        # ------------------------------------------------------------------
        if in_active_london_ny and adx_val >= 20.0 * self.adx_scale and (adx_rising or ker_val >= 0.30):
            donch_hi = float(np.max(highs[-21:-1]))
            donch_lo = float(np.min(lows[-21:-1]))
            if bar.close > donch_hi and st_dir > 0 and macro_score >= -0.10 and rvol >= 1.05:
                sl_dist = 1.6 * self.sl_atr_scale * atr_val
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="LONG",
                    setup_name="XAU_BREAKOUT",
                    score=round(max(raw_score, 48.0), 2),
                    regime="TREND_BREAKOUT",
                    entry_price=bar.close,
                    stop_loss=round(bar.close - sl_dist, 2),
                    tp1_price=round(bar.close + 1.50 * sl_dist, 2),
                    tp2_price=round(bar.close + 3.00 * sl_dist, 2),
                    tp1_pct=0.25,
                    tp2_pct=0.40,
                    runner_pct=0.35,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=macro_mult if macro_score > 0.10 else 1.0,
                    trailing_mode="CHANDELIER",
                    trailing_level=round(float(ce_long_arr[-1]), 2),
                    features_snapshot=features,
                )
            if bar.close < donch_lo and st_dir < 0 and macro_score <= -0.05 and htf_bear and rvol >= 1.05:
                sl_dist = 1.6 * self.sl_atr_scale * atr_val
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="SHORT",
                    setup_name="XAU_BREAKOUT",
                    score=round(min(raw_score, -52.0), 2),
                    regime="TREND_BREAKOUT",
                    entry_price=bar.close,
                    stop_loss=round(bar.close + sl_dist, 2),
                    tp1_price=round(bar.close - 1.50 * sl_dist, 2),
                    tp2_price=round(bar.close - 3.00 * sl_dist, 2),
                    tp1_pct=0.25,
                    tp2_pct=0.40,
                    runner_pct=0.35,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=macro_mult if macro_score < -0.10 else 1.0,
                    trailing_mode="CHANDELIER",
                    trailing_level=round(float(ce_short_arr[-1]), 2),
                    features_snapshot=features,
                )

        # ------------------------------------------------------------------
        # PLAYBOOK 2: Manipulation / Liquidity Sweep (`XAU_SWEEP_SMT`)
        # ------------------------------------------------------------------
        if in_kz and d_vwap <= 1.8:
            bar_rng = max(bar.high - bar.low, 1e-6)
            upper_wick = (bar.high - max(bar.open, bar.close)) / bar_rng
            lower_wick = (min(bar.open, bar.close) - bar.low) / bar_rng
            key_highs = [lvl for lvl in (a_hi, pdh) if lvl is not None]
            key_lows = [lvl for lvl in (a_lo, pdl) if lvl is not None]

            if any(bar.low < lvl and bar.close > lvl for lvl in key_lows) and lower_wick >= 0.38:
                if not htf_bear or macro_score >= 0.05:
                    sl_dist = max(bar.close - (bar.low - 0.30 * atr_val), 1.6 * self.sl_atr_scale * atr_val)
                    return StrategySignal(
                        timestamp_utc=bar.timestamp_utc,
                        asset=self.asset,
                        action="LONG",
                        setup_name="XAU_SWEEP_SMT",
                        score=round(max(raw_score, 45.0), 2),
                        regime="SWEEP_REVERSAL",
                        entry_price=bar.close,
                        stop_loss=round(bar.close - sl_dist, 2),
                        tp1_price=round(max(vwap_val, bar.close + 1.20 * sl_dist), 2),
                        tp2_price=round(bar.close + 2.50 * sl_dist, 2),
                        tp1_pct=0.30,
                        tp2_pct=0.50,
                        runner_pct=0.20,
                        atr_14=round(atr_val, 4),
                        risk_multiplier=1.0,
                        trailing_mode="SUPERTREND",
                        trailing_level=round(st_line, 2),
                        force_flatten_utc_hour=20,
                        features_snapshot=features,
                    )

            if any(bar.high > lvl and bar.close < lvl for lvl in key_highs) and upper_wick >= 0.38:
                if not htf_bull or macro_score <= -0.10:
                    sl_dist = max((bar.high + 0.30 * atr_val) - bar.close, 1.6 * self.sl_atr_scale * atr_val)
                    return StrategySignal(
                        timestamp_utc=bar.timestamp_utc,
                        asset=self.asset,
                        action="SHORT",
                        setup_name="XAU_SWEEP_SMT",
                        score=round(min(raw_score, -50.0), 2),
                        regime="SWEEP_REVERSAL",
                        entry_price=bar.close,
                        stop_loss=round(bar.close + sl_dist, 2),
                        tp1_price=round(min(vwap_val, bar.close - 1.20 * sl_dist), 2),
                        tp2_price=round(bar.close - 2.50 * sl_dist, 2),
                        tp1_pct=0.30,
                        tp2_pct=0.50,
                        runner_pct=0.20,
                        atr_14=round(atr_val, 4),
                        risk_multiplier=1.0,
                        trailing_mode="SUPERTREND",
                        trailing_level=round(st_line, 2),
                        force_flatten_utc_hour=20,
                        features_snapshot=features,
                    )

        # ------------------------------------------------------------------
        # PLAYBOOK 3: Low-Volatility Range VWAP Mean-Reversion (`XAU_VWAP_MEANREV`)
        # ------------------------------------------------------------------
        if in_active_london_ny and adx_val < 18.0 * self.adx_scale and ker_val < 0.22:
            if vwap_z <= -1.85 and rsi_val <= 36.0 and macro_score >= -0.20:
                sl_dist = 1.4 * self.sl_atr_scale * atr_val
                tp1_px = max(vwap_val, bar.close + 1.0 * sl_dist)
                tp2_px = max(vwap_val + vwap_std, bar.close + 1.8 * sl_dist)
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="LONG",
                    setup_name="XAU_VWAP_MEANREV",
                    score=round(max(raw_score, 38.0), 2),
                    regime="LOW_VOL_RANGE",
                    entry_price=bar.close,
                    stop_loss=round(bar.close - sl_dist, 2),
                    tp1_price=round(tp1_px, 2),
                    tp2_price=round(tp2_px, 2),
                    tp1_pct=0.60,
                    tp2_pct=0.40,
                    runner_pct=0.0,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=0.85,
                    trailing_mode="SUPERTREND",
                    trailing_level=round(st_line, 2),
                    force_flatten_utc_hour=20,
                    features_snapshot=features,
                )
            if vwap_z >= 1.85 and rsi_val >= 64.0 and macro_score <= 0.15:
                sl_dist = 1.4 * self.sl_atr_scale * atr_val
                tp1_px = min(vwap_val, bar.close - 1.0 * sl_dist)
                tp2_px = min(vwap_val - vwap_std, bar.close - 1.8 * sl_dist)
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="SHORT",
                    setup_name="XAU_VWAP_MEANREV",
                    score=round(min(raw_score, -42.0), 2),
                    regime="LOW_VOL_RANGE",
                    entry_price=bar.close,
                    stop_loss=round(bar.close + sl_dist, 2),
                    tp1_price=round(tp1_px, 2),
                    tp2_price=round(tp2_px, 2),
                    tp1_pct=0.60,
                    tp2_pct=0.40,
                    runner_pct=0.0,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=0.85,
                    trailing_mode="SUPERTREND",
                    trailing_level=round(st_line, 2),
                    force_flatten_utc_hour=20,
                    features_snapshot=features,
                )

        # ------------------------------------------------------------------
        # PLAYBOOK 4: Multi-Day Macro Swing Continuation (`XAU_SWING_4H`)
        # ------------------------------------------------------------------
        if adx_val >= 20.0 * self.adx_scale and d_vwap <= 1.5:
            near_e20_long = bar.low <= e20[-1] + 0.55 * atr_val and bar.close > e9[-1]
            if htf_bull and st_dir > 0 and macro_score >= 0.05 and near_e20_long and 40.0 <= rsi_val <= 65.0:
                sl_dist = 2.0 * self.sl_atr_scale * atr_val
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="LONG",
                    setup_name="XAU_SWING_4H",
                    score=round(max(raw_score, 50.0), 2),
                    regime="MACRO_SWING",
                    entry_price=bar.close,
                    stop_loss=round(bar.close - sl_dist, 2),
                    tp1_price=round(bar.close + 2.00 * sl_dist, 2),
                    tp2_price=round(bar.close + 3.50 * sl_dist, 2),
                    tp1_pct=0.25,
                    tp2_pct=0.35,
                    runner_pct=0.40,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=1.15 if macro_score >= 0.20 else 1.0,
                    trailing_mode="SUPERTREND",
                    trailing_level=round(st_line, 2),
                    features_snapshot=features,
                )

            near_e20_short = bar.high >= e20[-1] - 0.55 * atr_val and bar.close < e9[-1]
            if htf_bear and st_dir < 0 and macro_score <= -0.10 and near_e20_short and 35.0 <= rsi_val <= 60.0:
                sl_dist = 2.0 * self.sl_atr_scale * atr_val
                return StrategySignal(
                    timestamp_utc=bar.timestamp_utc,
                    asset=self.asset,
                    action="SHORT",
                    setup_name="XAU_SWING_4H",
                    score=round(min(raw_score, -55.0), 2),
                    regime="MACRO_SWING",
                    entry_price=bar.close,
                    stop_loss=round(bar.close + sl_dist, 2),
                    tp1_price=round(bar.close - 2.00 * sl_dist, 2),
                    tp2_price=round(bar.close - 3.50 * sl_dist, 2),
                    tp1_pct=0.25,
                    tp2_pct=0.35,
                    runner_pct=0.40,
                    atr_14=round(atr_val, 4),
                    risk_multiplier=1.10 if macro_score <= -0.20 else 1.0,
                    trailing_mode="SUPERTREND",
                    trailing_level=round(st_line, 2),
                    features_snapshot=features,
                )

        return self._flat(bar, atr_val, st_line, "STANDBY", raw_score, "NO_REGIME_SETUP", features)
