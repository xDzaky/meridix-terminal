"""Event-Driven Multi-Year Backtesting Engine (`src/backtest/multiyear_engine.py`).

Implements PRD v3 Sections 2, 3, 4 & 5:
- 5-Stage Institutional Decision Funnel:
    1. Event/Rollover Gate (no new XAU entries during 21:00 UTC rollover)
    2. Higher Timeframe (1D & 4H) Directional Bias Filter (causal forward-fill, zero look-ahead)
    3. Market Regime Classification (`TRENDING` ADX>=25, `RANGING` ADX<20, `HIGH_VOL` ATR>2.2*SMA50)
    4. Tactical Entry Trigger on closed bars (confluence of HTF + SuperTrend + Momentum + RVOL)
    5. Active Trade Lifecycle (`PositionManager` with True BEP, Partial TP, Runner Trail, Time Stop)
- Capital compounding, IDR/USD conversion, XAU micro-lot floor guard & DD throttle (`CapitalSizer`).
- Vectorized precomputation of causal indicators for < 2s multi-year execution (2020-2026).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from src.analytics.loss_autopsy import analyze_trade_excursion, summarize_loss_autopsy
from src.backtest.diagnostics import run_factor_ablation_diagnostics
from src.backtest.report_metrics import compute_backtest_summary
from src.core.schemas import (
    AssetSymbol,
    EquityPoint,
    FactorDiagnosticItem,
    MarketRegime,
    MultiYearBacktestRequest,
    MultiYearBacktestResponse,
    OHLCVBar,
    TradeRecord,
)
from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake
from src.execution.capital_sizer import CapitalSizer
from src.execution.position_manager import ManagedPosition, PositionManager
from src.quant.indicators import atr, ema, macd, rsi, supertrend
from src.quant.levels import adx
from src.quant.quant_alpha_v4 import load_fred_macro_pit
from src.quant.regime import chandelier_exit, kaufman_efficiency_ratio


@dataclass
class PrecomputedFeatures:
    bars: list[OHLCVBar]
    closes: np.ndarray
    highs: np.ndarray
    lows: np.ndarray
    atr_14: np.ndarray
    atr_sma50: np.ndarray
    adx_14: np.ndarray
    st_line: np.ndarray
    st_dir: np.ndarray
    htf_bias: np.ndarray
    macro_pit: np.ndarray
    secular_bull_1d: np.ndarray
    ker_20: np.ndarray
    ce_long: np.ndarray
    ce_short: np.ndarray
    regimes: list[MarketRegime]
    composite_scores: np.ndarray
    factor_scores: dict[str, np.ndarray]
    ltf_bos_dir: np.ndarray


def _sma_causal(arr: np.ndarray, period: int) -> np.ndarray:
    n = len(arr)
    out = np.empty(n, dtype=np.float64)
    csum = np.cumsum(np.insert(arr, 0, 0.0))
    for i in range(n):
        start = max(0, i - period + 1)
        out[i] = (csum[i + 1] - csum[start]) / (i - start + 1)
    return out


def _align_htf_bias_causal(df_exec: pd.DataFrame, target_rule: str) -> np.ndarray:
    """Compute strictly causal HTF EMA50/EMA200 directional bias mapped onto `df_exec`."""
    n = len(df_exec)
    if n == 0:
        return np.zeros(0, dtype=np.float64)

    work = df_exec.set_index("timestamp_utc")
    htf = (
        work.resample(target_rule, label="left", closed="left")
        .agg({"close": "last"})
        .dropna()
    )
    if len(htf) < 15:
        return np.zeros(n, dtype=np.float64)

    c_htf = htf["close"].to_numpy(dtype=np.float64)
    e20 = ema(c_htf, 20)
    e50 = ema(c_htf, 50)
    e200 = ema(c_htf, 200)

    # Bias in [-1, +1]
    raw_bias = np.zeros(len(c_htf), dtype=np.float64)
    for i in range(len(c_htf)):
        score = 0.0
        if c_htf[i] > e50[i]:
            score += 0.45
        else:
            score -= 0.45
        if e20[i] > e50[i]:
            score += 0.30
        else:
            score -= 0.30
        if e50[i] > e200[i]:
            score += 0.25
        else:
            score -= 0.25
        raw_bias[i] = score

    # Shift by 1 HTF bar so execution bars ONLY see COMPLETED higher-timeframe closes (zero look-ahead!)
    shifted = np.roll(raw_bias, 1)
    shifted[0] = 0.0
    htf_series = pd.Series(shifted, index=htf.index)
    aligned = htf_series.reindex(df_exec["timestamp_utc"], method="ffill").fillna(0.0)
    return aligned.to_numpy(dtype=np.float64)


def precompute_features(df: pd.DataFrame, asset: AssetSymbol, timeframe: str) -> PrecomputedFeatures:
    """Compute all strictly causal multi-timeframe features and composite signal scores."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    volumes = df["volume"].to_numpy(dtype=np.float64)

    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    atr_14 = atr(highs, lows, closes, 14)
    atr_sma50 = _sma_causal(atr_14, 50)
    adx_14 = adx(highs, lows, closes, 14)
    st_line, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    rsi_14 = rsi(closes, 14)
    _, _, macd_hist = macd(closes, 12, 26, 9)
    vol_sma20 = _sma_causal(volumes, 20)

    # Strictly causal HTF directional bias (1D + 4H) + Point-in-Time FRED Macro + Secular Bull Guard
    bias_1d = _align_htf_bias_causal(df, "1D")
    bias_4h = _align_htf_bias_causal(df, "4h")
    htf_bias = np.clip(0.60 * bias_1d + 0.40 * bias_4h, -1.0, 1.0)
    macro_pit = load_fred_macro_pit(df["timestamp_utc"], asset)
    ker_20 = kaufman_efficiency_ratio(closes, 20)
    ce_long, ce_short = chandelier_exit(highs, lows, closes, period=22, multiplier=3.0)

    # Causal 1D Secular Bull Flag (1D Close > EMA50 > EMA200 and rising EMA50 slope)
    work_1d = df.set_index("timestamp_utc").resample("1D", label="left", closed="left").agg({"close": "last"}).dropna()
    if len(work_1d) >= 25:
        c1d = work_1d["close"].to_numpy(dtype=np.float64)
        e50_1d = ema(c1d, 50)
        e200_1d = ema(c1d, 200)
        slope_1d = np.zeros(len(c1d), dtype=np.float64)
        slope_1d[15:] = e50_1d[15:] - e50_1d[:-15]
        sec_bull_raw = ((c1d > e50_1d) & (e50_1d > e200_1d) & (slope_1d > 0.0)).astype(np.float64)
        sec_bull_s = pd.Series(sec_bull_raw, index=work_1d.index).shift(1).fillna(0.0)
        secular_bull_1d = sec_bull_s.reindex(pd.DatetimeIndex(df["timestamp_utc"]), method="ffill").fillna(0.0).to_numpy(dtype=np.float64)
    else:
        secular_bull_1d = np.zeros(n, dtype=np.float64)

    # Rolling 10-bar Donchian BOS (strictly using prior bars [i-10 : i])
    ltf_bos_dir = np.zeros(n, dtype=np.int32)
    f_trend = np.zeros(n, dtype=np.float64)
    f_smc = np.zeros(n, dtype=np.float64)
    f_momentum = np.zeros(n, dtype=np.float64)
    f_flow = np.zeros(n, dtype=np.float64)
    regimes: list[MarketRegime] = []

    for i in range(n):
        # 1. Regime classification (PRD 2.1 Tahap 3)
        if atr_sma50[i] > 0 and atr_14[i] > 2.2 * atr_sma50[i]:
            reg = MarketRegime.HIGH_VOL
        elif adx_14[i] >= 25.0:
            reg = MarketRegime.TRENDING
        elif adx_14[i] < 20.0:
            reg = MarketRegime.RANGING
        else:
            reg = MarketRegime.TRENDING if (htf_bias[i] * st_dir[i] > 0) else MarketRegime.RANGING
        regimes.append(reg)

        # 2. Trend factor (HTF + EMA stack + SuperTrend)
        ema_stack = 0.0
        ema_stack += 0.35 if closes[i] > e50[i] else -0.35
        ema_stack += 0.30 if e20[i] > e50[i] else -0.30
        ema_stack += 0.35 if e50[i] > e200[i] else -0.35
        f_trend[i] = float(np.clip(0.50 * htf_bias[i] + 0.30 * ema_stack + 0.20 * st_dir[i], -1.0, 1.0))

        # 3. Causal SMC / Structure BOS + Pullback zone
        if i >= 12:
            prev_hi = float(np.max(highs[i - 10 : i]))
            prev_lo = float(np.min(lows[i - 10 : i]))
            if closes[i] > prev_hi:
                ltf_bos_dir[i] = 1
                f_smc[i] = 0.85
            elif closes[i] < prev_lo:
                ltf_bos_dir[i] = -1
                f_smc[i] = -0.85
            else:
                # Pullback near EMA20/50 in trend direction
                dist_atr = (closes[i] - e20[i]) / max(atr_14[i], 1e-6)
                if htf_bias[i] > 0.2 and -1.2 <= dist_atr <= 0.8:
                    f_smc[i] = 0.45
                elif htf_bias[i] < -0.2 and -0.8 <= dist_atr <= 1.2:
                    f_smc[i] = -0.45

        # 4. Momentum factor (RSI pullback-in-trend + MACD histogram slope; avoids chasing RSI > 72 / < 28)
        if rsi_14[i] > 72.0:
            rsi_norm = -0.35
        elif rsi_14[i] < 28.0:
            rsi_norm = 0.35
        else:
            rsi_norm = float(np.clip((rsi_14[i] - 50.0) / 22.0, -1.0, 1.0))
        macd_slope = 0.0
        if i >= 1:
            diff_m = macd_hist[i] - macd_hist[i - 1]
            macd_slope = float(np.tanh(diff_m / max(atr_14[i] * 0.12, 1e-6)))
        f_momentum[i] = float(np.clip(0.50 * rsi_norm + 0.50 * macd_slope, -1.0, 1.0))

        # 5. Volume & Order-Flow thrust (RVOL * candle body direction, damped when overextended > 2.4 ATR from EMA20)
        rvol = volumes[i] / max(vol_sma20[i], 1e-6)
        bar_range = max(highs[i] - lows[i], 1e-6)
        body_bias = (closes[i] - opens[i]) / bar_range
        ext_atr = abs(closes[i] - e20[i]) / max(atr_14[i], 1e-6)
        chase_damp = 0.35 if ext_atr > 2.4 else 1.0
        f_flow[i] = float(np.clip(body_bias * min(rvol, 2.2) * 0.70 * chase_damp, -1.0, 1.0))

    # Weighted composite score in [-1.0, +1.0] (HTF Trend + SMC lead)
    composite = np.clip(
        0.52 * f_trend + 0.22 * f_smc + 0.14 * f_momentum + 0.12 * f_flow,
        -1.0,
        1.0,
    )

    # Convert rows to OHLCVBar objects once
    tf_label = timeframe.upper() if timeframe.lower() in {"1h", "4h", "1d"} else timeframe.lower()
    bars: list[OHLCVBar] = []
    ts_list = df["timestamp_utc"].tolist()
    for i in range(n):
        ts = ts_list[i]
        dt = ts.to_pydatetime() if isinstance(ts, pd.Timestamp) else datetime.fromisoformat(str(ts)).replace(tzinfo=UTC)
        bars.append(
            OHLCVBar(
                timestamp_utc=dt,
                asset=asset,
                timeframe=tf_label,
                open=float(opens[i]),
                high=float(highs[i]),
                low=float(lows[i]),
                close=float(closes[i]),
                volume=float(volumes[i]),
                is_closed=True,
            )
        )

    return PrecomputedFeatures(
        bars=bars,
        closes=closes,
        highs=highs,
        lows=lows,
        atr_14=atr_14,
        atr_sma50=atr_sma50,
        adx_14=adx_14,
        st_line=st_line,
        st_dir=st_dir,
        htf_bias=htf_bias,
        macro_pit=macro_pit,
        secular_bull_1d=secular_bull_1d,
        ker_20=ker_20,
        ce_long=ce_long,
        ce_short=ce_short,
        regimes=regimes,
        composite_scores=composite,
        factor_scores={
            "trend": f_trend,
            "smc": f_smc,
            "momentum": f_momentum,
            "orderflow": f_flow,
        },
        ltf_bos_dir=ltf_bos_dir,
    )


def simulate_slice(
    features: PrecomputedFeatures,
    asset: AssetSymbol,
    start_idx: int,
    end_idx: int,
    sizer: CapitalSizer,
    pos_mgr: PositionManager,
    entry_threshold: float = 0.36,
    trade_id_start: int = 1,
) -> tuple[list[TradeRecord], list[EquityPoint], int]:
    """Run causal bar-by-bar simulation on `[start_idx, end_idx)` with zero look-ahead."""
    trades: list[TradeRecord] = []
    equity_curve: list[EquityPoint] = []
    active_pos: ManagedPosition | None = None
    next_trade_id = trade_id_start

    # SL multiplier per asset (PRD 3.2: 1.5 XAU, 2.0 BTC)
    base_sl_mult = 1.5 if asset == AssetSymbol.XAUUSD else 2.0
    cooldown_bars = 0

    for i in range(start_idx, end_idx):
        bar = features.bars[i]
        cur_atr = max(float(features.atr_14[i]), bar.close * 0.001)
        cur_st = float(features.st_line[i]) if features.st_line[i] > 0 else None

        # 1. Step active position first
        if active_pos is not None:
            # PRD v7 BUG-02 Fix: Only trigger BEP on delayed +1.5R (do NOT prematurely arm BEP on noisy LTF BOS!)
            trail_lvl = (
                float(features.ce_long[i] if active_pos.side == "LONG" else features.ce_short[i])
                if asset == AssetSymbol.BTCUSDT
                else cur_st
            )
            closed = pos_mgr.step_bar(
                active_pos,
                bar=bar,
                atr_14=cur_atr,
                supertrend_line=trail_lvl,
                ltf_bos_aligned=False,
            )
            # PRD v7 Section 3.2: Risk-Free Trend Pyramiding (+0.5x add-on once core is BEP_ARMED & trend continues)
            if (
                not closed
                and active_pos.bep_triggered
                and active_pos.remaining_units > 0.0
                and "PYRAMID_ADDED" not in active_pos.events
                and active_pos.max_favorable_r >= 1.8
            ):
                aligned_pyr = (
                    (active_pos.side == "LONG" and features.composite_scores[i] >= entry_threshold and features.htf_bias[i] >= 0.25)
                    or (active_pos.side == "SHORT" and features.composite_scores[i] <= -entry_threshold and features.htf_bias[i] <= -0.25)
                )
                if aligned_pyr:
                    add_u = active_pos.initial_units * 0.50
                    tot_u = active_pos.remaining_units + add_u
                    active_pos.entry_price = round((active_pos.entry_price * active_pos.remaining_units + bar.close * add_u) / tot_u, 2)
                    active_pos.remaining_units = tot_u
                    active_pos.realized_fees_usd += bar.close * add_u * active_pos.fee_rate_per_side
                    active_pos.events.append("PYRAMID_ADDED")
            if closed:
                net_pnl_usd = (
                    active_pos.realized_gross_usd
                    - active_pos.realized_fees_usd
                    - active_pos.funding_fees_usd
                )
                sizer.record_trade_closed(net_pnl_usd, bar.timestamp_utc)
                rec = pos_mgr.to_trade_record(
                    active_pos,
                    exit_time=bar.timestamp_utc,
                    equity_after_usd=sizer.current_equity_usd,
                    usd_idr_rate=sizer.config.usd_idr_rate,
                )
                trades.append(rec)
                active_pos = None
                cooldown_bars = 4

        # 2. Evaluate new entry only if flat, cooldown elapsed, and bar is closed
        if active_pos is None:
            if cooldown_bars > 0:
                cooldown_bars -= 1
            elif i + 1 < end_idx:
                # Tahap 1: Skip XAU rollover hour (21:00 UTC)
                if asset == AssetSymbol.XAUUSD and bar.timestamp_utc.hour == 21:
                    pass
                else:
                    score = float(features.composite_scores[i])
                    htf = float(features.htf_bias[i])
                    regime = features.regimes[i]

                    # Tahap 2 & 3: HTF Directional Bias + KER Chop Filter (BTC) + Secular Bull Guard (XAU)
                    if asset == AssetSymbol.BTCUSDT and (features.adx_14[i] < 20.0 or features.ker_20[i] < 0.22):
                        continue
                    req_thresh = entry_threshold + (0.14 if regime == MarketRegime.RANGING else 0.0)
                    side: str | None = None
                    regime_risk_mult = 1.0
                    if score >= req_thresh and htf >= 0.25 and features.st_dir[i] >= 0:
                        side = "LONG"
                        if asset == AssetSymbol.XAUUSD and features.secular_bull_1d[i] > 0.5:
                            regime_risk_mult = 1.15
                    elif score <= -req_thresh and htf <= -0.25 and features.st_dir[i] <= 0:
                        # PRD v7 BUG-03 Fix: Secular Bull Counter-Trend SHORT Guard on XAU/USD
                        if asset == AssetSymbol.XAUUSD and features.secular_bull_1d[i] > 0.5 and features.macro_pit[i] > -0.25:
                            side = None
                        else:
                            side = "SHORT"
                    elif (
                        regime == MarketRegime.TRENDING
                        and abs(score) >= req_thresh + 0.16
                        and abs(htf) < 0.25
                    ):
                        cand_s = "LONG" if score > 0 else "SHORT"
                        if not (asset == AssetSymbol.XAUUSD and cand_s == "SHORT" and features.secular_bull_1d[i] > 0.5):
                            side = cand_s
                            regime_risk_mult = 0.50

                    if side is not None:
                        sl_mult = base_sl_mult * (1.30 if regime == MarketRegime.HIGH_VOL else 1.0)
                        if regime == MarketRegime.HIGH_VOL:
                            regime_risk_mult = min(regime_risk_mult, 0.70)

                        # Entry executes at next bar open (strictly non-repainting)
                        next_bar = features.bars[i + 1]
                        entry_px = next_bar.open
                        sl_px = (
                            entry_px - sl_mult * cur_atr
                            if side == "LONG"
                            else entry_px + sl_mult * cur_atr
                        )
                        sizing = sizer.size_position(
                            asset=asset,
                            entry_price=entry_px,
                            stop_loss=sl_px,
                            timestamp_utc=next_bar.timestamp_utc,
                            regime_risk_multiplier=regime_risk_mult,
                        )
                        if sizing.allowed and sizing.units > 0.0:
                            sizer.record_trade_opened(next_bar.timestamp_utc)
                            active_pos = pos_mgr.open_position(
                                trade_id=next_trade_id,
                                asset=asset,
                                side=side,  # type: ignore[arg-type]
                                regime=regime,
                                entry_time=next_bar.timestamp_utc,
                                entry_price=entry_px,
                                stop_loss=sl_px,
                                atr_14=cur_atr,
                                units=sizing.units,
                            )
                            next_trade_id += 1

        # Record equity curve point (sampled at daily close or every 4th bar to keep payload compact)
        if i == start_idx or i == end_idx - 1 or (i % 6 == 0):
            equity_curve.append(
                EquityPoint(
                    timestamp_utc=bar.timestamp_utc,
                    equity_usd=round(sizer.current_equity_usd, 2),
                    equity_idr=round(sizer.current_equity_idr, 0),
                    drawdown_pct=round(sizer.current_drawdown_pct, 2),
                    close_price=bar.close,
                )
            )

    # Close any remaining open position at end of slice
    if active_pos is not None and end_idx > start_idx:
        last_bar = features.bars[end_idx - 1]
        pos_mgr.force_close(active_pos, last_bar)
        net_pnl_usd = (
            active_pos.realized_gross_usd
            - active_pos.realized_fees_usd
            - active_pos.funding_fees_usd
        )
        sizer.record_trade_closed(net_pnl_usd, last_bar.timestamp_utc)
        trades.append(
            pos_mgr.to_trade_record(
                active_pos,
                exit_time=last_bar.timestamp_utc,
                equity_after_usd=sizer.current_equity_usd,
                usd_idr_rate=sizer.config.usd_idr_rate,
            )
        )
        equity_curve.append(
            EquityPoint(
                timestamp_utc=last_bar.timestamp_utc,
                equity_usd=round(sizer.current_equity_usd, 2),
                equity_idr=round(sizer.current_equity_idr, 0),
                drawdown_pct=round(sizer.current_drawdown_pct, 2),
                close_price=last_bar.close,
            )
        )

    return trades, equity_curve, next_trade_id


def compute_rank_ic(scores: np.ndarray, closes: np.ndarray, horizon: int = 12) -> float:
    if len(scores) <= horizon + 5:
        return 0.0
    s = scores[:-horizon]
    fwd = (closes[horizon:] - closes[:-horizon]) / np.maximum(closes[:-horizon], 1e-6)
    if np.std(s) < 1e-9 or np.std(fwd) < 1e-9:
        return 0.0
    corr, _ = spearmanr(s, fwd)
    return 0.0 if np.isnan(corr) else float(corr)


def _build_loss_autopsy_summary(
    asset: AssetSymbol,
    trades: list[TradeRecord],
    features: PrecomputedFeatures,
) -> dict[str, Any]:
    if not trades:
        return summarize_loss_autopsy([])
    ts_epochs = np.array([b.timestamp_utc.timestamp() for b in features.bars], dtype=np.float64)
    records = []
    n = len(features.bars)
    for t in trades:
        i_in = int(np.searchsorted(ts_epochs, t.entry_time.timestamp()))
        i_out = int(np.searchsorted(ts_epochs, t.exit_time.timestamp()))
        i_in = min(max(0, i_in), n - 1)
        i_out = min(max(i_in, i_out), n - 1)
        records.append(
            analyze_trade_excursion(
                trade_id=t.trade_id,
                asset=asset.value,  # type: ignore[arg-type]
                setup_name=t.regime,
                side=t.side,
                exit_reason=t.exit_reason,
                entry_price=t.entry_price,
                sl_price=t.sl_price,
                realized_r=t.r_multiple,
                highs_during=features.highs[i_in : i_out + 1],
                lows_during=features.lows[i_in : i_out + 1],
                highs_post_12=features.highs[i_out + 1 : min(n, i_out + 13)],
                lows_post_12=features.lows[i_out + 1 : min(n, i_out + 13)],
                spread_multiple=3.0 if (asset == AssetSymbol.XAUUSD and t.exit_time.hour == 21) else 1.0,
            )
        )
    summary = summarize_loss_autopsy(records)
    summary["scatter_points"] = [
        {
            "trade_id": r.trade_id,
            "mae_r": r.mae_r,
            "mfe_r": r.mfe_r,
            "realized_r": r.realized_r,
            "bucket": r.failure_bucket,
        }
        for r in records[-150:]
    ]
    return summary


def _downsample_chart_bars(bars: list[OHLCVBar], max_points: int = 240) -> list[dict[str, Any]]:
    if not bars:
        return []
    step = max(1, len(bars) // max_points)
    out: list[dict[str, Any]] = []
    for i in range(0, len(bars), step):
        chunk = bars[i : i + step]
        out.append(
            {
                "timestamp_utc": chunk[-1].timestamp_utc.isoformat(),
                "open": chunk[0].open,
                "high": max(b.high for b in chunk),
                "low": min(b.low for b in chunk),
                "close": chunk[-1].close,
                "volume": round(sum(b.volume for b in chunk), 2),
            }
        )
    return out


class MultiYearBacktestEngine:
    """High-speed multi-year backtester (2020-2026) with IDR/USD compounding & WFA."""

    def __init__(self, data_lake: HistoricalDataLake | None = None) -> None:
        self.data_lake = data_lake or get_data_lake()

    def run(self, request: MultiYearBacktestRequest) -> MultiYearBacktestResponse:
        asset = AssetSymbol(request.asset)
        df, source_tag = self.data_lake.load_dataframe(
            asset=asset,
            timeframe=request.timeframe,
            start_date=request.start_date,
            end_date=request.end_date,
        )
        features = precompute_features(df, asset, request.timeframe)
        n = len(features.bars)
        warmup = min(60, max(10, n // 10))

        if request.walk_forward and n >= 450:
            from src.backtest.walk_forward import run_walk_forward_backtest

            return run_walk_forward_backtest(
                features=features,
                request=request,
                source_tag=source_tag,
                warmup=warmup,
            )

        sizer = CapitalSizer(request.capital)
        pos_mgr = PositionManager(request.bep_rules)
        trades, equity_curve, _ = simulate_slice(
            features=features,
            asset=asset,
            start_idx=warmup,
            end_idx=n,
            sizer=sizer,
            pos_mgr=pos_mgr,
            entry_threshold=0.36,
        )

        oos_ic = compute_rank_ic(features.composite_scores[warmup:], features.closes[warmup:], horizon=12)
        ablation: list[FactorDiagnosticItem] = run_factor_ablation_diagnostics(
            {k: v[warmup:].tolist() for k, v in features.factor_scores.items()},
            features.closes[warmup:].tolist(),
        )

        period = f"{request.start_date} -> {request.end_date}"
        summary = compute_backtest_summary(
            asset=asset.value,
            timeframe=request.timeframe,
            period=period,
            data_source=source_tag,
            bars_evaluated=n,
            initial_balance_usd=sizer.initial_equity_usd,
            currency=request.capital.currency,
            usd_idr_rate=request.capital.usd_idr_rate,
            trades=trades,
            equity_curve=equity_curve,
            oos_rank_ic=oos_ic,
            blocked_by_capital_guard=sizer.blocked_by_capital_guard,
            factor_ablation=ablation,
        )
        return MultiYearBacktestResponse(
            summary=summary,
            equity_curve=equity_curve,
            trades=trades,
            chart_bars=_downsample_chart_bars(features.bars[warmup:]),
            loss_autopsy_summary=_build_loss_autopsy_summary(asset, trades, features),
        )
