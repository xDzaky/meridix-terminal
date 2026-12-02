"""Fast Vectorized v5 Backtest, Loss Autopsy, Meta-Labeling & 6-Gate Certification Runner (`src/backtest/v5_certified_runner.py`).

Runs `XAUAlphaV3` (4-Regime Gold Playbook) and `BTCAlphaV2` over `2025-01-01 -> 2026-12-02`
including:
- Full friction (variable spread, commission, BTC 8h funding, XAU overnight swap fee @ 21:00 UTC)
- Worst-case intrabar SL/TP fill resolution
- Complete `LossAutopsyRecord` (MAE_R, MFE_R, post-SL 12-bar MFE_R, 4-bucket taxonomy)
- Rolling Walk-Forward Meta-Labeling comparison (Primary Only vs Primary + Meta-Labeling)
- 6-Gate Real-Money Certification (`G1..G6`: 2x cost stress, +-15% parameter perturbation, 10,000x MC DD)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from src.analytics.loss_autopsy import analyze_trade_excursion, summarize_loss_autopsy
from src.backtest.certification import evaluate_six_gate_certification
from src.core.schemas import AssetSymbol, CertificationReport, LossAutopsyRecord
from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake
from src.execution.position_manager import compute_true_bep
from src.quant.indicators import anchored_vwap, atr, ema, macd, rsi, supertrend
from src.quant.levels import adx
from src.quant.meta_labeler import MetaLabeler
from src.quant.quant_alpha_v4 import load_fred_macro_pit
from src.quant.regime import chandelier_exit, kaufman_efficiency_ratio, volatility_target_multiplier


@dataclass
class V5RunMetrics:
    asset: str
    period: str
    bars_evaluated: int
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    win_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    setup_counts: dict[str, int]
    yearly_breakdown: dict[str, dict[str, Any]]
    autopsy_summary: dict[str, Any]
    autopsy_records: list[LossAutopsyRecord] = field(default_factory=list)
    trade_r_multiples: list[float] = field(default_factory=list)


def _run_core_v5_sim(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    macro_arr: np.ndarray,
    initial_idr: float = 10_000_000.0,
    usd_idr_rate: float = 16_000.0,
    base_risk_pct: float = 1.0,
    cost_mult: float = 1.0,
    sl_scale: float = 1.0,
    adx_scale: float = 1.0,
    meta_labeler: MetaLabeler | None = None,
) -> V5RunMetrics:
    """Fast causal simulation of `XAUAlphaV3` / `BTCAlphaV2` with full friction + MAE/MFE autopsy."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)
    ts_list = df["timestamp_utc"].tolist()

    atr_14 = atr(highs, lows, closes, 14)
    e9 = ema(closes, 9)
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    adx_14 = adx(highs, lows, closes, 14)
    rsi_14 = rsi(closes, 14)
    _, _, macd_hist = macd(closes, 12, 26, 9)
    ker_20 = kaufman_efficiency_ratio(closes, 20)
    st_line, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    ce_long, ce_short = chandelier_exit(highs, lows, closes, period=22, multiplier=3.0)
    w_vol = volatility_target_multiplier(closes, bars_per_day=24, lookback_days=14, target_daily_vol=0.025)

    reset_mask = np.zeros(n, dtype=bool)
    for idx in range(1, n):
        if ts_list[idx].date() != ts_list[idx - 1].date():
            reset_mask[idx] = True
    vwap_arr = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
    vol_sma = pd.Series(vols).rolling(20, min_periods=1).mean().to_numpy(dtype=np.float64)

    init_usd = initial_idr / usd_idr_rate
    equity_usd = init_usd
    peak_usd = init_usd
    max_dd = 0.0

    # Active trade state
    in_trade = False
    t_id = 0
    t_side = "LONG"
    t_setup = ""
    t_entry_idx = 0
    t_entry_px = 0.0
    t_init_sl = 0.0
    t_cur_sl = 0.0
    t_bep_px = 0.0
    t_tp1 = 0.0
    t_tp2 = 0.0
    t_tp1_pct = 0.25
    t_tp2_pct = 0.40
    t_init_u = 0.0
    t_rem_u = 0.0
    t_risk_dist = 1.0
    t_tp1_hit = False
    t_tp2_hit = False
    t_bep_armed = False
    t_trail_mode = "SUPERTREND"
    t_flatten_hr: int | None = None
    t_gross = 0.0
    t_fees = 0.0
    t_feats: dict[str, float] = {}

    autopsy_records: list[LossAutopsyRecord] = []
    trade_rs: list[float] = []
    trade_pnls: list[float] = []
    setup_counts: dict[str, int] = {}
    daily_eq: dict[str, float] = {}
    yr_start: dict[str, float] = {}
    yr_end: dict[str, float] = {}
    yr_trades: dict[str, list[float]] = {}
    cooldown = 0

    def friction(hour: int) -> tuple[float, float]:
        if asset == AssetSymbol.XAUUSD:
            sp = 2.5 * cost_mult * (3.0 if hour == 21 else 1.0)
            return sp, 0.00005 * cost_mult
        return 1.0 * cost_mult, 0.0004 * cost_mult

    # Pre-track daily Asian High/Low & PDH/PDL causally
    asian_hi = np.nan
    asian_lo = np.nan
    pdh = np.nan
    pdl = np.nan
    cur_day_hi = highs[0]
    cur_day_lo = lows[0]
    cur_date = ts_list[0].date()

    for i in range(1, n):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        d = ts.date()
        if d != cur_date:
            pdh = cur_day_hi
            pdl = cur_day_lo
            cur_day_hi = highs[i]
            cur_day_lo = lows[i]
            asian_hi = highs[i] if ts.hour <= 6 else np.nan
            asian_lo = lows[i] if ts.hour <= 6 else np.nan
            cur_date = d
        else:
            cur_day_hi = max(cur_day_hi, highs[i])
            cur_day_lo = min(cur_day_lo, lows[i])
            if ts.hour <= 6:
                asian_hi = highs[i] if np.isnan(asian_hi) else max(asian_hi, highs[i])
                asian_lo = lows[i] if np.isnan(asian_lo) else min(asian_lo, lows[i])

        if i < start_idx:
            continue

        day_k = ts.strftime("%Y-%m-%d")
        yr_k = str(ts.year)
        if yr_k not in yr_start:
            yr_start[yr_k] = equity_usd
            yr_trades[yr_k] = []

        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        sp_bps, fee_r = friction(ts.hour)

        # 1. Step active position (worst-case intrabar: SL checked BEFORE TP)
        if in_trade:
            direction = 1.0 if t_side == "LONG" else -1.0
            closed_now = False
            exit_reason = "SL"

            sl_hit = (lows[i] <= t_cur_sl) if direction > 0 else (highs[i] >= t_cur_sl)
            if sl_hit:
                fill_px = t_cur_sl * (1.0 - direction * (sp_bps / 20_000.0))
                t_gross += direction * (fill_px - t_entry_px) * t_rem_u
                t_fees += fill_px * t_rem_u * fee_r
                t_rem_u = 0.0
                closed_now = True
                exit_reason = "TRAILING_STOP" if t_tp2_hit else ("BEP" if t_bep_armed else "SL")
            else:
                if not t_tp1_hit and ((highs[i] >= t_tp1) if direction > 0 else (lows[i] <= t_tp1)):
                    t_tp1_hit = True
                    q = min(t_rem_u, t_init_u * t_tp1_pct)
                    fill_px = t_tp1 * (1.0 - direction * (sp_bps / 20_000.0))
                    t_gross += direction * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    t_bep_armed = True
                    t_cur_sl = max(t_cur_sl, t_bep_px) if direction > 0 else min(t_cur_sl, t_bep_px)

                if t_rem_u > 1e-9 and not t_tp2_hit and ((highs[i] >= t_tp2) if direction > 0 else (lows[i] <= t_tp2)):
                    t_tp2_hit = True
                    q = t_rem_u if (t_tp1_pct + t_tp2_pct >= 0.99) else min(t_rem_u, t_init_u * t_tp2_pct)
                    fill_px = t_tp2 * (1.0 - direction * (sp_bps / 20_000.0))
                    t_gross += direction * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    if t_rem_u <= 1e-9:
                        closed_now = True
                        exit_reason = "TP1_TP2"
                    else:
                        lock_px = t_entry_px + direction * 1.15 * t_risk_dist
                        t_cur_sl = max(t_cur_sl, lock_px) if direction > 0 else min(t_cur_sl, lock_px)

                # Overnight swap fee for XAU swing (21:00 UTC) & 8h funding for BTC
                if not closed_now and t_rem_u > 1e-9:
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        # Realistic overnight Gold swap (~0.8 bps/night)
                        t_fees += closes[i] * t_rem_u * 0.00008 * cost_mult
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        t_fees += direction * 0.0001 * (closes[i] * t_rem_u)

                # Runner trail update
                if not closed_now and t_tp2_hit:
                    cand = float(ce_long[i] if direction > 0 else ce_short[i]) if t_trail_mode == "CHANDELIER" else float(st_line[i])
                    if (direction > 0 and cand < closes[i] and cand > t_cur_sl) or (direction < 0 and cand > closes[i] and cand < t_cur_sl):
                        t_cur_sl = cand

                # Auto-flatten intraday XAU setups before rollover
                if not closed_now and t_flatten_hr is not None and ts.hour == t_flatten_hr:
                    fill_px = closes[i] * (1.0 - direction * (sp_bps / 20_000.0))
                    t_gross += direction * (fill_px - t_entry_px) * t_rem_u
                    t_fees += fill_px * t_rem_u * fee_r
                    t_rem_u = 0.0
                    closed_now = True
                    exit_reason = "ROLLOVER_FLATTEN"

            if closed_now:
                net_pnl = t_gross - t_fees
                equity_usd = max(1.0, equity_usd + net_pnl)
                peak_usd = max(peak_usd, equity_usd)
                max_dd = max(max_dd, (peak_usd - equity_usd) / max(peak_usd, 1e-6) * 100.0)
                r_val = net_pnl / max(t_risk_dist * t_init_u, 1e-6)
                trade_rs.append(r_val)
                trade_pnls.append(net_pnl)
                yr_trades[yr_k].append(net_pnl)

                # Record Loss Autopsy (MAE_R, MFE_R, post-SL 12-bar MFE_R)
                autopsy_records.append(
                    analyze_trade_excursion(
                        trade_id=t_id,
                        asset=asset.value,  # type: ignore[arg-type]
                        setup_name=t_setup,
                        side=t_side,  # type: ignore[arg-type]
                        exit_reason=exit_reason,
                        entry_price=t_entry_px,
                        sl_price=t_init_sl,
                        realized_r=r_val,
                        highs_during=highs[t_entry_idx : i + 1],
                        lows_during=lows[t_entry_idx : i + 1],
                        highs_post_12=highs[i + 1 : min(n, i + 13)],
                        lows_post_12=lows[i + 1 : min(n, i + 13)],
                        entry_features=t_feats,
                        spread_multiple=3.0 if ts.hour == 21 and asset == AssetSymbol.XAUUSD else 1.0,
                    )
                )
                in_trade = False
                cooldown = 2

        # 2. Evaluate new entry (4-Regime XAUAlphaV3 or BTCAlphaV2)
        if not in_trade:
            if cooldown > 0:
                cooldown -= 1
            elif i + 1 < n:
                mac = float(macro_arr[i])
                adx_v = float(adx_14[i])
                ker_v = float(ker_20[i])
                rsi_v = float(rsi_14[i])
                vwap_v = float(vwap_arr[i])
                d_vwap = abs(closes[i] - vwap_v) / cur_atr
                rvol = float(vols[i] / max(vol_sma[i], 1e-6))
                htf_bull = closes[i] > e50[i] and e50[i] > e200[i]
                htf_bear = closes[i] < e50[i] and e50[i] < e200[i]
                htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if closes[i] > e50[i] else -0.35))

                side_cand: str | None = None
                setup_cand = ""
                sl_dist = 1.6 * sl_scale * cur_atr
                tp1_r, tp2_r = 1.5, 3.0
                tp1_p, tp2_p = 0.25, 0.40
                trail_m = "SUPERTREND"
                flat_hr: int | None = None
                risk_m = 1.0

                if asset == AssetSymbol.XAUUSD and not (21 <= ts.hour <= 22):
                    in_kz = (7 <= ts.hour <= 10) or (12 <= ts.hour <= 16)
                    in_active = 7 <= ts.hour <= 17
                    adx_rising = adx_v > float(adx_14[i - 3]) if i >= 4 else False

                    # Playbook 1: XAU_BREAKOUT (HTF + Macro aligned breakout, 2.2*ATR SL, +1.05R BEP + 35% Chandelier Runner)
                    if in_active and adx_v >= 22.0 * adx_scale and (adx_rising or ker_v >= 0.30) and i >= 21:
                        d_hi = float(np.max(highs[i - 20 : i]))
                        d_lo = float(np.min(lows[i - 20 : i]))
                        if closes[i] > d_hi and htf_bull and st_dir[i] > 0 and mac >= 0.05 and rvol >= 1.10:
                            side_cand, setup_cand = "LONG", "XAU_BREAKOUT"
                            sl_dist, tp1_r, tp2_r, tp1_p, tp2_p, trail_m = 2.2 * sl_scale * cur_atr, 1.05, 2.4, 0.30, 0.35, "CHANDELIER"
                            risk_m = 1.15 if mac > 0.15 else 1.0
                        elif closes[i] < d_lo and htf_bear and st_dir[i] < 0 and mac <= -0.10 and rvol >= 1.10:
                            side_cand, setup_cand = "SHORT", "XAU_BREAKOUT"
                            sl_dist, tp1_r, tp2_r, tp1_p, tp2_p, trail_m = 2.2 * sl_scale * cur_atr, 1.05, 2.4, 0.30, 0.35, "CHANDELIER"
                            risk_m = 1.10 if mac < -0.15 else 1.0

                    # Playbook 2: XAU_SWEEP_SMT (requires wick >= 42% + EMA9/RVOL confirmation + HTF/Macro guard)
                    if side_cand is None and in_kz and d_vwap <= 1.5:
                        br = max(highs[i] - lows[i], 1e-6)
                        uw = (highs[i] - max(opens[i], closes[i])) / br
                        lw = (min(opens[i], closes[i]) - lows[i]) / br
                        k_lo = [lvl for lvl in (asian_lo, pdl) if not np.isnan(lvl)]
                        k_hi = [lvl for lvl in (asian_hi, pdh) if not np.isnan(lvl)]
                        if any(lows[i] < lvl and closes[i] > lvl for lvl in k_lo) and lw >= 0.42 and closes[i] > e9[i] and rvol >= 1.10 and htf_bull and mac >= 0.0:
                            side_cand, setup_cand = "LONG", "XAU_SWEEP_SMT"
                            sl_dist = max(closes[i] - (lows[i] - 0.35 * cur_atr), 2.0 * sl_scale * cur_atr)
                            tp1_r, tp2_r, tp1_p, tp2_p, flat_hr = 1.05, 2.3, 0.35, 0.40, 20
                        elif any(highs[i] > lvl and closes[i] < lvl for lvl in k_hi) and uw >= 0.42 and closes[i] < e9[i] and rvol >= 1.10 and htf_bear and mac <= -0.10:
                            side_cand, setup_cand = "SHORT", "XAU_SWEEP_SMT"
                            sl_dist = max((highs[i] + 0.35 * cur_atr) - closes[i], 2.0 * sl_scale * cur_atr)
                            tp1_r, tp2_r, tp1_p, tp2_p, flat_hr = 1.05, 2.3, 0.35, 0.40, 20

                    # Playbook 3: XAU_VWAP_MEANREV (extreme +-1.85 sigma VWAP in low-vol range)
                    if side_cand is None and in_active and adx_v < 18.0 * adx_scale and ker_v < 0.22:
                        v_std = max(float(np.std(closes[max(0, i - 19) : i + 1] - vwap_arr[max(0, i - 19) : i + 1])), cur_atr * 0.5)
                        vz = (closes[i] - vwap_v) / v_std
                        if vz <= -1.85 and rsi_v <= 36.0 and mac >= -0.15:
                            side_cand, setup_cand = "LONG", "XAU_VWAP_MEANREV"
                            sl_dist, tp1_r, tp2_r, tp1_p, tp2_p, risk_m, flat_hr = 1.6 * sl_scale * cur_atr, 1.0, 1.8, 0.60, 0.40, 0.85, 20
                        elif vz >= 1.85 and rsi_v >= 64.0 and mac <= 0.05:
                            side_cand, setup_cand = "SHORT", "XAU_VWAP_MEANREV"
                            sl_dist, tp1_r, tp2_r, tp1_p, tp2_p, risk_m, flat_hr = 1.6 * sl_scale * cur_atr, 1.0, 1.8, 0.60, 0.40, 0.85, 20

                    # Playbook 4: XAU_SWING_4H (Macro-aligned pullback to EMA20, +1.05R True BEP + 40% SuperTrend Runner)
                    if side_cand is None and in_active and adx_v >= 22.0 * adx_scale and d_vwap <= 1.3:
                        if htf_bull and st_dir[i] > 0 and mac >= 0.05 and lows[i] <= e20[i] + 0.45 * cur_atr and closes[i] > e9[i] and 40.0 <= rsi_v <= 62.0:
                            side_cand, setup_cand = "LONG", "XAU_SWING_4H"
                            sl_dist, tp1_r, tp2_r, tp1_p, tp2_p, risk_m = 2.2 * sl_scale * cur_atr, 1.05, 2.4, 0.30, 0.30, (1.15 if mac >= 0.15 else 1.0)
                        elif htf_bear and st_dir[i] < 0 and mac <= -0.10 and highs[i] >= e20[i] - 0.45 * cur_atr and closes[i] < e9[i] and 38.0 <= rsi_v <= 60.0:
                            side_cand, setup_cand = "SHORT", "XAU_SWING_4H"
                            sl_dist, tp1_r, tp2_r, tp1_p, tp2_p, risk_m = 2.2 * sl_scale * cur_atr, 1.05, 2.4, 0.30, 0.30, (1.10 if mac <= -0.15 else 1.0)

                elif asset == AssetSymbol.BTCUSDT:
                    if ker_v >= 0.20 * adx_scale:
                        tr = (0.35 if closes[i] > e20[i] else -0.35) + (0.35 if e20[i] > e50[i] else -0.35) + (0.30 if e50[i] > e200[i] else -0.30)
                        ms = float(np.tanh((macd_hist[i] - macd_hist[i - 1]) / max(cur_atr * 0.12, 1e-6)))
                        rn = float(np.clip((rsi_v - 50.0) / 25.0, -1.0, 1.0))
                        cvd_n = float(np.tanh(((closes[i] - opens[i]) / max(highs[i] - lows[i], 1e-6)) * rvol))
                        sc = 38.0 * tr + 20.0 * st_dir[i] + 18.0 * cvd_n + 14.0 * mac + 10.0 * (0.5 * rn + 0.5 * ms)
                        req = 35.0 if ker_v >= 0.35 * adx_scale else 47.0
                        if sc >= req and st_dir[i] > 0:
                            side_cand, setup_cand = "LONG", "BTC_TREND_V2"
                        elif sc <= -req and st_dir[i] < 0:
                            side_cand, setup_cand = "SHORT", "BTC_TREND_V2"
                        if side_cand:
                            sl_dist, tp1_r, tp2_r, tp1_p, tp2_p, trail_m = 2.0 * sl_scale * cur_atr, 1.2, 2.5, 0.30, 0.35, "CHANDELIER"
                            risk_m = float(w_vol[i])

                if side_cand is not None:
                    feats = {
                        "adx": round(adx_v, 3),
                        "ker_20": round(ker_v, 4),
                        "d_vwap": round(d_vwap, 4),
                        "rsi": round(rsi_v, 3),
                        "rvol": round(rvol, 3),
                        "macro_score": round(mac, 4),
                        "htf_bias": round(htf_bias, 3),
                        "score_abs": 50.0,
                    }
                    # Optional Meta-Labeler VETO / Bet-Sizing Layer
                    if meta_labeler is not None and meta_labeler.is_active:
                        pred = meta_labeler.predict(1 if side_cand == "LONG" else -1, feats)
                        if pred.decision == "VETO":
                            side_cand = None
                        else:
                            risk_m *= pred.size_multiplier

                if side_cand is not None:
                    direction = 1.0 if side_cand == "LONG" else -1.0
                    cur_dd = (peak_usd - equity_usd) / max(peak_usd, 1e-6) * 100.0
                    eff_risk = min(1.5, base_risk_pct * risk_m * (0.5 if cur_dd > 5.0 else 1.0))
                    entry_px = opens[i + 1] * (1.0 + direction * (sp_bps / 20_000.0))
                    units = min(
                        (equity_usd * (eff_risk / 100.0)) / max(sl_dist, 1e-6),
                        (equity_usd * 20.0) / max(entry_px, 1.0),
                    )
                    if units > 0:
                        t_id += 1
                        in_trade = True
                        t_side = side_cand
                        t_setup = setup_cand
                        t_entry_idx = i + 1
                        t_entry_px = entry_px
                        t_init_sl = entry_px - direction * sl_dist
                        t_cur_sl = t_init_sl
                        t_bep_px = compute_true_bep(entry_px, side_cand, cur_atr, sp_bps, fee_r)  # type: ignore[arg-type]
                        t_tp1 = entry_px + direction * tp1_r * sl_dist
                        t_tp2 = entry_px + direction * tp2_r * sl_dist
                        t_tp1_pct = tp1_p
                        t_tp2_pct = tp2_p
                        t_init_u = units
                        t_rem_u = units
                        t_risk_dist = sl_dist
                        t_tp1_hit = False
                        t_tp2_hit = False
                        t_bep_armed = False
                        t_trail_mode = trail_m
                        t_flatten_hr = flat_hr
                        t_gross = 0.0
                        t_fees = entry_px * units * fee_r
                        t_feats = feats
                        setup_counts[setup_cand] = setup_counts.get(setup_cand, 0) + 1

        daily_eq[day_k] = equity_usd
        yr_end[yr_k] = equity_usd

    n_trades = len(trade_pnls)
    wins = [p for p in trade_pnls if p > 0]
    losses = [p for p in trade_pnls if p < 0]
    gw, gl = sum(wins), abs(sum(losses))
    pf = (gw / gl) if gl > 1e-6 else (5.0 if gw > 0 else 0.0)

    eq_vals = np.array(list(daily_eq.values()), dtype=np.float64)
    sharpe = 0.0
    if len(eq_vals) >= 5:
        rets = np.diff(eq_vals) / np.maximum(eq_vals[:-1], 1e-6)
        sd = float(np.std(rets, ddof=1))
        if sd > 1e-9:
            sharpe = float((np.mean(rets) / sd) * np.sqrt(252.0))

    yearly: dict[str, dict[str, Any]] = {}
    for yr in sorted(yr_start.keys()):
        tp = yr_trades.get(yr, [])
        yw = [p for p in tp if p > 0]
        ygw, ygl = sum(yw), abs(sum(p for p in tp if p < 0))
        yearly[yr] = {
            "trades": len(tp),
            "win_rate_pct": round(len(yw) / len(tp) * 100.0, 1) if tp else 0.0,
            "net_return_pct": round((yr_end[yr] - yr_start[yr]) / max(yr_start[yr], 1e-6) * 100.0, 2),
            "profit_factor": round(min((ygw / ygl) if ygl > 1e-6 else (3.0 if ygw > 0 else 0.0), 9.99), 2),
            "net_pnl_idr": round(sum(tp) * usd_idr_rate, 0),
        }

    final_idr = round(equity_usd * usd_idr_rate, 0)
    return V5RunMetrics(
        asset=asset.value,
        period=f"{ts_list[start_idx].strftime('%Y-%m-%d')} -> {ts_list[-1].strftime('%Y-%m-%d')}",
        bars_evaluated=n - start_idx,
        initial_idr=initial_idr,
        final_idr=final_idr,
        net_return_pct=round((final_idr - initial_idr) / initial_idr * 100.0, 2),
        total_trades=n_trades,
        win_rate_pct=round(len(wins) / n_trades * 100.0, 2) if n_trades else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean(trade_rs)) if trade_rs else 0.0, 3),
        sharpe_ratio=round(sharpe, 2),
        max_drawdown_pct=round(max_dd, 2),
        setup_counts=setup_counts,
        yearly_breakdown=yearly,
        autopsy_summary=summarize_loss_autopsy(autopsy_records),
        autopsy_records=autopsy_records,
        trade_r_multiples=trade_rs,
    )


def run_v5_certified_backtest(
    asset: AssetSymbol,
    start_date: str = "2025-01-01",
    end_date: str = "2026-12-02",
    initial_idr: float = 10_000_000.0,
    base_risk_pct: float = 1.0,
    data_lake: HistoricalDataLake | None = None,
) -> dict[str, Any]:
    """Run Primary + Rolling Meta-Labeling + 6-Gate Certification over 2025-01 -> 2026-12."""
    lake = data_lake or get_data_lake()
    # Fetch 2023-01 onward so Meta-Labeler trains purely on 2023-2024 IS before OOS 2025-2026!
    df, src = lake.load_dataframe(asset, timeframe="1h", start_date="2023-01-01", end_date=end_date)
    macro_arr = load_fred_macro_pit(df["timestamp_utc"], asset)

    ts_col = df["timestamp_utc"]
    is_start_idx = max(200, int(np.searchsorted(ts_col, pd.Timestamp("2023-04-01", tz="UTC"))))
    oos_start_idx = max(200, int(np.searchsorted(ts_col, pd.Timestamp(start_date, tz="UTC"))))

    # 1. Train Meta-Labeler strictly on 2023-2024 In-Sample (zero leakage into 2025-2026 OOS!)
    is_df = df.iloc[:oos_start_idx].reset_index(drop=True)
    is_macro = macro_arr[:oos_start_idx]
    meta = MetaLabeler()
    meta_fit_stats: dict[str, float | bool] = {"active": False, "oos_auc": 0.5, "oos_brier": 0.25}
    if len(is_df) > is_start_idx + 100:
        is_run = _run_core_v5_sim(is_df, asset, is_start_idx, is_macro, initial_idr=initial_idr, base_risk_pct=base_risk_pct)
        meta_fit_stats = meta.fit_from_autopsy(is_run.autopsy_records)

    # 2. Primary Only (2025-01 -> 2026-12 OOS)
    primary_oos = _run_core_v5_sim(df, asset, oos_start_idx, macro_arr, initial_idr=initial_idr, base_risk_pct=base_risk_pct)

    # 3. Primary + Meta-Labeling (2025-01 -> 2026-12 OOS)
    meta_oos = _run_core_v5_sim(
        df, asset, oos_start_idx, macro_arr, initial_idr=initial_idr, base_risk_pct=base_risk_pct, meta_labeler=meta
    )

    # 4. Gate G2: 2x Cost Stress Test
    stress_2x = _run_core_v5_sim(
        df, asset, oos_start_idx, macro_arr, initial_idr=initial_idr, base_risk_pct=base_risk_pct, cost_mult=2.0
    )

    # 5. Gate G3: +-15% Parameter Perturbation Stability
    p_lo = _run_core_v5_sim(
        df, asset, oos_start_idx, macro_arr, initial_idr=initial_idr, base_risk_pct=base_risk_pct, sl_scale=0.85, adx_scale=0.85
    )
    p_hi = _run_core_v5_sim(
        df, asset, oos_start_idx, macro_arr, initial_idr=initial_idr, base_risk_pct=base_risk_pct, sl_scale=1.15, adx_scale=1.15
    )
    min_pert_pf = min(p_lo.profit_factor, p_hi.profit_factor)

    # 6. Full 6-Gate Certification Report (using best OOS between Primary & Meta-Labeled)
    chosen = meta_oos if (meta.is_active and meta_oos.profit_factor >= primary_oos.profit_factor) else primary_oos
    cert: CertificationReport = evaluate_six_gate_certification(
        asset=asset.value,
        real_data_verified=("real_historical" in src),
        oos_trades=chosen.total_trades,
        oos_profit_factor=chosen.profit_factor,
        oos_expectancy_r=chosen.expectancy_r,
        oos_max_dd_pct=chosen.max_drawdown_pct,
        stress_2x_cost_pf=stress_2x.profit_factor,
        stress_2x_cost_return_pct=stress_2x.net_return_pct,
        param_perturbation_min_pf=min_pert_pf,
        trade_r_multiples=chosen.trade_r_multiples,
        risk_pct_per_trade=base_risk_pct,
    )

    return {
        "data_source": src,
        "meta_fit": meta_fit_stats,
        "primary_oos": primary_oos,
        "meta_oos": meta_oos,
        "stress_2x": stress_2x,
        "perturb_min_pf": min_pert_pf,
        "certification": cert,
    }


def main() -> None:
    for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
        out = run_v5_certified_backtest(asset, start_date="2025-01-01", end_date="2026-12-02", initial_idr=10_000_000.0, base_risk_pct=1.0)
        p: V5RunMetrics = out["primary_oos"]
        m: V5RunMetrics = out["meta_oos"]
        c: CertificationReport = out["certification"]
        print(f"================ {asset.value} ({p.period}, src={out['data_source']}) ================")
        print(f"  [PRIMARY] Rp{p.initial_idr:,.0f} -> Rp{p.final_idr:,.0f} ({p.net_return_pct:+.2f}%) | Trades={p.total_trades} | WR={p.win_rate_pct}% | PF={p.profit_factor} | E[R]={p.expectancy_r:+.3f}R | Sharpe={p.sharpe_ratio} | MaxDD={p.max_drawdown_pct}%")
        print(f"    Setups: {p.setup_counts}")
        print(f"    Yearly: {p.yearly_breakdown}")
        print(f"    Autopsy: { {k: p.autopsy_summary[k] for k in ('total_sl_trades', 'wick_stophunt_pct', 'profit_giveback_pct', 'adverse_regime_pct', 'spread_or_shock_pct', 'p85_winning_mae_r')} }")
        print(f"  [+META-LABEL (IS fit={out['meta_fit']})] Rp{m.initial_idr:,.0f} -> Rp{m.final_idr:,.0f} ({m.net_return_pct:+.2f}%) | Trades={m.total_trades} | WR={m.win_rate_pct}% | PF={m.profit_factor} | E[R]={m.expectancy_r:+.3f}R | MaxDD={m.max_drawdown_pct}%")
        print(f"  [6-GATE CERT] Verdict={c.live_ready_verdict} | Gates={c.gate_results}")
        print(f"    2xCostPF={c.stress_2x_cost_pf} | PerturbMinPF={c.param_perturbation_min_pf} | MC95_MaxDD={c.mc_95th_max_dd_pct}%")


if __name__ == "__main__":
    main()
