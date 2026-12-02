"""v8 Institutional MTF SMC/ICT + Volume Profile + VSA + SL-Avoidance Backtest Engine.

Evolves the top-performing V6 Autonomous 1H + Recovery engine by layering the complete
causal institutional stack WITHOUT discarding V6's proven risk/reward foundation:
1. Multi-Timeframe (MTF) Causal Cascade: 1D + 4H Trend/Structure -> 1H (or 30m/15m live) Execution.
2. Full SMC & ICT: BOS, CHoCH/MSS, Order Block (OB), Breaker/Mitigation Block, FVG/VOG,
   BSL/SSL Liquidity Sweep, EQH/EQL, Inducement (IDM), Premium & Discount Zone (0%-50%-100%).
3. Volume & Order Flow: Rolling VPVR (POC, VAH, VAL), VSA (Stopping Volume / No Supply / No Demand),
   CVD & CVD Divergence.
4. Fundamental & Classic: FRED PIT Macro (DFII10, DXY, US Net Liquidity, T10YIE, DFF),
   EMA 20/50/200, RSI/MACD Divergence, Candlestick Patterns (Pin Bar, Engulfing, Inside Bar),
   London & NY Killzones.
5. SL Avoidance + Staged Profit (TP1 / TP2 / TP3 + Uncapped Runner + Profit-Funded Risk-Free Pyramid)
   + 6-Gate Real-Money Certification (G1..G6).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from src.analytics.sl_recovery import SLRecoveryEngine
from src.backtest.certification import evaluate_six_gate_certification
from src.core.schemas import AssetSymbol, CertificationReport, LeverageAccountConfig
from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake
from src.execution.leverage_margin import LeverageMarginEngine
from src.execution.position_manager import compute_true_bep
from src.live.autonomous_guard import AutonomousSurvivalGuard
from src.quant.indicators import anchored_vwap, atr, ema, macd, rsi, supertrend
from src.quant.levels import adx
from src.quant.price_action import compute_weighted_confluence_points, detect_candlestick_pattern
from src.quant.quant_alpha_v4 import load_fred_macro_pit
from src.quant.regime import chandelier_exit, kaufman_efficiency_ratio, volatility_target_multiplier
from src.quant.smc_ict_volume import compute_mtf_htf_alignment, compute_smc_ict_volume_features


@dataclass
class V8BacktestMetrics:
    asset: str
    period: str
    data_source: str
    bars_evaluated: int
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    sl_count: int
    sl_rate_pct: float
    sl_avoided_by_filters: int
    pyramid_addons: int
    recovery_trades: int
    recovery_wins: int
    tp1_hits: int
    tp2_hits: int
    tp3_hits: int
    win_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    circuit_breaker_halts: int
    confluence_breakdown: dict[str, int] = field(default_factory=dict)
    yearly_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    trade_r_multiples: list[float] = field(default_factory=list)


def score_v8_institutional_bonus(
    side: int,
    asset: AssetSymbol,
    htf_d1_trend: float,
    htf_h4_trend: float,
    h4_st_dir: float,
    struct_bias: int,
    bos_dir: int,
    choch_dir: int,
    in_poi: float,
    liq_swept: int,
    idm_swept: int,
    pd_ratio: float,
    h4_pd_ratio: float,
    close_px: float,
    vp_poc: float,
    vp_val: float,
    vp_vah: float,
    vsa_score: float,
    cvd_norm: float,
    cvd_div: int,
    mom_div: int,
    killzone_score: float,
    atr_14: float,
) -> tuple[float, list[str]]:
    """Compute additive Institutional SMC/ICT + Volume Profile + VSA + MTF confluence bonus (-12..+26 pts)."""
    dir_f = float(side)
    tags: list[str] = []
    bonus = 0.0

    # 1. MTF 1D + 4H Trend Cascade
    if htf_d1_trend * dir_f > 0.25:
        bonus += 4.0
        tags.append("HTF_1D")
    elif htf_d1_trend * dir_f < -0.30:
        bonus -= 5.0
    if htf_h4_trend * dir_f > 0.25 or h4_st_dir * dir_f > 0:
        bonus += 4.0
        tags.append("HTF_4H")
    elif htf_h4_trend * dir_f < -0.30:
        bonus -= 4.0

    # 2. SMC & ICT (BOS/CHoCH, OB/Breaker/FVG, BSL/SSL Sweep, IDM, Premium/Discount)
    if struct_bias == side:
        bonus += 2.5
    if bos_dir == side:
        bonus += 3.5
        tags.append("BOS")
    elif choch_dir == side:
        bonus += 2.5
        tags.append("CHOCH")
    if in_poi >= 0.80:
        bonus += 4.5
        tags.append("OB_FVG_BRK")
    if liq_swept == side:
        bonus += 4.0
        tags.append("LIQ_SWEEP")
    elif idm_swept == side:
        bonus += 3.0
        tags.append("IDM_SWEEP")

    eff_pd = 0.6 * h4_pd_ratio + 0.4 * pd_ratio
    if (side == 1 and eff_pd <= 0.55) or (side == -1 and eff_pd >= 0.45):
        bonus += 3.0
        tags.append("DISC_PREM_OK")
        if (side == 1 and 0.18 <= eff_pd <= 0.42) or (side == -1 and 0.58 <= eff_pd <= 0.82):
            bonus += 1.5
            tags.append("ICT_OTE")

    # 3. Volume Profile (POC/VAH/VAL) + VSA + CVD
    near_poc = abs(close_px - vp_poc) <= 0.65 * atr_14
    at_va_edge = (side == 1 and close_px <= vp_val + 0.5 * atr_14) or (
        side == -1 and close_px >= vp_vah - 0.5 * atr_14
    )
    if at_va_edge:
        bonus += 3.0
        tags.append("VPVR_VA")
    elif near_poc:
        bonus += 2.0
        tags.append("VPVR_POC")
    if vsa_score * dir_f >= 0.45:
        bonus += 3.0
        tags.append("VSA")
    if cvd_norm * dir_f >= 0.15:
        bonus += 2.0
        tags.append("CVD")
    if cvd_div == side:
        bonus += 2.0
        tags.append("CVD_DIV")
    if mom_div == side:
        bonus += 1.5
        tags.append("MOM_DIV")
    if asset == AssetSymbol.XAUUSD and killzone_score >= 0.85:
        bonus += 2.0
        tags.append("KILLZONE")

    return round(float(np.clip(bonus, -12.0, 26.0)), 2), tags


def run_v8_simulation(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    macro_arr: np.ndarray,
    smc_feats: dict[str, np.ndarray] | None = None,
    mtf_feats: dict[str, np.ndarray] | None = None,
    account_cfg: LeverageAccountConfig | None = None,
    enable_recovery: bool = True,
    enable_pyramiding: bool = True,
    cost_mult: float = 1.0,
    sl_scale: float = 1.0,
    confluence_threshold: float = 65.0,
) -> V8BacktestMetrics:
    cfg = account_cfg or LeverageAccountConfig()
    lev_engine = LeverageMarginEngine(cfg)
    init_usd = lev_engine.equity_to_usd()
    guard = AutonomousSurvivalGuard(initial_equity_usd=init_usd, base_risk_pct=cfg.risk_per_trade_pct)
    recovery = SLRecoveryEngine(max_bars_after_sl=3, recovery_risk_mult=0.75)

    feats = smc_feats if smc_feats is not None else compute_smc_ict_volume_features(df)
    mtf = mtf_feats if mtf_feats is not None else compute_mtf_htf_alignment(df)

    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)
    ts_list = df["timestamp_utc"].tolist()

    atr_14 = atr(highs, lows, closes, 14)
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

    equity_usd = init_usd
    peak_usd = init_usd
    max_dd = 0.0
    cb_halts = 0

    # Active primary position + separate risk-free pyramid add-on ledger
    in_trade = False
    t_id = 0
    t_side = 1
    t_is_rec = False
    t_entry_px = 0.0
    t_init_sl = 0.0
    t_cur_sl = 0.0
    t_bep_px = 0.0
    t_tp1 = 0.0
    t_tp2 = 0.0
    t_tp3 = 0.0
    t_tp1_pct = 0.25
    t_tp2_pct = 0.30
    t_tp3_pct = 0.20
    t_init_u = 0.0
    t_rem_u = 0.0
    t_risk_dist = 1.0
    t_tp1_hit = False
    t_tp2_hit = False
    t_tp3_hit = False
    t_bep_armed = False
    t_pyr_u = 0.0
    t_pyr_entry = 0.0
    t_pyr_sl = 0.0
    t_gross = 0.0
    t_fees = 0.0

    trade_rs: list[float] = []
    trade_pnls: list[float] = []
    sl_count = 0
    sl_avoided = 0
    pyramid_addons = 0
    rec_trades = 0
    rec_wins = 0
    tp1_hits = 0
    tp2_hits = 0
    tp3_hits = 0
    conf_breakdown: dict[str, int] = {}
    daily_eq: dict[str, float] = {}
    yr_start: dict[str, float] = {}
    yr_end: dict[str, float] = {}
    yr_pnls: dict[str, list[float]] = {}
    cooldown = 0

    asian_hi = np.nan
    asian_lo = np.nan
    pdh = np.nan
    pdl = np.nan
    day_hi = highs[0]
    day_lo = lows[0]
    cur_date = ts_list[0].date()

    def friction(hour: int) -> tuple[float, float]:
        if asset == AssetSymbol.XAUUSD:
            sp = 2.5 * cost_mult * (3.0 if hour == 21 else 1.0)
            return sp, 0.00005 * cost_mult
        return 1.0 * cost_mult, 0.0004 * cost_mult

    for i in range(2, n):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        d = ts.date()
        if d != cur_date:
            pdh, pdl = day_hi, day_lo
            day_hi, day_lo = highs[i], lows[i]
            asian_hi = highs[i] if ts.hour <= 6 else np.nan
            asian_lo = lows[i] if ts.hour <= 6 else np.nan
            cur_date = d
        else:
            day_hi = max(day_hi, highs[i])
            day_lo = min(day_lo, lows[i])
            if ts.hour <= 6:
                asian_hi = highs[i] if np.isnan(asian_hi) else max(asian_hi, highs[i])
                asian_lo = lows[i] if np.isnan(asian_lo) else min(asian_lo, lows[i])

        if i < start_idx:
            continue

        day_k = ts.strftime("%Y-%m-%d")
        yr_k = str(ts.year)
        if yr_k not in yr_start:
            yr_start[yr_k] = equity_usd
            yr_pnls[yr_k] = []

        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        sp_bps, fee_r = friction(ts.hour)
        sp_price = closes[i] * (sp_bps / 10_000.0)
        rvol = float(vols[i] / max(vol_sma[i], 1e-6))

        # 1. Step active position (worst-case intrabar: SL checked BEFORE TP)
        if in_trade:
            dir_f = float(t_side)
            closed_now = False
            exit_reason = "SL"

            # Check separate risk-free pyramid add-on SL first if active
            if t_pyr_u > 1e-9:
                pyr_sl_hit = (lows[i] <= t_pyr_sl) if t_side == 1 else (highs[i] >= t_pyr_sl)
                if pyr_sl_hit:
                    p_fill = t_pyr_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (p_fill - t_pyr_entry) * t_pyr_u
                    t_fees += p_fill * t_pyr_u * fee_r
                    t_pyr_u = 0.0

            sl_hit = (lows[i] <= t_cur_sl) if t_side == 1 else (highs[i] >= t_cur_sl)
            if sl_hit:
                fill_px = t_cur_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                t_gross += dir_f * (fill_px - t_entry_px) * t_rem_u
                t_fees += fill_px * t_rem_u * fee_r
                t_rem_u = 0.0
                if t_pyr_u > 1e-9:
                    t_gross += dir_f * (fill_px - t_pyr_entry) * t_pyr_u
                    t_fees += fill_px * t_pyr_u * fee_r
                    t_pyr_u = 0.0
                closed_now = True
                exit_reason = (
                    "TRAILING_STOP"
                    if (t_tp2_hit or t_tp3_hit)
                    else ("BEP" if t_bep_armed else "SL")
                )
            else:
                # Profit 1 (TP1) -> Arm True BEP
                if not t_tp1_hit and ((highs[i] >= t_tp1) if t_side == 1 else (lows[i] <= t_tp1)):
                    t_tp1_hit = True
                    tp1_hits += 1
                    q = min(t_rem_u, t_init_u * t_tp1_pct)
                    fill_px = t_tp1 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    t_bep_armed = True
                    t_cur_sl = max(t_cur_sl, t_bep_px) if t_side == 1 else min(t_cur_sl, t_bep_px)

                # Profit 2 (TP2) -> Lock +1.30R
                if t_rem_u > 1e-9 and not t_tp2_hit and ((highs[i] >= t_tp2) if t_side == 1 else (lows[i] <= t_tp2)):
                    t_tp2_hit = True
                    tp2_hits += 1
                    q = min(t_rem_u, t_init_u * t_tp2_pct)
                    fill_px = t_tp2 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    lock_px = t_entry_px + dir_f * 1.30 * t_risk_dist
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)

                # Profit 3 (TP3) -> Lock +2.70R, leave Uncapped Runner
                if t_rem_u > 1e-9 and not t_tp3_hit and ((highs[i] >= t_tp3) if t_side == 1 else (lows[i] <= t_tp3)):
                    t_tp3_hit = True
                    tp3_hits += 1
                    q = min(t_rem_u, t_init_u * t_tp3_pct)
                    fill_px = t_tp3 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    lock_px = t_entry_px + dir_f * 2.70 * t_risk_dist
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)

                # Profit-Funded Risk-Free Pyramid Add-On (ONLY when TP3 already locked >= +2.7R in mega-trend)
                if (
                    enable_pyramiding
                    and t_pyr_u == 0.0
                    and t_tp3_hit
                    and t_rem_u > 1e-9
                    and ((t_side == 1 and closes[i] > t_tp3) or (t_side == -1 and closes[i] < t_tp3))
                ):
                    if mtf["h4_trend"][i] * dir_f > 0.25 and st_dir[i] * dir_f > 0:
                        t_pyr_u = t_init_u * 0.25
                        t_pyr_entry = closes[i] * (1.0 + dir_f * (sp_bps / 20_000.0))
                        t_pyr_sl = t_cur_sl  # Shares already-locked +2.7R trailing stop
                        t_fees += t_pyr_entry * t_pyr_u * fee_r
                        pyramid_addons += 1

                # Overnight swap (XAU 21:00 UTC) & 8h perp funding (BTC)
                if not closed_now and (t_rem_u + t_pyr_u) > 1e-9:
                    tot_u = t_rem_u + t_pyr_u
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        t_fees += closes[i] * tot_u * 0.00008 * cost_mult
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        t_fees += dir_f * 0.0001 * (closes[i] * tot_u)

                # Runner trail
                if not closed_now and t_tp2_hit:
                    cand = float(ce_long[i] if t_side == 1 else ce_short[i]) if asset == AssetSymbol.BTCUSDT else float(st_line[i])
                    if (t_side == 1 and cand < closes[i] and cand > t_cur_sl) or (
                        t_side == -1 and cand > closes[i] and cand < t_cur_sl
                    ):
                        t_cur_sl = cand
                    if t_pyr_u > 1e-9 and (
                        (t_side == 1 and cand < closes[i] and cand > t_pyr_sl)
                        or (t_side == -1 and cand > closes[i] and cand < t_pyr_sl)
                    ):
                        t_pyr_sl = cand

            if closed_now:
                net_pnl = t_gross - t_fees
                equity_usd = max(1.0, equity_usd + net_pnl)
                guard.update_equity(equity_usd, ts)
                guard.set_open_risk(asset.value, 0.0)
                peak_usd = max(peak_usd, equity_usd)
                max_dd = max(max_dd, (peak_usd - equity_usd) / max(peak_usd, 1e-6) * 100.0)
                r_val = net_pnl / max(t_risk_dist * t_init_u, 1e-6)
                trade_rs.append(r_val)
                trade_pnls.append(net_pnl)
                yr_pnls[yr_k].append(net_pnl)
                if exit_reason == "SL" and net_pnl < 0:
                    sl_count += 1
                if t_is_rec:
                    rec_trades += 1
                    if net_pnl > 0:
                        rec_wins += 1
                if enable_recovery and exit_reason == "SL" and net_pnl < 0:
                    recovery.register_stop_loss(
                        trade_id=t_id,
                        side=1 if t_side == 1 else -1,
                        entry_price=t_entry_px,
                        sl_price=t_init_sl,
                        bar_index=i,
                        timestamp_utc=ts,
                        was_recovery_trade=t_is_rec,
                        atr_14=cur_atr,
                    )
                in_trade = False
                cooldown = 1 if (enable_recovery and exit_reason == "SL") else 2

        # 2. Evaluate new entry (SL Recovery FIRST, then Primary V8 MTF + SMC/ICT + Volume + Fundamental)
        if not in_trade and i + 1 < n:
            g_dec = guard.evaluate_entry(asset.value, ts)
            if not g_dec.allowed:
                cb_halts += 1
                if g_dec.mode == "AUTO_PAUSE_SAFE_MODE" and ts.day == 1 and ts.hour == 0:
                    guard.manual_resume()
                daily_eq[day_k] = equity_usd
                yr_end[yr_k] = equity_usd
                continue

            if cooldown > 0:
                cooldown -= 1
            elif not (asset == AssetSymbol.XAUUSD and 21 <= ts.hour <= 22):
                key_lvls = {
                    "VWAP": float(vwap_arr[i]),
                    "POC": float(feats["vp_poc"][i]),
                    "VAL": float(feats["vp_val"][i]),
                    "VAH": float(feats["vp_vah"][i]),
                    "EMA20_SWING": float(e20[i]),
                    "PDH": None if np.isnan(pdh) else float(pdh),
                    "PDL": None if np.isnan(pdl) else float(pdl),
                    "ASIAN_HI": None if np.isnan(asian_hi) else float(asian_hi),
                    "ASIAN_LO": None if np.isnan(asian_lo) else float(asian_lo),
                    "BULL_OB": None if np.isnan(feats["bull_ob_hi"][i]) else float(feats["bull_ob_hi"][i]),
                    "BEAR_OB": None if np.isnan(feats["bear_ob_lo"][i]) else float(feats["bear_ob_lo"][i]),
                }
                c_sig = detect_candlestick_pattern(
                    opens[i], highs[i], lows[i], closes[i],
                    opens[i - 1], highs[i - 1], lows[i - 1], closes[i - 1],
                    highs[i - 2], lows[i - 2],
                    atr_14=cur_atr,
                    rvol=rvol,
                    key_levels=key_lvls,
                )
                mac = float(macro_arr[i])
                d1_tr = float(mtf["d1_trend"][i])
                h4_tr = float(mtf["h4_trend"][i])
                h4_st = float(mtf["h4_st_dir"][i])
                h4_pd = float(mtf["h4_pd_ratio"][i])
                ltf_pd = float(feats["pd_ratio"][i])

                htf_bull = closes[i] > e50[i] and e50[i] > e200[i]
                htf_bear = closes[i] < e50[i] and e50[i] < e200[i]
                htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if closes[i] > e50[i] else -0.35))

                chosen_side = 0
                is_rec_entry = False
                sl_dist = 2.0 * sl_scale * cur_atr
                tp1_r, tp2_r, tp3_r = 1.4, 2.8, 4.6
                tp1_p, tp2_p, tp3_p = 0.25, 0.30, 0.20
                risk_mult = g_dec.effective_risk_pct / max(cfg.risk_per_trade_pct, 1e-6)
                active_tags: list[str] = []

                # A. SL-to-Profit Active Recovery
                if enable_recovery:
                    rec_act = recovery.evaluate_bar(
                        bar_index=i,
                        timestamp_utc=ts,
                        bar_high=highs[i],
                        bar_low=lows[i],
                        bar_close=closes[i],
                        atr_14=cur_atr,
                        candle_sig=c_sig,
                        macro_score=mac,
                    )
                    if rec_act.recovery_type != "NONE" and rec_act.direction != 0:
                        r_dir = int(rec_act.direction)
                        # SL Avoidance: don't counter-short strong 1D+4H secular gold bull
                        if asset == AssetSymbol.XAUUSD and r_dir == -1 and d1_tr >= 0.65 and h4_tr >= 0.25:
                            sl_avoided += 1
                        else:
                            chosen_side = r_dir
                            is_rec_entry = True
                            sl_dist = max(abs(opens[i + 1] - rec_act.new_sl_price), 1.5 * sl_scale * cur_atr)
                            risk_mult *= rec_act.risk_multiplier
                            active_tags = [rec_act.recovery_type]

                # B. Primary V6+V8 MTF SMC/ICT + Volume + Fundamental Entry
                if chosen_side == 0:
                    if asset == AssetSymbol.XAUUSD:
                        in_active = 7 <= ts.hour <= 17
                        if in_active and adx_14[i] >= 18.0:
                            cand_side = (
                                1
                                if (htf_bias > 0 and st_dir[i] > 0)
                                else (-1 if (htf_bias < 0 and st_dir[i] < 0) else 0)
                            )
                            if cand_side != 0:
                                # SL Avoidance 1: Secular Bull Guard (block counter-secular shorts when 1D & 4H bullish)
                                if cand_side == -1 and d1_tr > 0.25 and h4_tr >= 0.0:
                                    sl_avoided += 1
                                # SL Avoidance 2: Anti-Chasing extreme Premium Long / Discount Short without POI
                                elif cand_side == 1 and h4_pd > 0.92 and rsi_14[i] > 74.0 and feats["in_bull_poi"][i] < 0.8:
                                    sl_avoided += 1
                                elif cand_side == -1 and h4_pd < 0.08 and rsi_14[i] < 26.0 and feats["in_bear_poi"][i] < 0.8:
                                    sl_avoided += 1
                                else:
                                    smc_ok = (
                                        (cand_side == 1 and (closes[i] > e20[i] or feats["in_bull_poi"][i] >= 0.85))
                                        or (cand_side == -1 and (closes[i] < e20[i] or feats["in_bear_poi"][i] >= 0.85))
                                    )
                                    flow_ok = (
                                        (cand_side == 1 and (closes[i] > opens[i] or feats["vsa_score"][i] >= 0.45))
                                        or (cand_side == -1 and (closes[i] < opens[i] or feats["vsa_score"][i] <= -0.45))
                                    )
                                    base_pts = compute_weighted_confluence_points(
                                        side=1 if cand_side == 1 else -1,
                                        htf_bias=htf_bias,
                                        macro_score=mac,
                                        at_key_level=c_sig.at_key_level or (
                                            feats["in_bull_poi"][i] >= 0.85 if cand_side == 1 else feats["in_bear_poi"][i] >= 0.85
                                        ),
                                        smc_aligned=smc_ok,
                                        candle_sig=c_sig,
                                        rvol=rvol,
                                        flow_aligned=flow_ok,
                                        meta_prob_win=0.60,
                                    )
                                    inst_bonus, inst_tags = score_v8_institutional_bonus(
                                        side=cand_side,
                                        asset=asset,
                                        htf_d1_trend=d1_tr,
                                        htf_h4_trend=h4_tr,
                                        h4_st_dir=h4_st,
                                        struct_bias=int(feats["struct_bias"][i]),
                                        bos_dir=int(feats["bos_dir"][i]),
                                        choch_dir=int(feats["choch_dir"][i]),
                                        in_poi=float(feats["in_bull_poi"][i] if cand_side == 1 else feats["in_bear_poi"][i]),
                                        liq_swept=int(feats["ssl_swept"][i] if cand_side == 1 else feats["bsl_swept"][i]),
                                        idm_swept=int(feats["idm_swept_bull"][i] if cand_side == 1 else feats["idm_swept_bear"][i]),
                                        pd_ratio=ltf_pd,
                                        h4_pd_ratio=h4_pd,
                                        close_px=float(closes[i]),
                                        vp_poc=float(feats["vp_poc"][i]),
                                        vp_val=float(feats["vp_val"][i]),
                                        vp_vah=float(feats["vp_vah"][i]),
                                        vsa_score=float(feats["vsa_score"][i]),
                                        cvd_norm=float(feats["cvd_norm"][i]),
                                        cvd_div=int(feats["cvd_div"][i]),
                                        mom_div=int(feats["mom_div"][i]),
                                        killzone_score=float(feats["killzone_score"][i]),
                                        atr_14=cur_atr,
                                    )
                                    req_pts = confluence_threshold if cand_side == 1 else confluence_threshold + 6.0
                                    # STRICT QUALITY GATE (SL Avoidance): V6 base must pass AND V8 Institutional bonus must confirm (>= +6.0)
                                    # Never allow bonus points to sneak weak noise trades past base_pts!
                                    if base_pts >= req_pts and (cand_side == 1 or mac <= -0.05):
                                        if inst_bonus < 6.0:
                                            sl_avoided += 1
                                        else:
                                            chosen_side = cand_side
                                            # Adaptive Structural SL: wider (2.4 ATR) in high intraday volatility to avoid wick stop-hunts
                                            intraday_vol_pct = cur_atr / max(closes[i], 1e-6)
                                            base_sl_mult = 2.4 if intraday_vol_pct >= 0.0028 else 2.0
                                            sl_dist = base_sl_mult * sl_scale * cur_atr
                                            tp1_r, tp2_r, tp3_r = 1.4, 2.8, 4.8
                                            tp1_p, tp2_p, tp3_p = 0.25, 0.30, 0.20
                                            # A+ Institutional Conviction Sizing (MTF 1D+4H + OB/FVG + VPVR/VSA)
                                            if inst_bonus >= 15.0:
                                                risk_mult *= 1.30
                                            elif inst_bonus >= 10.0:
                                                risk_mult *= 1.15
                                            active_tags = inst_tags + ([c_sig.pattern] if c_sig.pattern != "NONE" else [])
                    else:
                        # BTC/USDT: V6 Proven Core + V8 MTF 4H/1D + SMC/ICT + VPVR + VSA Quality Gate & Conviction
                        if ker_20[i] >= 0.20:
                            tr = (
                                (0.35 if closes[i] > e20[i] else -0.35)
                                + (0.35 if e20[i] > e50[i] else -0.35)
                                + (0.30 if e50[i] > e200[i] else -0.30)
                            )
                            ms = float(np.tanh((macd_hist[i] - macd_hist[i - 1]) / max(cur_atr * 0.12, 1e-6)))
                            rn = float(np.clip((rsi_14[i] - 50.0) / 25.0, -1.0, 1.0))
                            cvd_bar = float(np.tanh(((closes[i] - opens[i]) / max(highs[i] - lows[i], 1e-6)) * rvol))
                            vsa_v = float(feats["vsa_score"][i])

                            sc = (
                                38.0 * tr
                                + 20.0 * st_dir[i]
                                + 18.0 * cvd_bar
                                + 14.0 * mac
                                + 10.0 * (0.5 * rn + 0.5 * ms)
                            )
                            if c_sig.pattern != "NONE":
                                sc += 8.0 * c_sig.direction

                            offset = confluence_threshold - 65.0
                            req = (35.0 if ker_20[i] >= 0.35 else 47.0) + offset
                            cand_b = 0
                            if sc >= req and st_dir[i] > 0:
                                cand_b = 1
                            elif sc <= -req and st_dir[i] < 0:
                                cand_b = -1

                            if cand_b != 0:
                                inst_bonus, inst_tags = score_v8_institutional_bonus(
                                    side=cand_b,
                                    asset=asset,
                                    htf_d1_trend=d1_tr,
                                    htf_h4_trend=h4_tr,
                                    h4_st_dir=h4_st,
                                    struct_bias=int(feats["struct_bias"][i]),
                                    bos_dir=int(feats["bos_dir"][i]),
                                    choch_dir=int(feats["choch_dir"][i]),
                                    in_poi=float(feats["in_bull_poi"][i] if cand_b == 1 else feats["in_bear_poi"][i]),
                                    liq_swept=int(feats["ssl_swept"][i] if cand_b == 1 else feats["bsl_swept"][i]),
                                    idm_swept=int(feats["idm_swept_bull"][i] if cand_b == 1 else feats["idm_swept_bear"][i]),
                                    pd_ratio=ltf_pd,
                                    h4_pd_ratio=h4_pd,
                                    close_px=float(closes[i]),
                                    vp_poc=float(feats["vp_poc"][i]),
                                    vp_val=float(feats["vp_val"][i]),
                                    vp_vah=float(feats["vp_vah"][i]),
                                    vsa_score=vsa_v,
                                    cvd_norm=float(feats["cvd_norm"][i]),
                                    cvd_div=int(feats["cvd_div"][i]),
                                    mom_div=int(feats["mom_div"][i]),
                                    killzone_score=float(feats["killzone_score"][i]),
                                    atr_14=cur_atr,
                                )
                                # SL Avoidance on BTC: block true counter-HTF traps (against BOTH 1D & 4H, inst_bonus <= -4.0)
                                if inst_bonus <= -4.0:
                                    sl_avoided += 1
                                else:
                                    chosen_side = cand_b
                                    sl_dist = 2.0 * sl_scale * cur_atr
                                    tp1_r, tp2_r, tp3_r = 1.20, 2.50, 4.50
                                    tp1_p, tp2_p, tp3_p = 0.25, 0.25, 0.15  # 35% uncapped runner preserved
                                    risk_mult *= float(w_vol[i])
                                    if inst_bonus >= 10.0:
                                        risk_mult *= 1.22
                                    active_tags = ["BTC_MTF_SMC"] + inst_tags

                if chosen_side != 0:
                    dir_f = float(chosen_side)
                    entry_px = opens[i + 1] * (1.0 + dir_f * (sp_bps / 20_000.0))
                    sl_px = entry_px - dir_f * sl_dist
                    sizing = lev_engine.calculate_order_sizing(
                        asset=asset,
                        entry_price=entry_px,
                        stop_loss=sl_px,
                        current_equity_usd=equity_usd,
                        spread_est_price=sp_price,
                        meta_multiplier=risk_mult,
                    )
                    if sizing.allowed and sizing.units > 0.0:
                        t_id += 1
                        in_trade = True
                        t_side = chosen_side
                        t_is_rec = is_rec_entry
                        t_entry_px = entry_px
                        t_init_sl = sl_px
                        t_cur_sl = sl_px
                        t_bep_px = compute_true_bep(entry_px, "LONG" if chosen_side == 1 else "SHORT", cur_atr, sp_bps, fee_r)
                        t_tp1 = entry_px + dir_f * tp1_r * sl_dist
                        t_tp2 = entry_px + dir_f * tp2_r * sl_dist
                        t_tp3 = entry_px + dir_f * tp3_r * sl_dist
                        t_tp1_pct = tp1_p
                        t_tp2_pct = tp2_p
                        t_tp3_pct = tp3_p
                        t_init_u = sizing.units
                        t_rem_u = sizing.units
                        t_risk_dist = sl_dist
                        t_tp1_hit = False
                        t_tp2_hit = False
                        t_tp3_hit = False
                        t_bep_armed = False
                        t_pyr_u = 0.0
                        t_pyr_entry = 0.0
                        t_pyr_sl = 0.0
                        t_gross = 0.0
                        t_fees = entry_px * sizing.units * fee_r
                        guard.set_open_risk(asset.value, sizing.actual_risk_pct)
                        for tg in active_tags:
                            conf_breakdown[tg] = conf_breakdown.get(tg, 0) + 1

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
        tp = yr_pnls.get(yr, [])
        yw = [p for p in tp if p > 0]
        ygw, ygl = sum(yw), abs(sum(p for p in tp if p < 0))
        yearly[yr] = {
            "trades": len(tp),
            "win_rate_pct": round(len(yw) / len(tp) * 100.0, 1) if tp else 0.0,
            "net_return_pct": round(float((yr_end[yr] - yr_start[yr]) / max(yr_start[yr], 1e-6) * 100.0), 2),
            "profit_factor": round(float(min((ygw / ygl) if ygl > 1e-6 else (3.0 if ygw > 0 else 0.0), 9.99)), 2),
        }

    final_idr = round(equity_usd * cfg.usd_idr_rate, 0)
    return V8BacktestMetrics(
        asset=asset.value,
        period=f"{ts_list[start_idx].strftime('%Y-%m-%d')} -> {ts_list[-1].strftime('%Y-%m-%d')}",
        data_source="real_historical",
        bars_evaluated=n - start_idx,
        initial_idr=cfg.initial_balance,
        final_idr=final_idr,
        net_return_pct=round((final_idr - cfg.initial_balance) / cfg.initial_balance * 100.0, 2),
        total_trades=n_trades,
        sl_count=sl_count,
        sl_rate_pct=round((sl_count / n_trades * 100.0) if n_trades else 0.0, 2),
        sl_avoided_by_filters=sl_avoided,
        pyramid_addons=pyramid_addons,
        recovery_trades=rec_trades,
        recovery_wins=rec_wins,
        tp1_hits=tp1_hits,
        tp2_hits=tp2_hits,
        tp3_hits=tp3_hits,
        win_rate_pct=round(len(wins) / n_trades * 100.0, 2) if n_trades else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean(trade_rs)) if trade_rs else 0.0, 3),
        sharpe_ratio=round(sharpe, 2),
        max_drawdown_pct=round(max_dd, 2),
        circuit_breaker_halts=cb_halts,
        confluence_breakdown=conf_breakdown,
        yearly_breakdown=yearly,
        trade_r_multiples=trade_rs,
    )


def run_v8_full_suite(
    start_date: str = "2020-01-01",
    end_date: str = "2026-12-02",
    data_lake: HistoricalDataLake | None = None,
) -> dict[str, Any]:
    lake = data_lake or get_data_lake()
    cfg = LeverageAccountConfig(
        initial_balance=10_000_000.0,
        currency="IDR",
        usd_idr_rate=16_000.0,
        xau_account_type="CENT_MICRO_1OZ",
        xau_account_leverage=200,
        btc_account_leverage=10,
        risk_per_trade_pct=1.0,
    )
    warmup_start = (pd.Timestamp(start_date, tz="UTC") - pd.Timedelta(days=60)).strftime("%Y-%m-%d")
    report: dict[str, Any] = {}

    for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
        df, src = lake.load_dataframe(asset, timeframe="1h", start_date=warmup_start, end_date=end_date)
        macro_arr = load_fred_macro_pit(df["timestamp_utc"], asset)
        smc_feats = compute_smc_ict_volume_features(df)
        mtf_feats = compute_mtf_htf_alignment(df)
        start_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))

        primary = run_v8_simulation(
            df, asset, start_idx, macro_arr, smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg
        )
        primary.data_source = src
        stress_2x = run_v8_simulation(
            df, asset, start_idx, macro_arr, smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg, cost_mult=2.0
        )
        p_lo = run_v8_simulation(
            df, asset, start_idx, macro_arr, smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg, sl_scale=0.85, confluence_threshold=60.0
        )
        p_hi = run_v8_simulation(
            df, asset, start_idx, macro_arr, smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg, sl_scale=1.15, confluence_threshold=70.0
        )

        cert: CertificationReport = evaluate_six_gate_certification(
            asset=asset.value,
            real_data_verified=("real_historical" in src),
            oos_trades=primary.total_trades,
            oos_profit_factor=primary.profit_factor,
            oos_expectancy_r=primary.expectancy_r,
            oos_max_dd_pct=primary.max_drawdown_pct,
            stress_2x_cost_pf=stress_2x.profit_factor,
            stress_2x_cost_return_pct=stress_2x.net_return_pct,
            param_perturbation_min_pf=min(p_lo.profit_factor, p_hi.profit_factor),
            trade_r_multiples=primary.trade_r_multiples,
            risk_pct_per_trade=cfg.risk_per_trade_pct,
        )
        report[asset.value] = {
            "metrics": primary,
            "stress_2x": stress_2x,
            "certification": cert,
        }
    return report


def main() -> None:
    for label, s_date in [("V8 6-YEAR (2020-2026)", "2020-01-01"), ("V8 2-YEAR RECENT (2025-2026)", "2025-01-01")]:
        print(f"\n==================== {label} ====================")
        res = run_v8_full_suite(start_date=s_date, end_date="2026-12-02")
        for asset_k, data in res.items():
            m: V8BacktestMetrics = data["metrics"]
            s2: V8BacktestMetrics = data["stress_2x"]
            c: CertificationReport = data["certification"]
            print(f"[{asset_k}] ({m.data_source})")
            print(
                f"  V8 MTF+SMC+VOL: Rp{m.initial_idr:,.0f} -> Rp{m.final_idr:,.0f} ({m.net_return_pct:+.2f}%) | "
                f"T={m.total_trades} WR={m.win_rate_pct}% PF={m.profit_factor} E[R]={m.expectancy_r:+.3f}R "
                f"Sharpe={m.sharpe_ratio} MaxDD={m.max_drawdown_pct}%"
            )
            print(
                f"  SL & STAGED TP: SL={m.sl_count} ({m.sl_rate_pct}%) SL_Avoided={m.sl_avoided_by_filters} | "
                f"TP1={m.tp1_hits} TP2={m.tp2_hits} TP3={m.tp3_hits} Pyramids={m.pyramid_addons} "
                f"Rec={m.recovery_trades} (Wins={m.recovery_wins})"
            )
            print(f"  2x Cost Stress: {s2.net_return_pct:+.2f}% PF={s2.profit_factor}")
            print(f"  Confluence    : {m.confluence_breakdown}")
            print(f"  Yearly        : {m.yearly_breakdown}")
            print(
                f"  6-GATE CERT   : {c.live_ready_verdict} | 2xCostPF={c.stress_2x_cost_pf} | "
                f"PerturbMinPF={c.param_perturbation_min_pf} | MC95_DD={c.mc_95th_max_dd_pct}% | Gates={c.gate_results}"
            )


if __name__ == "__main__":
    main()
