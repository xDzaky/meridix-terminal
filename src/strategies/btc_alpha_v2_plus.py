"""BTCAlphaV2+ Champion Strategy (`src/strategies/btc_alpha_v2_plus.py`).

Implements PRD v7 Section 2:
- Locks `BTCAlphaV2` as default Champion (`btc_enable_sweep_recovery = False`).
- Kaufman Efficiency Ratio (`KER_20 < 0.22`) chop filter.
- Spot-Perp CVD + Funding Squeeze (`1.20x` Long when Spot CVD > 0 & Funding Z < -0.8;
  hard block Long when Funding Z > +2.0 & OI surging).
- Adaptive Chandelier Runner:
  - TP1: 30% @ +1.5R + True BEP
  - TP2: 35% @ +3.0R + Lock SL @ +1.5R
  - Runner: 35% @ Chandelier Exit (period=22, mult=3.0 * ATR)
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


class BTCAlphaV2Plus:
    """Champion BTC/USDT strategy kernel shared across Backtest, Paper, and 24/7 Real-Money Live."""

    asset: AssetSymbol = AssetSymbol.BTCUSDT
    warmup_bars: int = 220
    btc_enable_sweep_recovery: bool = False

    def __init__(self, ker_chop_threshold: float = 0.22, entry_score_threshold: float = 35.0) -> None:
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
        rsi_val = float(rsi(closes, 14)[-1])
        _, _, macd_hist = macd(closes, 12, 26, 9)
        _, st_dir_arr = supertrend(highs, lows, closes, period=10, multiplier=3.0)
        st_dir = int(st_dir_arr[-1])

        ker_val = float(kaufman_efficiency_ratio(closes, 20)[-1])
        regime = classify_ker_regime(ker_val)
        ce_long_arr, ce_short_arr = chandelier_exit(highs, lows, closes, period=22, multiplier=3.0)
        w_vol = float(volatility_target_multiplier(closes, bars_per_day=24, lookback_days=14, target_daily_vol=0.025)[-1])

        cvd_deltas = np.array([b.taker_buy_volume - b.taker_sell_volume for b in bars[-10:]], dtype=np.float64)
        if np.all(np.abs(cvd_deltas) < 1e-6):
            cvd_deltas = np.array(
                [b.volume * ((b.close - b.open) / max(b.high - b.low, 1e-6)) for b in bars[-10:]],
                dtype=np.float64,
            )
        d_cvd = float(np.sum(cvd_deltas[-6:]))
        cvd_norm = float(np.tanh(d_cvd / max(float(np.mean(vols[-20:])) * 2.0, 1.0)))

        frs = np.array([b.funding_rate if b.funding_rate is not None else 0.0001 for b in bars[-180:]], dtype=np.float64)
        fr_std = float(np.std(frs))
        z_fr = float((frs[-1] - float(np.mean(frs))) / fr_std) if fr_std > 1e-7 else 0.0
        ois = [b.open_interest for b in bars[-25:] if b.open_interest is not None and b.open_interest > 0]
        d_oi_pct = ((ois[-1] - ois[0]) / ois[0] * 100.0) if len(ois) >= 2 else 0.0

        trend_dir = (
            (0.35 if bar.close > e20[-1] else -0.35)
            + (0.35 if e20[-1] > e50[-1] else -0.35)
            + (0.30 if e50[-1] > e200[-1] else -0.30)
        )
        macd_slope = float(np.tanh((macd_hist[-1] - macd_hist[-2]) / max(atr_val * 0.12, 1e-6)))
        rsi_norm = float(np.clip((rsi_val - 50.0) / 25.0, -1.0, 1.0))

        raw_score = (
            38.0 * trend_dir
            + 20.0 * st_dir
            + 18.0 * cvd_norm
            + 14.0 * float(np.clip(macro_score, -1.0, 1.0))
            + 10.0 * (0.5 * rsi_norm + 0.5 * macd_slope)
        )

        # PRD v7 Section 2: Short Squeeze 1.20x when Spot CVD > 0 & Funding Z < -0.8
        squeeze_boost = d_cvd > 0.0 and z_fr < -0.8
        if squeeze_boost and raw_score > 0:
            raw_score *= 1.20
        crowded_long = z_fr > 2.0 and d_oi_pct > 3.0 and d_cvd <= 0.0
        raw_score = float(np.clip(raw_score, -100.0, 100.0))

        features: dict[str, float | str | bool | None] = {
            "ker_20": round(ker_val, 3),
            "regime": regime,
            "w_vol": round(w_vol, 3),
            "cvd_norm": round(cvd_norm, 3),
            "z_fr": round(z_fr, 2),
            "d_oi_pct": round(d_oi_pct, 2),
            "squeeze_boost": squeeze_boost,
            "crowded_long": crowded_long,
            "sweep_recovery_enabled": False,
        }

        if ker_val < self.ker_chop_threshold:
            return self._flat(bar, atr_val, float(ce_long_arr[-1]), regime, raw_score, f"KER_CHOP_BLOCK ({ker_val:.2f})", features)

        req_score = self.entry_score_threshold if ker_val >= 0.35 else self.entry_score_threshold + 10.0
        sl_dist = 2.0 * atr_val

        if raw_score >= req_score and st_dir > 0:
            if crowded_long:
                return self._flat(bar, atr_val, float(ce_long_arr[-1]), regime, raw_score, "CROWDED_LONG_BLOCK", features)
            return StrategySignal(
                timestamp_utc=bar.timestamp_utc,
                asset=self.asset,
                action="LONG",
                setup_name="BTC_ALPHA_V2_PLUS",
                score=round(raw_score, 2),
                regime=regime,
                entry_price=bar.close,
                stop_loss=round(bar.close - sl_dist, 2),
                tp1_price=round(bar.close + 1.50 * sl_dist, 2),
                tp2_price=round(bar.close + 3.00 * sl_dist, 2),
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
            return StrategySignal(
                timestamp_utc=bar.timestamp_utc,
                asset=self.asset,
                action="SHORT",
                setup_name="BTC_ALPHA_V2_PLUS",
                score=round(raw_score, 2),
                regime=regime,
                entry_price=bar.close,
                stop_loss=round(bar.close + sl_dist, 2),
                tp1_price=round(bar.close - 1.50 * sl_dist, 2),
                tp2_price=round(bar.close - 3.00 * sl_dist, 2),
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
