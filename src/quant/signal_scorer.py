"""Composite Multi-Factor Confluence Signal Scorer & Hard Gate Evaluator (`src/quant/signal_scorer.py`).

Implements exact equations & gating logic from PRD Sections 6.1, 6.2, 6.3, and 6.8.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from src.core.config import load_yaml_config
from src.core.schemas import (
    AssetSymbol,
    CompositeSignal,
    FactorBreakdown,
    OHLCVBar,
    SignalDirection,
    SMCStructure,
)
from src.ingestion.xau_stream import classify_gold_trading_session
from src.quant.indicators import (
    atr,
    bollinger_bands,
    detect_rsi_divergence_5bar,
    ema,
    macd,
    rsi,
    sma,
    supertrend,
    ttm_squeeze,
)
from src.quant.levels import compute_levels_context
from src.quant.smc import detect_smc_structure


@dataclass(frozen=True)
class TechnicalDiagnostics:
    htf_bias: float
    trend_score: float
    momentum_score: float
    atr_14: float
    supertrend_level: float
    supertrend_direction: int
    supertrend_flipped: bool
    volatility_spike_2sigma: bool
    squeeze_released: bool


def _single_tf_ema_bias(bars: list[OHLCVBar]) -> float:
    """PRD Section 6.1 single-HTF EMA 50 / EMA 200 alignment score in {-1.0, -0.5, +0.5, +1.0}."""
    if len(bars) < 55:
        return 0.0
    closes = np.array([b.close for b in bars], dtype=np.float64)
    ema50_arr = ema(closes, 50)
    ema200_arr = ema(closes, 200) if len(closes) >= 200 else ema(closes, min(len(closes), 100))

    c_t = float(closes[-1])
    e50 = float(ema50_arr[-1])
    e200 = float(ema200_arr[-1])
    if np.isnan(e50) or np.isnan(e200):
        return 0.0

    if c_t > e50 > e200:
        return 1.0
    if c_t > e200 and e50 <= e200:
        return 0.5
    if c_t < e200 and e50 >= e200:
        return -0.5
    if c_t < e50 < e200:
        return -1.0
    return 0.0


def compute_htf_bias(bars_1w: list[OHLCVBar], bars_1d: list[OHLCVBar]) -> float:
    """B_HTF = 0.4 * b_1W + 0.6 * b_1D."""
    b_1w = _single_tf_ema_bias(bars_1w)
    b_1d = _single_tf_ema_bias(bars_1d)
    return float(np.clip(0.40 * b_1w + 0.60 * b_1d, -1.0, 1.0))


def compute_trend_score(b_htf: float, bars_4h: list[OHLCVBar]) -> tuple[float, float, int, bool]:
    """S_trend = 0.65 * B_HTF + 0.35 * ST_4H.

    Returns (s_trend, supertrend_level, st_dir, st_flipped).
    """
    if len(bars_4h) < 15:
        last_px = bars_4h[-1].close if bars_4h else 0.0
        return (float(np.clip(0.65 * b_htf, -1.0, 1.0)), last_px, 1, False)

    h = np.array([b.high for b in bars_4h], dtype=np.float64)
    lo = np.array([b.low for b in bars_4h], dtype=np.float64)
    c = np.array([b.close for b in bars_4h], dtype=np.float64)

    st_line, st_dir_arr = supertrend(h, lo, c, period=10, multiplier=3.0)
    st_dir = int(st_dir_arr[-1])
    st_flipped = bool(len(st_dir_arr) >= 2 and st_dir_arr[-1] != st_dir_arr[-2])
    st_lvl = float(st_line[-1]) if not np.isnan(st_line[-1]) else float(c[-1])

    s_trend = 0.65 * b_htf + 0.35 * float(st_dir)
    return (float(np.clip(s_trend, -1.0, 1.0)), st_lvl, st_dir, st_flipped)


def compute_momentum_score(bars_exec: list[OHLCVBar]) -> tuple[float, float, bool, bool]:
    """PRD Section 6.2 & 6.3 Momentum + Volatility Breakout Engine.

    Returns (s_mom, atr_14, squeeze_released, vol_spike_2sigma).
    """
    if len(bars_exec) < 36:
        fallback_atr = (bars_exec[-1].high - bars_exec[-1].low) if bars_exec else 1.0
        return (0.0, max(fallback_atr, 1e-4), False, False)

    h = np.array([b.high for b in bars_exec], dtype=np.float64)
    lo = np.array([b.low for b in bars_exec], dtype=np.float64)
    c = np.array([b.close for b in bars_exec], dtype=np.float64)
    v = np.array([b.volume for b in bars_exec], dtype=np.float64)

    rsi_arr = rsi(c, period=14)
    _, _, hist_arr = macd(c, fast_period=12, slow_period=26, signal_period=9)
    atr_arr = atr(h, lo, c, period=14)

    cur_rsi = float(rsi_arr[-1]) if not np.isnan(rsi_arr[-1]) else 50.0
    cur_hist = float(hist_arr[-1]) if not np.isnan(hist_arr[-1]) else 0.0
    cur_atr = (
        float(atr_arr[-1])
        if not np.isnan(atr_arr[-1]) and atr_arr[-1] > 0.0
        else max(float(c[-1]) * 0.003, 1e-4)
    )

    m_rsi = float(np.clip((cur_rsi - 50.0) / 25.0, -1.0, 1.0))
    m_macd = math.tanh(cur_hist / max(cur_atr * 0.25, 1e-9))
    d_div = detect_rsi_divergence_5bar(lo, h, rsi_arr)

    _, sqz_released = ttm_squeeze(h, lo, c)
    bb_up, _, bb_lo, bbw = bollinger_bands(c, period=20, num_std=2.0)

    vol_sma20 = sma(v, 20)
    rvol = (
        float(v[-1]) / float(vol_sma20[-1])
        if not np.isnan(vol_sma20[-1]) and vol_sma20[-1] > 0
        else 1.0
    )
    vol_confirmed_breakout = bool(
        rvol > 1.30
        and (
            sqz_released
            or (not np.isnan(bb_up[-1]) and c[-1] > bb_up[-1])
            or (not np.isnan(bb_lo[-1]) and c[-1] < bb_lo[-1])
        )
    )

    raw_mom = 0.45 * m_rsi + 0.40 * m_macd + d_div

    # Overextension penalty (PRD Section 6.2.1): subtract 0.3 unless volume-confirmed volatility breakout
    if cur_rsi > 75.0 and raw_mom > 0.0 and not vol_confirmed_breakout:
        raw_mom -= 0.30
    elif cur_rsi < 25.0 and raw_mom < 0.0 and not vol_confirmed_breakout:
        raw_mom += 0.30

    # TTM Squeeze release confirmation multiplier (+1.2x)
    if sqz_released:
        raw_mom *= 1.20

    valid_bbw = bbw[~np.isnan(bbw)]
    vol_spike_2sigma = False
    if len(valid_bbw) >= 20:
        mu_bbw = float(np.mean(valid_bbw[:-1]))
        sd_bbw = max(float(np.std(valid_bbw[:-1], ddof=0)), 1e-6)
        vol_spike_2sigma = bool((float(valid_bbw[-1]) - mu_bbw) / sd_bbw > 2.0)

    return (float(np.clip(raw_mom, -1.0, 1.0)), cur_atr, sqz_released, vol_spike_2sigma)


def classify_signal_direction(
    composite_score: float,
    b_htf: float,
    blackout_active: bool,
) -> SignalDirection:
    """PRD Section 6.8 Hard Gate Evaluator:
    - STRONG_BUY:  S_total >= +60 AND B_HTF > 0  AND BLACKOUT_MODE == False
    - BUY:         +35 <= S_total < +60 AND B_HTF >= 0 AND BLACKOUT_MODE == False
                   (or S_total >= +60 when B_HTF == 0, downgraded from STRONG_BUY)
    - NEUTRAL:     -35 < S_total < +35 OR BLACKOUT_MODE == True OR counter-HTF gate blocked
    - SELL:        -60 < S_total <= -35 AND B_HTF <= 0 AND BLACKOUT_MODE == False
                   (or S_total <= -60 when B_HTF == 0, downgraded from STRONG_SELL)
    - STRONG_SELL: S_total <= -60 AND B_HTF < 0  AND BLACKOUT_MODE == False
    """
    if blackout_active:
        return SignalDirection.NEUTRAL

    if composite_score >= 60.0:
        if b_htf > 0.0:
            return SignalDirection.STRONG_BUY
        if b_htf == 0.0:
            return SignalDirection.BUY
        return SignalDirection.NEUTRAL

    if composite_score >= 35.0:
        if b_htf >= 0.0:
            return SignalDirection.BUY
        return SignalDirection.NEUTRAL

    if composite_score <= -60.0:
        if b_htf < 0.0:
            return SignalDirection.STRONG_SELL
        if b_htf == 0.0:
            return SignalDirection.SELL
        return SignalDirection.NEUTRAL

    if composite_score <= -35.0:
        if b_htf <= 0.0:
            return SignalDirection.SELL
        return SignalDirection.NEUTRAL

    return SignalDirection.NEUTRAL


class CompositeSignalScorer:
    """Combines all 6 normalized sub-scores into CompositeSignal with asset-specific calibration."""

    def __init__(self) -> None:
        cfg = load_yaml_config("weights.yaml")
        self._weights: dict[str, dict[str, float]] = cfg.get("composite_weights", {})

    def compute_composite_score(self, asset: AssetSymbol, factors: FactorBreakdown) -> float:
        w = self._weights.get(
            asset.value,
            {
                "trend": 0.20,
                "smc": 0.15,
                "fundamental": 0.22,
                "orderflow": 0.15,
                "momentum": 0.10,
                "kronos": 0.08,
                "news": 0.10,
            },
        )
        weighted = (
            w["trend"] * factors.trend_score
            + w.get("smc", 0.15) * factors.smc_score
            + w["fundamental"] * factors.fundamental_score
            + w["orderflow"] * factors.orderflow_score
            + w["momentum"] * factors.momentum_score
            + w["kronos"] * factors.kronos_score
            + w["news"] * factors.news_score
        )
        return round(float(np.clip(100.0 * weighted, -100.0, 100.0)), 2)

    def evaluate(
        self,
        *,
        asset: AssetSymbol,
        timeframe: str,
        bars_1w: list[OHLCVBar],
        bars_1d: list[OHLCVBar],
        bars_4h: list[OHLCVBar],
        bars_exec: list[OHLCVBar],
        fundamental_score: float,
        orderflow_score: float,
        kronos_score: float,
        news_score: float,
        blackout_active: bool,
        blackout_reason: str | None,
        source_timestamps: dict[str, datetime],
        now_utc: datetime | None = None,
        smc_override: SMCStructure | None = None,
    ) -> tuple[CompositeSignal, TechnicalDiagnostics]:
        ts_utc = now_utc or (bars_exec[-1].timestamp_utc if bars_exec else datetime.now(UTC))
        b_htf = compute_htf_bias(bars_1w, bars_1d)
        s_trend, st_lvl, st_dir, st_flipped = compute_trend_score(b_htf, bars_4h)
        s_mom, cur_atr, sqz_released, vol_spike = compute_momentum_score(bars_exec)
        smc_struct = smc_override or detect_smc_structure(bars_exec, pivot_lookback=5)
        levels = compute_levels_context(asset, bars_exec, bars_1d)
        blended_structure = (
            0.8 * smc_struct.smc_score + 0.2 * levels.levels_score if levels else smc_struct.smc_score
        )

        session_tag = "CRYPTO_24_7"
        adj_orderflow = orderflow_score
        if asset == AssetSymbol.XAUUSD:
            session_tag, sess_mult = classify_gold_trading_session(ts_utc)
            adj_orderflow = float(np.clip(orderflow_score * sess_mult, -1.0, 1.0))

        factors = FactorBreakdown(
            trend_score=round(s_trend, 4),
            smc_score=round(float(np.clip(blended_structure, -1.0, 1.0)), 4),
            fundamental_score=round(float(np.clip(fundamental_score, -1.0, 1.0)), 4),
            orderflow_score=round(float(np.clip(adj_orderflow, -1.0, 1.0)), 4),
            momentum_score=round(s_mom, 4),
            kronos_score=round(float(np.clip(kronos_score, -1.0, 1.0)), 4),
            news_score=round(float(np.clip(news_score, -1.0, 1.0)), 4),
        )

        comp_score = self.compute_composite_score(asset, factors)
        if levels is not None:
            # ADX regime damping: trend-following confluence is unreliable in RANGING markets
            comp_score = round(comp_score * levels.regime_factor, 2)
        direction = classify_signal_direction(comp_score, b_htf, blackout_active)

        sig = CompositeSignal(
            signal_id=f"sig-{asset.name.lower()}-{uuid.uuid4().hex[:10]}",
            timestamp_utc=ts_utc,
            asset=asset,
            timeframe=timeframe,
            direction=direction,
            composite_score=comp_score,
            htf_bias=round(b_htf, 4),
            session_tag=session_tag,
            blackout_active=blackout_active,
            blackout_reason=blackout_reason if blackout_active else None,
            factors=factors,
            smc=smc_struct,
            regime=levels.regime if levels else "UNKNOWN",
            adx=levels.adx if levels else None,
            key_levels=levels.key_levels if levels else {},
            risk_plan=None,
            agent_synthesis=None,
            source_timestamps=source_timestamps,
        )

        diag = TechnicalDiagnostics(
            htf_bias=b_htf,
            trend_score=s_trend,
            momentum_score=s_mom,
            atr_14=cur_atr,
            supertrend_level=st_lvl,
            supertrend_direction=st_dir,
            supertrend_flipped=st_flipped,
            volatility_spike_2sigma=vol_spike,
            squeeze_released=sqz_released,
        )
        return (sig, diag)
