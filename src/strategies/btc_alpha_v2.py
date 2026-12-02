"""Institutional BTC/USDT Alpha Upgrade Engine (`src/strategies/btc_alpha_v2.py`).

Implements PRD v4 Section 3:
- Kaufman Efficiency Ratio (`KER_20`) Chop Filter:
  - `KER >= 0.35`: CLEAN_TREND (full trend + 35% runner)
  - `0.20 <= KER < 0.35`: TRANSITIONAL (requires CVD/SMC confluence)
  - `KER < 0.20`: CHOP (blocks breakouts)
- Spot-Perp CVD Divergence & 30d Funding Rate Z-Score Matrix:
  - Short Squeeze Setup (`1.25x` Long multiplier): price > support + dCVD > 0 + z_FR < -1.0 + dOI > 0
  - Crowded Long Trap (Hard Block on new Long): z_FR > +2.0 + dOI > +3% + dCVD <= 0
- Volatility-Targeted Position Sizing (`w_vol = clip(0.025 / sigma_realized_14d, 0.5, 1.25)`)
- Fat-Tail Runner Exit: TP1 (+1.2R, 30% -> True BEP), TP2 (+2.5R, 35% -> SL +1.2R),
  TP3 Runner (35%, Chandelier Exit period=22, mult=3.0).
"""

from __future__ import annotations

import numpy as np

from src.core.schemas import AssetSymbol, OHLCVBar
from src.quant.indicators import atr, ema, macd, rsi, supertrend
from src.quant.regime import (
    chandelier_exit,
    classify_ker_regime,
    kaufman_efficiency_ratio,
    volatility_target_multiplier,
)
from src.strategies.base import StrategySignal


class BTCAlphaV2:
    """Single Strategy Kernel for Bitcoin (`BTC/USDT`), shared by Backtest, Paper, and 24/7 Live."""

    asset: AssetSymbol = AssetSymbol.BTCUSDT
    warmup_bars: int = 220

    def __init__(
        self,
        ker_clean_threshold: float = 0.35,
        ker_chop_threshold: float = 0.20,
        entry_score_threshold: float = 35.0,
    ) -> None:
        self.ker_clean_threshold = ker_clean_threshold
        self.ker_chop_threshold = ker_chop_threshold
        self.entry_score_threshold = entry_score_threshold

    def _flat(
        self,
        bar: OHLCVBar,
        atr_val: float,
        ce_level: float,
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
            tp1_pct=0.30,
            tp2_pct=0.35,
            runner_pct=0.35,
            atr_14=round(atr_val, 4),
            trailing_mode="CHANDELIER",
            trailing_level=round(ce_level, 2) if ce_level > 0 else None,
            blocked_reason=reason,
            features_snapshot=features,
        )

    def on_bar_close(self, bars: list[OHLCVBar], macro_score: float = 0.0) -> StrategySignal:
        """Evaluate closed-bar BTC signal identically across Backtest, Demo, and 24/7 Live."""
        bar = bars[-1]
        n = len(bars)
        if n < 60 or not bar.is_closed:
            return self._flat(bar, bar.close * 0.01, 0.0, "WARMUP", 0.0, "INSUFFICIENT_BARS", {})

        highs = np.array([b.high for b in bars], dtype=np.float64)
        lows = np.array([b.low for b in bars], dtype=np.float64)
        closes = np.array([b.close for b in bars], dtype=np.float64)
        vols = np.array([max(b.volume, 1.0) for b in bars], dtype=np.float64)

        atr_arr = atr(highs, lows, closes, 14)
        atr_val = max(float(atr_arr[-1]), bar.close * 0.003)
        e20 = ema(closes, 20)
        e50 = ema(closes, 50)
        e200 = ema(closes, 200)
        rsi_arr = rsi(closes, 14)
        rsi_val = float(rsi_arr[-1])
        _, _, macd_hist = macd(closes, 12, 26, 9)
        _, st_dir_arr = supertrend(highs, lows, closes, period=10, multiplier=3.0)
        st_dir = int(st_dir_arr[-1])

        ker_arr = kaufman_efficiency_ratio(closes, period=20)
        ker_val = float(ker_arr[-1])
        regime = classify_ker_regime(ker_val)
        ce_long_arr, ce_short_arr = chandelier_exit(highs, lows, closes, period=22, multiplier=3.0)
        w_vol_arr = volatility_target_multiplier(closes, bars_per_day=24, lookback_days=14, target_daily_vol=0.025)
        w_vol = float(w_vol_arr[-1])

        # Causal Spot-Perp CVD delta (last 6 bars)
        cvd_deltas = np.array([b.taker_buy_volume - b.taker_sell_volume for b in bars[-10:]], dtype=np.float64)
        if np.all(np.abs(cvd_deltas) < 1e-6):
            # Fallback to candle body volume delta when taker split unavailable
            cvd_deltas = np.array(
                [b.volume * ((b.close - b.open) / max(b.high - b.low, 1e-6)) for b in bars[-10:]],
                dtype=np.float64,
            )
        d_cvd = float(np.sum(cvd_deltas[-6:]))
        cvd_norm = float(np.tanh(d_cvd / max(float(np.mean(vols[-20:])) * 2.0, 1.0)))

        # Funding Rate Z-Score (30d rolling or available bars) & OI 24h delta
        frs = np.array([b.funding_rate if b.funding_rate is not None else 0.0001 for b in bars[-180:]], dtype=np.float64)
        fr_std = float(np.std(frs))
        z_fr = float((frs[-1] - float(np.mean(frs))) / fr_std) if fr_std > 1e-7 else 0.0

        ois = [b.open_interest for b in bars[-25:] if b.open_interest is not None and b.open_interest > 0]
        d_oi_pct = ((ois[-1] - ois[0]) / ois[0] * 100.0) if len(ois) >= 2 else 0.0

        # Trend + Momentum composite (-100 .. +100)
        trend_dir = 0.0
        trend_dir += 0.35 if bar.close > e20[-1] else -0.35
        trend_dir += 0.35 if e20[-1] > e50[-1] else -0.35
        trend_dir += 0.30 if e50[-1] > e200[-1] else -0.30
        macd_slope = float(np.tanh((macd_hist[-1] - macd_hist[-2]) / max(atr_val * 0.12, 1e-6)))
        rsi_norm = float(np.clip((rsi_val - 50.0) / 25.0, -1.0, 1.0))

        raw_score = (
            38.0 * trend_dir
            + 20.0 * st_dir
            + 18.0 * cvd_norm
            + 14.0 * float(np.clip(macro_score, -1.0, 1.0))
            + 10.0 * (0.5 * rsi_norm + 0.5 * macd_slope)
        )

        # Short Squeeze Multiplier (1.25x Long when price > support + dCVD > 0 + z_FR < -1.0 + dOI > 0)
        short_squeeze = bar.close >= e50[-1] and d_cvd > 0.0 and z_fr < -1.0 and d_oi_pct > 0.0
        if short_squeeze and raw_score > 0:
            raw_score *= 1.25

        # Crowded Long Trap Hard Block
        crowded_long_trap = z_fr > 2.0 and d_oi_pct > 3.0 and d_cvd <= 0.0
        raw_score = float(np.clip(raw_score, -100.0, 100.0))

        features: dict[str, float | str | bool | None] = {
            "ker_20": round(ker_val, 3),
            "regime": regime,
            "w_vol": round(w_vol, 3),
            "cvd_norm": round(cvd_norm, 3),
            "z_fr": round(z_fr, 2),
            "d_oi_pct": round(d_oi_pct, 2),
            "short_squeeze": short_squeeze,
            "crowded_long_trap": crowded_long_trap,
            "ce_long": round(float(ce_long_arr[-1]), 2),
            "ce_short": round(float(ce_short_arr[-1]), 2),
            "macro_score": round(macro_score, 3),
        }

        # Chop Filter (PRD v4 Section 3.1: KER < 0.20 blocks breakout entries)
        if ker_val < self.ker_chop_threshold:
            return self._flat(bar, atr_val, float(ce_long_arr[-1]), regime, raw_score, f"KER_CHOP_BLOCK ({ker_val:.2f})", features)

        # Transitional requires stronger CVD confluence
        req_score = self.entry_score_threshold if ker_val >= self.ker_clean_threshold else self.entry_score_threshold + 12.0

        if raw_score >= req_score and st_dir > 0:
            if crowded_long_trap:
                return self._flat(bar, atr_val, float(ce_long_arr[-1]), regime, raw_score, "CROWDED_LONG_TRAP", features)
            if regime == "TRANSITIONAL" and cvd_norm <= 0.05:
                return self._flat(bar, atr_val, float(ce_long_arr[-1]), regime, raw_score, "TRANSITIONAL_NO_CVD", features)

            sl_dist = 2.0 * atr_val
            return StrategySignal(
                timestamp_utc=bar.timestamp_utc,
                asset=self.asset,
                action="LONG",
                setup_name="BTC_SHORT_SQUEEZE" if short_squeeze else "BTC_TREND_V2",
                score=round(raw_score, 2),
                regime=regime,
                entry_price=bar.close,
                stop_loss=round(bar.close - sl_dist, 2),
                tp1_price=round(bar.close + 1.20 * sl_dist, 2),
                tp2_price=round(bar.close + 2.50 * sl_dist, 2),
                tp1_pct=0.30,
                tp2_pct=0.35,
                runner_pct=0.35,
                atr_14=round(atr_val, 4),
                risk_multiplier=w_vol,
                trailing_mode="CHANDELIER",
                trailing_level=round(float(ce_long_arr[-1]), 2),
                features_snapshot=features,
            )

        if raw_score <= -req_score and st_dir < 0:
            if regime == "TRANSITIONAL" and cvd_norm >= -0.05:
                return self._flat(bar, atr_val, float(ce_short_arr[-1]), regime, raw_score, "TRANSITIONAL_NO_CVD", features)

            sl_dist = 2.0 * atr_val
            return StrategySignal(
                timestamp_utc=bar.timestamp_utc,
                asset=self.asset,
                action="SHORT",
                setup_name="BTC_TREND_V2",
                score=round(raw_score, 2),
                regime=regime,
                entry_price=bar.close,
                stop_loss=round(bar.close + sl_dist, 2),
                tp1_price=round(bar.close - 1.20 * sl_dist, 2),
                tp2_price=round(bar.close - 2.50 * sl_dist, 2),
                tp1_pct=0.30,
                tp2_pct=0.35,
                runner_pct=0.35,
                atr_14=round(atr_val, 4),
                risk_multiplier=w_vol,
                trailing_mode="CHANDELIER",
                trailing_level=round(float(ce_short_arr[-1]), 2),
                features_snapshot=features,
            )

        return self._flat(bar, atr_val, float(ce_long_arr[-1]), regime, raw_score, "NO_SETUP_CONFLUENCE", features)
