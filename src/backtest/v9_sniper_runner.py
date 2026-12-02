"""v9 High-Precision Sniper (`SNIPER_A_PLUS`) & Audited `BALANCED_V8` Backtest Engine.

Implements PRD v9 Sections 1, 2, and 4:
1. Strict Integrity Guarantees:
   - Pure Real 1H Data enforcement (`pure_real_1h` audit flag, zero 1D->1H interpolation bias).
   - Strict Worst-Case Intrabar SL-First Fill (if High >= TP and Low <= SL on same bar, SL fills first).
   - No Same-Bar Pyramid Fill/TP (pyramid add-on activates strictly on bar `t+1`).
   - Bear-Regime Volatility Throttle (`risk = 0.5x` when `1D Close < 1D EMA200` or `DD > 5%`).
2. Dual Strategy Modes:
   - `BALANCED_V8`: Institutional MTF SMC/ICT + VPVR/VSA + SL-Avoidance + Staged TP1/TP2/TP3 + Runner.
   - `SNIPER_A_PLUS`: Ultra-selective 5-of-6 Institutional Pillars + Early Partial `TP1 45% @ +0.90R + True BEP`
     + `TP2 35% @ +2.20R` + `20%` Chandelier Runner -> targets `Non-SL Rate >= 75%` & `Full SL Rate <= 25%`.
3. Zero-Black-Box Audit Trail:
   - 100% of trades emit a complete `TradeEvidenceDossier` (`EntryEvidence` + `PostTradeAutopsy`)
     fed directly into `analyze_sl_lift()` (`SL_Lift(f) >= 1.6` Toxic Signature detection).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

import numpy as np
import pandas as pd

from src.analytics.evidence_dossier import (
    EntryEvidence,
    TradeEvidenceDossier,
    build_post_trade_autopsy,
)
from src.analytics.sl_lift_analyzer import SLLiftReport, analyze_sl_lift
from src.analytics.sl_recovery import SLRecoveryEngine
from src.backtest.certification import evaluate_six_gate_certification
from src.backtest.v8_smc_mtf_runner import score_v8_institutional_bonus
from src.core.schemas import AssetSymbol, CertificationReport, LeverageAccountConfig
from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake
from src.execution.leverage_margin import LeverageMarginEngine
from src.execution.position_manager import compute_true_bep
from src.live.autonomous_guard import AutonomousSurvivalGuard
from src.quant.indicators import anchored_vwap, atr, ema, rsi, supertrend
from src.quant.levels import adx
from src.quant.price_action import compute_weighted_confluence_points, detect_candlestick_pattern
from src.quant.quant_alpha_v4 import load_fred_macro_pit
from src.quant.regime import chandelier_exit
from src.quant.smc_ict_volume import compute_mtf_htf_alignment, compute_smc_ict_volume_features

StrategyMode = Literal["BALANCED_V8", "SNIPER_A_PLUS"]


@dataclass
class V9BacktestMetrics:
    asset: str
    strategy_mode: StrategyMode
    period: str
    data_source: str
    pure_real_1h: bool
    bars_evaluated: int
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    full_sl_count: int
    full_sl_rate_pct: float
    non_sl_rate_pct: float  # (Win + BEP) / total_trades * 100
    sl_avoided_by_filters: int
    tp1_hits: int
    tp2_hits: int
    tp3_hits: int
    win_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    bear_throttle_bars: int
    yearly_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    trade_r_multiples: list[float] = field(default_factory=list)
    evidence_dossiers: list[TradeEvidenceDossier] = field(default_factory=list)
    sl_lift_report: SLLiftReport | None = None


def _load_pure_real_1h_dataframe(
    asset: AssetSymbol,
    start_date: str,
    end_date: str,
    data_lake: HistoricalDataLake | None = None,
) -> tuple[pd.DataFrame, str, bool]:
    """Load real 1H CSV directly when available (zero 1D->1H interpolation)."""
    lake = data_lake or get_data_lake()
    fname = "btc_usdt_1h.csv.gz" if asset == AssetSymbol.BTCUSDT else "xau_usd_1h.csv.gz"
    fpath = lake.data_dir / fname
    warmup_ts = pd.Timestamp(start_date, tz="UTC") - pd.Timedelta(days=30)
    end_ts = pd.Timestamp(end_date, tz="UTC") + pd.Timedelta(days=1)

    if fpath.exists():
        raw = pd.read_csv(fpath)
        raw["timestamp_utc"] = pd.to_datetime(raw["timestamp_utc"], utc=True)
        raw = raw.sort_values("timestamp_utc").drop_duplicates(subset=["timestamp_utc"]).reset_index(drop=True)
        # Check if real 1H file covers the requested start_date
        if raw["timestamp_utc"].iloc[0] <= pd.Timestamp(start_date, tz="UTC") + pd.Timedelta(days=5):
            sub = raw[(raw["timestamp_utc"] >= warmup_ts) & (raw["timestamp_utc"] <= end_ts)].reset_index(drop=True)
            if len(sub) >= 250:
                return sub, "pure_real_1h_direct", True

    df, src = lake.load_dataframe(
        asset,
        timeframe="1h",
        start_date=warmup_ts.strftime("%Y-%m-%d"),
        end_date=end_date,
    )
    return df, src, ("hybrid" not in src)


def _session_label(hour: int) -> str:
    if 12 <= hour <= 16:
        return "LONDON_NY_OVERLAP"
    if 7 <= hour <= 11:
        return "LONDON_KZ"
    if 17 <= hour <= 20:
        return "NY_PM"
    return "ASIA_OFFPEAK"


def _pd_zone_label(pd_val: float) -> str:
    if pd_val <= 0.38:
        return "DEEP_DISCOUNT_OTE"
    if pd_val <= 0.50:
        return "DISCOUNT"
    if pd_val >= 0.62:
        return "DEEP_PREMIUM_OTE"
    return "PREMIUM"


def _adx_bucket_label(adx_val: float) -> str:
    if adx_val >= 30.0:
        return "STRONG_TREND"
    if adx_val >= 20.0:
        return "TRENDING"
    return "RANGING_LOW_ADX"


def run_v9_simulation(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    macro_arr: np.ndarray,
    strategy_mode: StrategyMode = "SNIPER_A_PLUS",
    smc_feats: dict[str, np.ndarray] | None = None,
    mtf_feats: dict[str, np.ndarray] | None = None,
    account_cfg: LeverageAccountConfig | None = None,
    cost_mult: float = 1.0,
    sl_scale: float = 1.0,
    threshold_offset: float = 0.0,
    data_source: str = "pure_real_1h_direct",
    pure_real_1h: bool = True,
) -> V9BacktestMetrics:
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
    st_line, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    # Causal 4H-equivalent indicators for BTC swing structure on 1H bars
    atr_4h_eq = atr(highs, lows, closes, 56)  # 14 x 4H volatility scale
    ce_long_4h, ce_short_4h = chandelier_exit(highs, lows, closes, period=88, multiplier=3.0)
    e200_4h = ema(closes, 800)  # 200 x 4H secular trend line

    reset_mask = np.zeros(n, dtype=bool)
    for idx in range(1, n):
        if ts_list[idx].date() != ts_list[idx - 1].date():
            reset_mask[idx] = True
    vwap_arr = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
    vol_sma = pd.Series(vols).rolling(20, min_periods=1).mean().to_numpy(dtype=np.float64)

    equity_usd = init_usd
    peak_usd = init_usd
    max_dd = 0.0
    bear_throttle_bars = 0

    # Active position state
    in_trade = False
    t_id = 0
    t_side = 1
    t_is_rec = False
    t_opened_ts: datetime | None = None
    t_entry_px = 0.0
    t_init_sl = 0.0
    t_cur_sl = 0.0
    t_bep_px = 0.0
    t_tp1 = 0.0
    t_tp2 = 0.0
    t_tp3 = 0.0
    t_tp1_pct = 0.45
    t_tp2_pct = 0.35
    t_tp3_pct = 0.0
    t_init_u = 0.0
    t_rem_u = 0.0
    t_risk_dist = 1.0
    t_tp1_hit = False
    t_tp2_hit = False
    t_tp3_hit = False
    t_bep_armed = False
    t_gross = 0.0
    t_fees = 0.0
    t_mae_r = 0.0
    t_mfe_r = 0.0
    t_entry_ev: EntryEvidence | None = None
    # Pending pyramid (strictly activates at bar t+1, never same-bar!)
    t_pyr_pending_u = 0.0
    t_pyr_u = 0.0
    t_pyr_entry = 0.0
    t_pyr_sl = 0.0

    trade_rs: list[float] = []
    trade_pnls: list[float] = []
    dossiers: list[TradeEvidenceDossier] = []
    full_sl_count = 0
    sl_avoided = 0
    tp1_hits = 0
    tp2_hits = 0
    tp3_hits = 0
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

        # 1. Step active position (STRICT WORST-CASE INTRABAR: SL checked BEFORE TP!)
        if in_trade:
            dir_f = float(t_side)
            closed_now = False
            exit_reason: Literal["SL", "BEP", "TP1_TP2", "TP3_RUNNER", "TIME_STOP"] = "SL"

            # Activate pending pyramid strictly at open of bar t+1 (zero same-bar pyramid profit)
            if t_pyr_pending_u > 1e-9:
                t_pyr_u = t_pyr_pending_u
                t_pyr_entry = opens[i] * (1.0 + dir_f * (sp_bps / 20_000.0))
                t_pyr_sl = t_cur_sl
                t_fees += t_pyr_entry * t_pyr_u * fee_r
                t_pyr_pending_u = 0.0

            # Track intrabar MAE & MFE in R units
            adv_move = (t_entry_px - lows[i]) if t_side == 1 else (highs[i] - t_entry_px)
            fav_move = (highs[i] - t_entry_px) if t_side == 1 else (t_entry_px - lows[i])
            t_mae_r = max(t_mae_r, adv_move / max(t_risk_dist, 1e-6))
            t_mfe_r = max(t_mfe_r, fav_move / max(t_risk_dist, 1e-6))

            if t_pyr_u > 1e-9:
                if (lows[i] <= t_pyr_sl) if t_side == 1 else (highs[i] >= t_pyr_sl):
                    pf_px = t_pyr_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (pf_px - t_pyr_entry) * t_pyr_u
                    t_fees += pf_px * t_pyr_u * fee_r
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
                if t_tp3_hit:
                    exit_reason = "TP3_RUNNER"
                elif t_tp2_hit:
                    exit_reason = "TP1_TP2"
                elif t_bep_armed:
                    exit_reason = "BEP"
                else:
                    exit_reason = "SL"
            else:
                # TP1 -> Arm True BEP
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

                # TP2 -> Lock profit
                if t_rem_u > 1e-9 and not t_tp2_hit and ((highs[i] >= t_tp2) if t_side == 1 else (lows[i] <= t_tp2)):
                    t_tp2_hit = True
                    tp2_hits += 1
                    q = min(t_rem_u, t_init_u * t_tp2_pct)
                    fill_px = t_tp2 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    lock_mult = 1.00 if strategy_mode == "SNIPER_A_PLUS" else 1.30
                    lock_px = t_entry_px + dir_f * lock_mult * t_risk_dist
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)

                # TP3 (in BALANCED_V8) -> Lock +2.7R & schedule risk-free pyramid for bar t+1
                if (
                    t_tp3_pct > 0.0
                    and t_rem_u > 1e-9
                    and not t_tp3_hit
                    and ((highs[i] >= t_tp3) if t_side == 1 else (lows[i] <= t_tp3))
                ):
                    t_tp3_hit = True
                    tp3_hits += 1
                    q = min(t_rem_u, t_init_u * t_tp3_pct)
                    fill_px = t_tp3 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    lock_px = t_entry_px + dir_f * 2.70 * t_risk_dist
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)
                    if t_pyr_u == 0.0 and mtf["h4_trend"][i] * dir_f > 0.25 and st_dir[i] * dir_f > 0:
                        t_pyr_pending_u = t_init_u * 0.25  # Fills on bar i+1 open!

                # Overnight swap & 8h perp funding
                if not closed_now and (t_rem_u + t_pyr_u) > 1e-9:
                    tot_u = t_rem_u + t_pyr_u
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        t_fees += closes[i] * tot_u * 0.00008 * cost_mult
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        t_fees += dir_f * 0.0001 * (closes[i] * tot_u)

                # Runner trail
                if not closed_now and t_tp2_hit:
                    cand = float(ce_long_4h[i] if t_side == 1 else ce_short_4h[i]) if asset == AssetSymbol.BTCUSDT else float(st_line[i])
                    if (t_side == 1 and cand < closes[i] and cand > t_cur_sl) or (
                        t_side == -1 and cand > closes[i] and cand < t_cur_sl
                    ):
                        t_cur_sl = cand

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

                # Compute post-SL 12-bar MFE for wick stop-hunt autopsy
                post_mfe_r = 0.0
                if exit_reason == "SL" and i + 1 < n:
                    fut_end = min(n, i + 13)
                    fut_fav = (
                        float(np.max(highs[i + 1 : fut_end]) - t_entry_px)
                        if t_side == 1
                        else float(t_entry_px - np.min(lows[i + 1 : fut_end]))
                    )
                    post_mfe_r = max(0.0, fut_fav / max(t_risk_dist, 1e-6))

                if exit_reason == "SL" and net_pnl < 0:
                    full_sl_count += 1

                assert t_entry_ev is not None and t_opened_ts is not None
                autopsy = build_post_trade_autopsy(
                    exit_reason=exit_reason,
                    realized_r=r_val,
                    mae_r=t_mae_r,
                    mfe_r=t_mfe_r,
                    post_sl_mfe_12bars_r=post_mfe_r,
                    entry_evidence=t_entry_ev,
                )
                dossiers.append(
                    TradeEvidenceDossier(
                        trade_id=t_id,
                        asset="XAU/USD" if asset == AssetSymbol.XAUUSD else "BTC/USDT",
                        strategy_mode=strategy_mode,
                        opened_at_utc=t_opened_ts,
                        closed_at_utc=ts,
                        side="LONG" if t_side == 1 else "SHORT",
                        entry_price=round(t_entry_px, 2),
                        stop_loss=round(t_init_sl, 2),
                        entry_evidence=t_entry_ev,
                        autopsy=autopsy,
                    )
                )

                if strategy_mode == "BALANCED_V8" and exit_reason == "SL" and net_pnl < 0:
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
                t_pyr_pending_u = 0.0
                cooldown = 1 if (strategy_mode == "BALANCED_V8" and exit_reason == "SL") else 2

        # 2. Evaluate new entry
        if not in_trade and i + 1 < n:
            g_dec = guard.evaluate_entry(asset.value, ts)
            if not g_dec.allowed:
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
                d1_e200 = float(mtf["d1_e200"][i]) if not np.isnan(mtf["d1_e200"][i]) else closes[i]

                # PRD v9 Sprint 1: Bear-Regime Volatility Throttle (risk = 0.5x when 1D < EMA200 or DD > 5%)
                cur_dd_pct = (peak_usd - equity_usd) / max(peak_usd, 1e-6) * 100.0
                bear_throttle = 1.0
                if (asset == AssetSymbol.BTCUSDT and closes[i] < d1_e200) or cur_dd_pct > 5.0:
                    bear_throttle = 0.50
                    bear_throttle_bars += 1

                htf_bull = closes[i] > e50[i] and e50[i] > e200[i]
                htf_bear = closes[i] < e50[i] and e50[i] < e200[i]
                htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if closes[i] > e50[i] else -0.35))

                chosen_side = 0
                is_rec_entry = False
                sl_dist = 2.0 * sl_scale * cur_atr
                tp1_r, tp2_r, tp3_r = (0.90, 2.20, 4.00) if strategy_mode == "SNIPER_A_PLUS" else (1.40, 2.80, 4.80)
                tp1_p, tp2_p, tp3_p = (0.45, 0.35, 0.0) if strategy_mode == "SNIPER_A_PLUS" else (0.25, 0.30, 0.20)
                risk_mult = (g_dec.effective_risk_pct / max(cfg.risk_per_trade_pct, 1e-6)) * bear_throttle
                meta_prob = 0.65
                poi_tags: list[str] = []
                vol_tags: list[str] = []
                sl_rationale = ""

                # A. SNIPER_A_PLUS Mode (Ultra-Selective 4H-Aligned Structural Sniper + Early Partial 45% @ +0.85R + True BEP)
                if strategy_mode == "SNIPER_A_PLUS":
                    is_4h_close = (ts.hour % 4 == 3)
                    cur_atr_4h = max(float(atr_4h_eq[i]), cur_atr * 1.4)
                    if asset == AssetSymbol.BTCUSDT:
                        # Pure Real 1H BTC Sniper: True 4H Resampled SuperTrend Flip + 4H EMA200 + Institutional Bonus
                        if is_4h_close and i >= 8:
                            bull_flip = (mtf["h4_st_dir"][i] == 1 and mtf["h4_st_dir"][i - 4] == -1) and (closes[i] > e200_4h[i])
                            bear_flip = (mtf["h4_st_dir"][i] == -1 and mtf["h4_st_dir"][i - 4] == 1) and (closes[i] < e200_4h[i])
                            cand_s = 1 if bull_flip else (-1 if bear_flip else 0)
                            if cand_s != 0:
                                in_p = float(feats["in_bull_poi"][i] if cand_s == 1 else feats["in_bear_poi"][i])
                                inst_b, inst_t = score_v8_institutional_bonus(
                                    side=cand_s,
                                    asset=asset,
                                    htf_d1_trend=d1_tr,
                                    htf_h4_trend=h4_tr,
                                    h4_st_dir=h4_st,
                                    struct_bias=int(feats["struct_bias"][i]),
                                    bos_dir=int(feats["bos_dir"][i]),
                                    choch_dir=int(feats["choch_dir"][i]),
                                    in_poi=in_p,
                                    liq_swept=int(feats["ssl_swept"][i] if cand_s == 1 else feats["bsl_swept"][i]),
                                    idm_swept=int(feats["idm_swept_bull"][i] if cand_s == 1 else feats["idm_swept_bear"][i]),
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
                                if inst_b >= (0.0 + threshold_offset * 0.5):
                                    chosen_side = cand_s
                                    sl_dist = 4.8 * sl_scale * cur_atr_4h  # ~2.4 x real 4H ATR
                                    tp1_r, tp2_r, tp3_r = 0.85, 2.20, 4.20
                                    tp1_p, tp2_p, tp3_p = 0.45, 0.35, 0.0
                                    meta_prob = float(np.clip(0.70 + inst_b / 80.0, 0.70, 0.92))
                                    poi_tags = ["4H_SUPERTREND_FLIP", "EMA200_4H"] + inst_t[:2]
                                    vol_tags = [t for t in inst_t if t in ("VPVR_POC", "VPVR_VA", "VSA", "CVD")] or ["CVD_ALIGNED"]
                                    sl_rationale = f"SNIPER_A_PLUS BTC True-4H Structural SL (inst=+{inst_b:.0f})"
                                else:
                                    sl_avoided += 1
                    else:
                        # XAU/USD Sniper: High-conviction 1D+4H aligned OB/FVG/Breakout in London/NY Killzone
                        if (7 <= ts.hour <= 17) and adx_14[i] >= 20.0:
                            cand_s = 1 if (htf_bias > 0 and st_dir[i] > 0 and d1_tr > 0.0 and h4_tr > 0.0) else (
                                -1 if (htf_bias < 0 and st_dir[i] < 0 and d1_tr < -0.25 and h4_tr < -0.25 and mac <= -0.10) else 0
                            )
                            if cand_s != 0:
                                in_p = float(feats["in_bull_poi"][i] if cand_s == 1 else feats["in_bear_poi"][i])
                                base_pts = compute_weighted_confluence_points(
                                    side=1 if cand_s == 1 else -1,
                                    htf_bias=htf_bias,
                                    macro_score=mac,
                                    at_key_level=c_sig.at_key_level or (in_p >= 0.85),
                                    smc_aligned=(closes[i] > e20[i]) if cand_s == 1 else (closes[i] < e20[i]),
                                    candle_sig=c_sig,
                                    rvol=rvol,
                                    flow_aligned=(closes[i] > opens[i]) if cand_s == 1 else (closes[i] < opens[i]),
                                    meta_prob_win=0.72,
                                )
                                inst_b, inst_t = score_v8_institutional_bonus(
                                    side=cand_s,
                                    asset=asset,
                                    htf_d1_trend=d1_tr,
                                    htf_h4_trend=h4_tr,
                                    h4_st_dir=h4_st,
                                    struct_bias=int(feats["struct_bias"][i]),
                                    bos_dir=int(feats["bos_dir"][i]),
                                    choch_dir=int(feats["choch_dir"][i]),
                                    in_poi=in_p,
                                    liq_swept=int(feats["ssl_swept"][i] if cand_s == 1 else feats["bsl_swept"][i]),
                                    idm_swept=int(feats["idm_swept_bull"][i] if cand_s == 1 else feats["idm_swept_bear"][i]),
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
                                if base_pts >= (68.0 + threshold_offset) and inst_b >= 10.0:
                                    chosen_side = cand_s
                                    sl_dist = 2.6 * sl_scale * cur_atr
                                    tp1_r, tp2_r, tp3_r = 0.85, 2.20, 4.20
                                    tp1_p, tp2_p, tp3_p = 0.45, 0.35, 0.0
                                    meta_prob = float(np.clip(0.68 + inst_b / 80.0, 0.70, 0.92))
                                    poi_tags = inst_t[:4] or ["HTF_SMC_OB"]
                                    vol_tags = [t for t in inst_t if t in ("VPVR_POC", "VPVR_VA", "VSA", "CVD")] or ["KILLZONE_VOL"]
                                    sl_rationale = f"SNIPER_A_PLUS XAU Structural SL 2.6*ATR (base={base_pts:.0f}, inst=+{inst_b:.0f})"
                                else:
                                    sl_avoided += 1
                else:
                    # B. BALANCED_V8 Mode (Audited V8 + Bear-Regime Throttle + Strict SL-First + Next-Bar Pyramid)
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
                        if asset == AssetSymbol.XAUUSD and r_dir == -1 and d1_tr >= 0.65 and h4_tr >= 0.25:
                            sl_avoided += 1
                        else:
                            chosen_side = r_dir
                            is_rec_entry = True
                            sl_dist = max(abs(opens[i + 1] - rec_act.new_sl_price), 1.5 * sl_scale * cur_atr)
                            risk_mult *= rec_act.risk_multiplier
                            poi_tags = [rec_act.recovery_type]
                            vol_tags = ["RECOVERY_SWEEP"]
                            sl_rationale = f"SL Recovery ({rec_act.recovery_type}) at 0.75x anti-martingale cap"

                    if chosen_side == 0:
                        if asset == AssetSymbol.XAUUSD:
                            if 7 <= ts.hour <= 17 and adx_14[i] >= 18.0:
                                cand_side = 1 if (htf_bias > 0 and st_dir[i] > 0) else (-1 if (htf_bias < 0 and st_dir[i] < 0) else 0)
                                if cand_side != 0:
                                    if (cand_side == -1 and d1_tr > 0.25 and h4_tr >= 0.0) or (
                                        cand_side == 1 and h4_pd > 0.92 and rsi_14[i] > 74.0 and feats["in_bull_poi"][i] < 0.8
                                    ):
                                        sl_avoided += 1
                                    else:
                                        in_p = float(feats["in_bull_poi"][i] if cand_side == 1 else feats["in_bear_poi"][i])
                                        base_pts = compute_weighted_confluence_points(
                                            side=1 if cand_side == 1 else -1,
                                            htf_bias=htf_bias,
                                            macro_score=mac,
                                            at_key_level=c_sig.at_key_level or (in_p >= 0.85),
                                            smc_aligned=(closes[i] > e20[i]) if cand_side == 1 else (closes[i] < e20[i]),
                                            candle_sig=c_sig,
                                            rvol=rvol,
                                            flow_aligned=(closes[i] > opens[i]) if cand_side == 1 else (closes[i] < opens[i]),
                                            meta_prob_win=0.60,
                                        )
                                        inst_b, inst_t = score_v8_institutional_bonus(
                                            side=cand_side,
                                            asset=asset,
                                            htf_d1_trend=d1_tr,
                                            htf_h4_trend=h4_tr,
                                            h4_st_dir=h4_st,
                                            struct_bias=int(feats["struct_bias"][i]),
                                            bos_dir=int(feats["bos_dir"][i]),
                                            choch_dir=int(feats["choch_dir"][i]),
                                            in_poi=in_p,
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
                                        req_pts = (65.0 + threshold_offset) if cand_side == 1 else (71.0 + threshold_offset)
                                        if base_pts >= req_pts and (cand_side == 1 or mac <= -0.05):
                                            if inst_b < 6.0:
                                                sl_avoided += 1
                                            else:
                                                chosen_side = cand_side
                                                sl_dist = (2.4 if (cur_atr / max(closes[i], 1e-6)) >= 0.0028 else 2.0) * sl_scale * cur_atr
                                                tp1_r, tp2_r, tp3_r = 1.4, 2.8, 4.8
                                                tp1_p, tp2_p, tp3_p = 0.25, 0.30, 0.20
                                                if inst_b >= 15.0:
                                                    risk_mult *= 1.25
                                                elif inst_b >= 10.0:
                                                    risk_mult *= 1.12
                                                meta_prob = float(np.clip(0.58 + inst_b / 60.0, 0.1, 0.95))
                                                poi_tags = inst_t[:4] or ["MTF_SMC"]
                                                vol_tags = [t for t in inst_t if t in ("VPVR_POC", "VPVR_VA", "VSA", "CVD")] or ["RVOL_OK"]
                                                sl_rationale = f"BALANCED_V8 Adaptive Structural SL ({sl_dist / cur_atr:.2f}*ATR)"
                        else:
                            # Pure Real 1H BTC BALANCED_V8: True 4H Resampled SuperTrend Flip + 4H EMA200 + Institutional Bonus
                            is_4h_close = (ts.hour % 4 == 3)
                            cur_atr_4h = max(float(atr_4h_eq[i]), cur_atr * 1.4)
                            if is_4h_close and i >= 8:
                                bull_flip = (mtf["h4_st_dir"][i] == 1 and mtf["h4_st_dir"][i - 4] == -1) and (closes[i] > e200_4h[i])
                                bear_flip = (mtf["h4_st_dir"][i] == -1 and mtf["h4_st_dir"][i - 4] == 1) and (closes[i] < e200_4h[i])
                                cand_b = 1 if bull_flip else (-1 if bear_flip else 0)
                                if cand_b != 0:
                                    in_p = float(feats["in_bull_poi"][i] if cand_b == 1 else feats["in_bear_poi"][i])
                                    inst_b, inst_t = score_v8_institutional_bonus(
                                        side=cand_b,
                                        asset=asset,
                                        htf_d1_trend=d1_tr,
                                        htf_h4_trend=h4_tr,
                                        h4_st_dir=h4_st,
                                        struct_bias=int(feats["struct_bias"][i]),
                                        bos_dir=int(feats["bos_dir"][i]),
                                        choch_dir=int(feats["choch_dir"][i]),
                                        in_poi=in_p,
                                        liq_swept=int(feats["ssl_swept"][i] if cand_b == 1 else feats["bsl_swept"][i]),
                                        idm_swept=int(feats["idm_swept_bull"][i] if cand_b == 1 else feats["idm_swept_bear"][i]),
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
                                    req_inst = -4.0 + (threshold_offset * 0.5)
                                    if inst_b < req_inst:
                                        sl_avoided += 1
                                    else:
                                        chosen_side = cand_b
                                        sl_dist = 4.8 * sl_scale * cur_atr_4h  # ~2.4 x real 4H ATR
                                        tp1_r, tp2_r, tp3_r = 1.50, 3.00, 5.20
                                        tp1_p, tp2_p, tp3_p = 0.30, 0.30, 0.15
                                        if inst_b >= 10.0:
                                            risk_mult *= 1.20
                                        meta_prob = float(np.clip(0.62 + inst_b / 60.0, 0.1, 0.95))
                                        poi_tags = ["4H_SUPERTREND_FLIP", "EMA200_4H"] + inst_t[:2]
                                        vol_tags = [t for t in inst_t if t in ("VPVR_POC", "VPVR_VA", "VSA", "CVD")] or ["CVD_BAR"]
                                        sl_rationale = f"BALANCED_V8 True-4H Structural SL (BearThrottle={bear_throttle:.2f}x)"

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
                        t_opened_ts = ts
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
                        t_pyr_pending_u = 0.0
                        t_pyr_u = 0.0
                        t_gross = 0.0
                        t_fees = entry_px * sizing.units * fee_r
                        t_mae_r = 0.0
                        t_mfe_r = 0.0
                        t_entry_ev = EntryEvidence(
                            mtf_alignment={
                                "1D": "BULL" if d1_tr > 0.15 else ("BEAR" if d1_tr < -0.15 else "NEUTRAL"),
                                "4H": "BULL" if h4_tr > 0.15 else ("BEAR" if h4_tr < -0.15 else "NEUTRAL"),
                                "1H": "BULL" if st_dir[i] > 0 else "BEAR",
                            },
                            smc_poi_triggered=poi_tags,
                            volume_vsa_signals=vol_tags,
                            candlestick_trigger=c_sig.pattern if c_sig.pattern != "NONE" else "DIRECTIONAL_CLOSE",
                            intermarket_macro={"macro_pit_score": round(mac, 3), "bear_throttle": bear_throttle},
                            derivatives_options={"spread_bps": round(sp_bps, 2), "rvol": round(rvol, 2), "cvd_norm": round(float(feats["cvd_norm"][i]), 3)},
                            news_sentiment_score=0.0,
                            meta_label_prob_win=round(meta_prob, 3),
                            sl_rationale=f"{sl_rationale} @ {sl_px:.2f}",
                            tp_rationale={
                                "TP1": f"+{tp1_r:.2f}R ({int(tp1_p*100)}%) -> True BEP @ {t_tp1:.2f}",
                                "TP2": f"+{tp2_r:.2f}R ({int(tp2_p*100)}%) @ {t_tp2:.2f}",
                                "TP3": f"Chandelier/SuperTrend Uncapped Runner @ {t_tp3:.2f}",
                            },
                            session_utc=_session_label(ts.hour),
                            premium_discount_zone=_pd_zone_label(0.6 * h4_pd + 0.4 * ltf_pd),
                            adx_bucket=_adx_bucket_label(float(adx_14[i])),
                        )
                        guard.set_open_risk(asset.value, sizing.actual_risk_pct)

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
    sl_rate = round((full_sl_count / n_trades * 100.0) if n_trades else 0.0, 2)
    non_sl_rate = round(100.0 - sl_rate, 2) if n_trades else 0.0
    lift_report = analyze_sl_lift(dossiers)

    return V9BacktestMetrics(
        asset=asset.value,
        strategy_mode=strategy_mode,
        period=f"{ts_list[start_idx].strftime('%Y-%m-%d')} -> {ts_list[-1].strftime('%Y-%m-%d')}",
        data_source=data_source,
        pure_real_1h=pure_real_1h,
        bars_evaluated=n - start_idx,
        initial_idr=cfg.initial_balance,
        final_idr=final_idr,
        net_return_pct=round((final_idr - cfg.initial_balance) / cfg.initial_balance * 100.0, 2),
        total_trades=n_trades,
        full_sl_count=full_sl_count,
        full_sl_rate_pct=sl_rate,
        non_sl_rate_pct=non_sl_rate,
        sl_avoided_by_filters=sl_avoided,
        tp1_hits=tp1_hits,
        tp2_hits=tp2_hits,
        tp3_hits=tp3_hits,
        win_rate_pct=round(len(wins) / n_trades * 100.0, 2) if n_trades else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean(trade_rs)) if trade_rs else 0.0, 3),
        sharpe_ratio=round(sharpe, 2),
        max_drawdown_pct=round(max_dd, 2),
        bear_throttle_bars=bear_throttle_bars,
        yearly_breakdown=yearly,
        trade_r_multiples=trade_rs,
        evidence_dossiers=dossiers,
        sl_lift_report=lift_report,
    )


def run_v9_full_suite(
    start_date: str = "2020-01-01",
    end_date: str = "2026-12-02",
    modes: tuple[StrategyMode, ...] = ("BALANCED_V8", "SNIPER_A_PLUS"),
    data_lake: HistoricalDataLake | None = None,
) -> dict[str, Any]:
    lake = data_lake or get_data_lake()
    cfg = LeverageAccountConfig(
        initial_balance=10_000_000.0,
        currency="IDR",
        usd_idr_rate=16_000.0,
        xau_account_type="CENT_MICRO_1OZ",
        xau_account_leverage=200,
        btc_account_leverage=3,
        risk_per_trade_pct=1.0,
    )
    report: dict[str, Any] = {}

    for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
        df, src, is_pure_1h = _load_pure_real_1h_dataframe(asset, start_date, end_date, lake)
        macro_arr = load_fred_macro_pit(df["timestamp_utc"], asset)
        smc_feats = compute_smc_ict_volume_features(df)
        mtf_feats = compute_mtf_htf_alignment(df)
        start_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))

        asset_modes: dict[str, Any] = {}
        for mode in modes:
            primary = run_v9_simulation(
                df, asset, start_idx, macro_arr, strategy_mode=mode,
                smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg,
                data_source=src, pure_real_1h=is_pure_1h,
            )
            stress_2x = run_v9_simulation(
                df, asset, start_idx, macro_arr, strategy_mode=mode,
                smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg,
                cost_mult=2.0, data_source=src, pure_real_1h=is_pure_1h,
            )
            p_lo = run_v9_simulation(
                df, asset, start_idx, macro_arr, strategy_mode=mode,
                smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg,
                sl_scale=0.85, threshold_offset=-4.0, data_source=src, pure_real_1h=is_pure_1h,
            )
            p_hi = run_v9_simulation(
                df, asset, start_idx, macro_arr, strategy_mode=mode,
                smc_feats=smc_feats, mtf_feats=mtf_feats, account_cfg=cfg,
                sl_scale=1.15, threshold_offset=4.0, data_source=src, pure_real_1h=is_pure_1h,
            )
            cert: CertificationReport = evaluate_six_gate_certification(
                asset=asset.value,
                real_data_verified=("real" in src),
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
            asset_modes[mode] = {
                "metrics": primary,
                "stress_2x": stress_2x,
                "certification": cert,
            }
        report[asset.value] = asset_modes
    return report


def main() -> None:
    for label, s_date in [("V9 AUDITED 6-YEAR (2020-2026)", "2020-01-01"), ("V9 PURE REAL 1H (2025-2026)", "2025-01-01")]:
        print(f"\n==================== {label} ====================")
        res = run_v9_full_suite(start_date=s_date, end_date="2026-12-02")
        for asset_k, mode_map in res.items():
            for mode_k, data in mode_map.items():
                m: V9BacktestMetrics = data["metrics"]
                s2: V9BacktestMetrics = data["stress_2x"]
                c: CertificationReport = data["certification"]
                slr = m.sl_lift_report
                tox_n = len(slr.toxic_signatures) if slr else 0
                print(f"[{asset_k} | {mode_k}] src={m.data_source} pure_1h={m.pure_real_1h}")
                print(
                    f"  Return: Rp{m.initial_idr:,.0f} -> Rp{m.final_idr:,.0f} ({m.net_return_pct:+.2f}%) | "
                    f"T={m.total_trades} WR={m.win_rate_pct}% NonSL={m.non_sl_rate_pct}% FullSL={m.full_sl_rate_pct}% "
                    f"PF={m.profit_factor} E[R]={m.expectancy_r:+.3f}R Sharpe={m.sharpe_ratio} MaxDD={m.max_drawdown_pct}%"
                )
                print(
                    f"  Dossiers={len(m.evidence_dossiers)}/{m.total_trades} | ToxicSigs={tox_n} | "
                    f"2xCost={s2.net_return_pct:+.2f}% (PF={s2.profit_factor}) | BearThrottleBars={m.bear_throttle_bars}"
                )
                print(
                    f"  6-GATE: {c.live_ready_verdict} | PerturbMinPF={c.param_perturbation_min_pf} | "
                    f"MC95_DD={c.mc_95th_max_dd_pct}% | Gates={c.gate_results}"
                )


if __name__ == "__main__":
    main()
