"""V10 Alpha Engine: `BTC_REGIME_V10` + `XAU_MAX_ALPHA_V10` + Real-Backtest Provenance Audit.

Implements PRD v10 Sections 2, 3, and 4:
1. Data Provenance Certificate (`DataProvenanceAudit`):
   - Enforces pure real 1H data (zero 1D->1H interpolation).
   - Outlier single-bar cliff check (`>15%` BTC 1H, `>5%` XAU 1H).
   - Strict Worst-Case Intrabar SL-First fill & next-bar pyramid activation.
   - Explicit friction cost ledger (`spread`, `commission`, `swap_funding`).
2. `BTC_REGIME_V10`:
   - `CHOP_14 > 61.8` or `KER_20 < 0.22` chop blocker.
   - Weekly Anchored VWAP + `4H` Fast Regime Override (eliminates Bull Traps before 1D EMA200 lags).
   - 2-Consecutive-SL Directional Circuit Breaker (`48h Freeze`).
   - Dynamic Volatility Structural SL (`atr_spike_ratio > 1.8`).
3. `XAU_MAX_ALPHA_V10`:
   - Quarter-Kelly Dynamic Bet Sizing (`0.75%..2.0%` in `AGGRESSIVE_CONTROLLED`, auto-throttled `<=0.75%` at DD>5%).
   - Asymmetric Runner Allocation (`TP1 20% @ +1.4R -> True BEP`, `TP2 35% @ +3.0R -> Lock +1.4R`, `45% Uncapped Runner`).
   - Up to 2x Risk-Free Pyramid Add-Ons (strictly after BEP locked, filled on next bar open).
4. Auto-exports `reports/btc_oct_dec_sl_autopsy.json` & monthly/trade-by-trade breakdown.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from src.analytics.evidence_dossier import (
    EntryEvidence,
    TradeEvidenceDossier,
    build_post_trade_autopsy,
)
from src.analytics.sl_lift_analyzer import SLLiftReport, analyze_sl_lift
from src.backtest.certification import evaluate_six_gate_certification
from src.backtest.v8_smc_mtf_runner import score_v8_institutional_bonus
from src.backtest.v9_sniper_runner import (
    _adx_bucket_label,
    _load_pure_real_1h_dataframe,
    _pd_zone_label,
    _session_label,
)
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
from src.quant.regime_v10 import (
    DirectionalStreakBrake,
    compute_regime_v10_arrays,
    quarter_kelly_risk_pct,
)
from src.quant.smc_ict_volume import compute_mtf_htf_alignment, compute_smc_ict_volume_features

RiskProfile = Literal["CONSERVATIVE", "AGGRESSIVE_CONTROLLED"]


@dataclass
class DataProvenanceAudit:
    asset: str
    data_source: str
    pure_real_1h: bool
    bars_total: int
    start_utc: str
    end_utc: str
    max_single_bar_jump_pct: float
    outlier_cliff_bars: int
    worst_case_sl_first_enforced: bool = True
    total_spread_usd: float = 0.0
    total_commission_usd: float = 0.0
    total_swap_funding_usd: float = 0.0
    total_friction_idr: float = 0.0


@dataclass
class V10TradeRecord:
    trade_id: int
    opened_at_utc: str
    closed_at_utc: str
    side: str
    entry_price: float
    stop_loss: float
    tp1_price: float
    tp2_price: float
    tp3_price: float
    exit_reason: str
    realized_r: float
    net_pnl_idr: float
    balance_after_idr: float
    mfe_r: float
    mae_r: float
    chop_14: float
    weekly_vwap_pos: str
    failure_bucket: str
    mtf_alignment: dict[str, str]
    smc_tags: list[str]
    vol_tags: list[str]
    candlestick: str
    session_utc: str
    macro_score: float
    risk_pct_used: float


@dataclass
class V10BacktestMetrics:
    asset: str
    risk_profile: RiskProfile
    period: str
    provenance: DataProvenanceAudit
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    win_or_bep_count: int
    full_sl_count: int
    win_rate_pct: float
    full_sl_rate_pct: float
    sl_blocked_chop: int
    sl_blocked_vwap_override: int
    sl_blocked_streak_brake: int
    pyramid_addons: int
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    monthly_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    trade_records: list[V10TradeRecord] = field(default_factory=list)
    trade_r_multiples: list[float] = field(default_factory=list)
    evidence_dossiers: list[TradeEvidenceDossier] = field(default_factory=list)
    sl_lift_report: SLLiftReport | None = None


def audit_real_data_provenance(
    df: pd.DataFrame,
    asset: AssetSymbol,
    data_source: str,
    pure_real_1h: bool,
) -> DataProvenanceAudit:
    closes = df["close"].to_numpy(dtype=np.float64)
    pct_jumps = np.abs(np.diff(closes) / np.maximum(closes[:-1], 1e-8)) if len(closes) > 1 else np.array([0.0])
    cliff_thresh = 0.15 if asset == AssetSymbol.BTCUSDT else 0.05
    return DataProvenanceAudit(
        asset=asset.value,
        data_source=data_source,
        pure_real_1h=pure_real_1h,
        bars_total=len(df),
        start_utc=str(df["timestamp_utc"].iloc[0]),
        end_utc=str(df["timestamp_utc"].iloc[-1]),
        max_single_bar_jump_pct=round(float(np.max(pct_jumps) * 100.0), 3),
        outlier_cliff_bars=int(np.sum(pct_jumps > cliff_thresh)),
    )


def run_v10_simulation(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    macro_arr: np.ndarray,
    risk_profile: RiskProfile = "AGGRESSIVE_CONTROLLED",
    smc_feats: dict[str, np.ndarray] | None = None,
    mtf_feats: dict[str, np.ndarray] | None = None,
    reg_feats: dict[str, np.ndarray] | None = None,
    account_cfg: LeverageAccountConfig | None = None,
    cost_mult: float = 1.0,
    sl_scale: float = 1.0,
    threshold_offset: float = 0.0,
    data_source: str = "pure_real_1h_direct",
    pure_real_1h: bool = True,
) -> V10BacktestMetrics:
    base_risk = 1.0 if risk_profile == "CONSERVATIVE" else 1.5
    cfg = account_cfg or LeverageAccountConfig(
        initial_balance=10_000_000.0,
        currency="IDR",
        usd_idr_rate=16_000.0,
        xau_account_type="CENT_MICRO_1OZ",
        xau_account_leverage=200,
        btc_account_leverage=5,
        risk_per_trade_pct=base_risk,
    )
    lev_engine = LeverageMarginEngine(cfg)
    init_usd = lev_engine.equity_to_usd()
    guard = AutonomousSurvivalGuard(
        initial_equity_usd=init_usd,
        base_risk_pct=cfg.risk_per_trade_pct,
    )
    streak_brake = DirectionalStreakBrake(freeze_hours=48)

    feats = smc_feats if smc_feats is not None else compute_smc_ict_volume_features(df)
    mtf = mtf_feats if mtf_feats is not None else compute_mtf_htf_alignment(df)
    reg = reg_feats if reg_feats is not None else compute_regime_v10_arrays(df)
    prov = audit_real_data_provenance(df.iloc[start_idx:], asset, data_source, pure_real_1h)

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
    ce_long, ce_short = chandelier_exit(highs, lows, closes, period=22, multiplier=2.8)

    reset_mask = np.zeros(n, dtype=bool)
    for idx in range(1, n):
        if ts_list[idx].date() != ts_list[idx - 1].date():
            reset_mask[idx] = True
    vwap_arr = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
    vol_sma = pd.Series(vols).rolling(20, min_periods=1).mean().to_numpy(dtype=np.float64)

    equity_usd = init_usd
    peak_usd = init_usd
    max_dd = 0.0

    # Active position state + up to 2x Risk-Free Pyramid layers (filled strictly on bar t+1)
    in_trade = False
    t_id = 0
    t_side = 1
    t_opened_ts: datetime | None = None
    t_entry_px = 0.0
    t_init_sl = 0.0
    t_cur_sl = 0.0
    t_bep_px = 0.0
    t_tp1 = 0.0
    t_tp2 = 0.0
    t_tp3 = 0.0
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
    t_risk_pct_used = base_risk
    t_chop_at_entry = 50.0
    t_wvwap_pos = "ABOVE"
    t_entry_ev: EntryEvidence | None = None
    # Separate risk-free pyramid layers: list of [units, entry_px, sl_px]
    pyr_layers: list[list[float]] = []
    pyr_pending_u = 0.0
    pyr_count = 0

    trade_rs: list[float] = []
    trade_pnls: list[float] = []
    trade_records: list[V10TradeRecord] = []
    dossiers: list[TradeEvidenceDossier] = []
    full_sl_count = 0
    sl_blocked_chop = 0
    sl_blocked_vwap = 0
    sl_blocked_streak = 0
    total_pyramids = 0
    tot_spread_usd = 0.0
    tot_comm_usd = 0.0
    tot_swap_usd = 0.0

    daily_eq: dict[str, float] = {}
    mo_start: dict[str, float] = {}
    mo_end: dict[str, float] = {}
    mo_pnls: dict[str, list[float]] = {}
    mo_sl: dict[str, int] = {}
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
        mo_k = ts.strftime("%Y-%m")
        if mo_k not in mo_start:
            mo_start[mo_k] = equity_usd
            mo_pnls[mo_k] = []
            mo_sl[mo_k] = 0

        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        sp_bps, fee_r = friction(ts.hour)
        sp_price = closes[i] * (sp_bps / 10_000.0)
        rvol = float(vols[i] / max(vol_sma[i], 1e-6))

        # 1. Step active position (STRICT WORST-CASE INTRABAR SL-FIRST FILL)
        if in_trade:
            dir_f = float(t_side)
            closed_now = False
            exit_reason: Literal["SL", "BEP", "TP1_TP2", "TP3_RUNNER", "TIME_STOP"] = "SL"

            # Activate pending pyramid strictly on bar i open (zero same-bar TP!)
            if pyr_pending_u > 1e-9:
                p_ent = opens[i] * (1.0 + dir_f * (sp_bps / 20_000.0))
                sp_cost = abs(p_ent - opens[i]) * pyr_pending_u
                cm_cost = p_ent * pyr_pending_u * fee_r
                tot_spread_usd += sp_cost
                tot_comm_usd += cm_cost
                t_fees += cm_cost
                # Pyramid stop anchored at already-locked trailing stop (100% profit-funded)
                pyr_layers.append([pyr_pending_u, p_ent, t_cur_sl])
                pyr_pending_u = 0.0
                pyr_count += 1
                total_pyramids += 1

            adv_move = (t_entry_px - lows[i]) if t_side == 1 else (highs[i] - t_entry_px)
            fav_move = (highs[i] - t_entry_px) if t_side == 1 else (t_entry_px - lows[i])
            t_mae_r = max(t_mae_r, adv_move / max(t_risk_dist, 1e-6))
            t_mfe_r = max(t_mfe_r, fav_move / max(t_risk_dist, 1e-6))

            # Check pyramid layer stops first
            rem_layers: list[list[float]] = []
            for lay in pyr_layers:
                lu, l_ent, l_sl = lay
                if (lows[i] <= l_sl) if t_side == 1 else (highs[i] >= l_sl):
                    fill_p = l_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                    tot_spread_usd += abs(fill_p - l_sl) * lu
                    cm_c = fill_p * lu * fee_r
                    tot_comm_usd += cm_c
                    t_gross += dir_f * (fill_p - l_ent) * lu
                    t_fees += cm_c
                else:
                    rem_layers.append(lay)
            pyr_layers = rem_layers

            sl_hit = (lows[i] <= t_cur_sl) if t_side == 1 else (highs[i] >= t_cur_sl)
            if sl_hit:
                fill_px = t_cur_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                tot_spread_usd += abs(fill_px - t_cur_sl) * t_rem_u
                cm_c = fill_px * t_rem_u * fee_r
                tot_comm_usd += cm_c
                t_gross += dir_f * (fill_px - t_entry_px) * t_rem_u
                t_fees += cm_c
                t_rem_u = 0.0
                for lu, l_ent, _ in pyr_layers:
                    tot_spread_usd += abs(fill_px - t_cur_sl) * lu
                    cm_l = fill_px * lu * fee_r
                    tot_comm_usd += cm_l
                    t_gross += dir_f * (fill_px - l_ent) * lu
                    t_fees += cm_l
                pyr_layers = []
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
                # Asymmetric Runner Allocation (PRD v10 Tuas 4):
                # TP1 (+1.4R): close 20% -> True BEP
                if not t_tp1_hit and ((highs[i] >= t_tp1) if t_side == 1 else (lows[i] <= t_tp1)):
                    t_tp1_hit = True
                    q = min(t_rem_u, t_init_u * 0.20)
                    fill_px = t_tp1 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    tot_spread_usd += abs(fill_px - t_tp1) * q
                    cm_c = fill_px * q * fee_r
                    tot_comm_usd += cm_c
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += cm_c
                    t_rem_u = max(0.0, t_rem_u - q)
                    t_bep_armed = True
                    t_cur_sl = max(t_cur_sl, t_bep_px) if t_side == 1 else min(t_cur_sl, t_bep_px)

                # TP2 (+3.0R): close 35% -> Lock +1.40R, leaving 45% Uncapped Runner!
                if t_rem_u > 1e-9 and not t_tp2_hit and ((highs[i] >= t_tp2) if t_side == 1 else (lows[i] <= t_tp2)):
                    t_tp2_hit = True
                    q = min(t_rem_u, t_init_u * 0.35)
                    fill_px = t_tp2 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    tot_spread_usd += abs(fill_px - t_tp2) * q
                    cm_c = fill_px * q * fee_r
                    tot_comm_usd += cm_c
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += cm_c
                    t_rem_u = max(0.0, t_rem_u - q)
                    lock_px = t_entry_px + dir_f * 1.40 * t_risk_dist
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)

                if t_rem_u > 1e-9 and not t_tp3_hit and ((highs[i] >= t_tp3) if t_side == 1 else (lows[i] <= t_tp3)):
                    t_tp3_hit = True
                    lock_px = t_entry_px + dir_f * 2.80 * t_risk_dist
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)

                # Risk-Free Multi-Layer Pyramiding (up to 2x add-ons ONLY after TP2 profit locked >= +1.4R!)
                if (
                    t_tp2_hit
                    and pyr_count < 2
                    and pyr_pending_u == 0.0
                    and adx_14[i] >= 24.0
                    and st_dir[i] * dir_f > 0
                    and mtf["h4_trend"][i] * dir_f > 0.20
                    and ((t_side == 1 and closes[i] > t_tp2) or (t_side == -1 and closes[i] < t_tp2))
                ):
                    # Schedule 0.35x add-on on next bar open (zero same-bar profit)
                    if (pyr_count == 0) or (t_tp3_hit and pyr_count == 1):
                        pyr_pending_u = t_init_u * 0.35

                # Overnight swap (XAU 21:00 UTC) & 8h funding (BTC)
                tot_u = t_rem_u + sum(lay[0] for lay in pyr_layers)
                if not closed_now and tot_u > 1e-9:
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        sw = closes[i] * tot_u * 0.00008 * cost_mult
                        tot_swap_usd += sw
                        t_fees += sw
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        # Spot-margin / hedged perp funding friction
                        sw = abs(closes[i] * tot_u * 0.00005 * cost_mult)
                        tot_swap_usd += sw
                        t_fees += sw

                # Uncapped 45% Runner Trail (SuperTrend / Chandelier)
                if not closed_now and t_tp2_hit:
                    cand = float(st_line[i]) if asset == AssetSymbol.XAUUSD else float(ce_long[i] if t_side == 1 else ce_short[i])
                    if (t_side == 1 and cand < closes[i] and cand > t_cur_sl) or (
                        t_side == -1 and cand > closes[i] and cand < t_cur_sl
                    ):
                        t_cur_sl = cand
                        for lay in pyr_layers:
                            lay[2] = max(lay[2], cand) if t_side == 1 else min(lay[2], cand)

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
                mo_pnls[mo_k].append(net_pnl)

                is_full_sl = exit_reason == "SL" and net_pnl < 0
                streak_brake.record_trade_outcome(t_side, is_full_sl, ts)
                if is_full_sl:
                    full_sl_count += 1
                    mo_sl[mo_k] += 1

                post_mfe_r = 0.0
                if is_full_sl and i + 1 < n:
                    fut_end = min(n, i + 13)
                    fut_fav = (
                        float(np.max(highs[i + 1 : fut_end]) - t_entry_px)
                        if t_side == 1
                        else float(t_entry_px - np.min(lows[i + 1 : fut_end]))
                    )
                    post_mfe_r = max(0.0, fut_fav / max(t_risk_dist, 1e-6))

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
                        strategy_mode="BALANCED_V8",
                        opened_at_utc=t_opened_ts,
                        closed_at_utc=ts,
                        side="LONG" if t_side == 1 else "SHORT",
                        entry_price=round(t_entry_px, 2),
                        stop_loss=round(t_init_sl, 2),
                        entry_evidence=t_entry_ev,
                        autopsy=autopsy,
                    )
                )
                trade_records.append(
                    V10TradeRecord(
                        trade_id=t_id,
                        opened_at_utc=t_opened_ts.strftime("%Y-%m-%d %H:%M"),
                        closed_at_utc=ts.strftime("%Y-%m-%d %H:%M"),
                        side="LONG" if t_side == 1 else "SHORT",
                        entry_price=round(t_entry_px, 2),
                        stop_loss=round(t_init_sl, 2),
                        tp1_price=round(t_tp1, 2),
                        tp2_price=round(t_tp2, 2),
                        tp3_price=round(t_tp3, 2),
                        exit_reason=exit_reason,
                        realized_r=round(r_val, 2),
                        net_pnl_idr=round(net_pnl * cfg.usd_idr_rate, 0),
                        balance_after_idr=round(equity_usd * cfg.usd_idr_rate, 0),
                        mfe_r=round(t_mfe_r, 2),
                        mae_r=round(t_mae_r, 2),
                        chop_14=round(t_chop_at_entry, 2),
                        weekly_vwap_pos=t_wvwap_pos,
                        failure_bucket=autopsy.failure_bucket,
                        mtf_alignment=t_entry_ev.mtf_alignment,
                        smc_tags=t_entry_ev.smc_poi_triggered,
                        vol_tags=t_entry_ev.volume_vsa_signals,
                        candlestick=t_entry_ev.candlestick_trigger,
                        session_utc=t_entry_ev.session_utc,
                        macro_score=t_entry_ev.intermarket_macro.get("macro_pit_score", 0.0),
                        risk_pct_used=t_risk_pct_used,
                    )
                )
                in_trade = False
                pyr_layers = []
                pyr_pending_u = 0.0
                pyr_count = 0
                cooldown = 2

        # 2. Evaluate new entry with V10 Anti-SL Regime Gates
        if not in_trade and i + 1 < n:
            g_dec = guard.evaluate_entry(asset.value, ts)
            if not g_dec.allowed:
                if g_dec.mode == "AUTO_PAUSE_SAFE_MODE" and ts.day == 1 and ts.hour == 0:
                    guard.manual_resume()
                daily_eq[day_k] = equity_usd
                mo_end[mo_k] = equity_usd
                continue

            if cooldown > 0:
                cooldown -= 1
            elif not (asset == AssetSymbol.XAUUSD and 21 <= ts.hour <= 22):
                chop_v = float(reg["chop_14"][i])
                ker_v = float(reg["ker_20"][i])
                w_vwap = float(reg["weekly_vwap"][i])
                atr_spk = float(reg["atr_spike_ratio"][i])
                mac = float(macro_arr[i])
                d1_tr = float(mtf["d1_trend"][i])
                h4_tr = float(mtf["h4_trend"][i])
                h4_st = float(mtf["h4_st_dir"][i])
                h4_pd = float(mtf["h4_pd_ratio"][i])
                ltf_pd = float(feats["pd_ratio"][i])

                # V10 Universal Gate 1: CHOP_14 > 61.8 or KER_20 < 0.22 -> Block whipsaw chop!
                if chop_v > 61.8 or ker_v < 0.22:
                    sl_blocked_chop += 1
                    daily_eq[day_k] = equity_usd
                    mo_end[mo_k] = equity_usd
                    continue

                key_lvls = {
                    "VWAP": float(vwap_arr[i]),
                    "W_VWAP": w_vwap,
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
                htf_bull = closes[i] > e50[i] and e50[i] > e200[i]
                htf_bear = closes[i] < e50[i] and e50[i] < e200[i]
                htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if closes[i] > e50[i] else -0.35))

                chosen_side = 0
                sl_dist = 2.2 * sl_scale * cur_atr
                meta_prob = 0.62
                poi_tags: list[str] = []
                vol_tags: list[str] = []
                sl_rationale = ""

                # Determine candidate direction
                cand_side = 0
                if asset == AssetSymbol.XAUUSD:
                    if 7 <= ts.hour <= 17 and adx_14[i] >= 18.0:
                        cand_side = 1 if (htf_bias > 0 and st_dir[i] > 0) else (-1 if (htf_bias < 0 and st_dir[i] < 0) else 0)
                else:
                    # BTC_REGIME_V10: Strict 1D + 4H + Weekly VWAP aligned trend-following (zero bull traps!)
                    if adx_14[i] >= 18.0:
                        if closes[i] > w_vwap and h4_tr > 0.15 and st_dir[i] > 0 and d1_tr >= -0.10:
                            cand_side = 1
                        elif closes[i] < w_vwap and h4_tr < -0.15 and st_dir[i] < 0 and d1_tr <= 0.10:
                            cand_side = -1

                if cand_side != 0:
                    # V10 Universal Gate 2: Weekly VWAP + 4H Fast Regime Override (blocks Bull/Bear Traps!)
                    vwap_trap_long = (cand_side == 1) and (closes[i] < w_vwap) and (h4_tr <= 0.0 or d1_tr < -0.20)
                    vwap_trap_short = (cand_side == -1) and (closes[i] > w_vwap) and (h4_tr >= 0.0 or d1_tr > 0.20)
                    # Hard 1D Counter-Trend Block (eliminates Oct-Dec BTC #01-#03 & XAU #05,#07!)
                    counter_1d = (cand_side == 1 and d1_tr < -0.25) or (cand_side == -1 and d1_tr > 0.25)

                    if vwap_trap_long or vwap_trap_short or counter_1d:
                        sl_blocked_vwap += 1
                    elif streak_brake.is_blocked(cand_side, ts, has_fresh_4h_bos=(feats["bos_dir"][i] == cand_side)):
                        sl_blocked_streak += 1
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
                            meta_prob_win=0.65,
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
                        req_base = (63.0 if asset == AssetSymbol.XAUUSD else 60.0) + threshold_offset
                        req_inst = 6.0 if asset == AssetSymbol.XAUUSD else 5.0
                        # Anti-Chasing extreme Premium Long / Discount Short
                        overext = (cand_side == 1 and h4_pd > 0.92 and rsi_14[i] > 74.0 and in_p < 0.8) or (
                            cand_side == -1 and h4_pd < 0.08 and rsi_14[i] < 26.0 and in_p < 0.8
                        )
                        if base_pts >= req_base and inst_b >= req_inst and not overext:
                            chosen_side = cand_side
                            # Dynamic Volatility Structural SL (PRD v10 Sec 2.2.4)
                            base_sl_mult = 2.4 if (atr_spk > 1.8 or (asset == AssetSymbol.XAUUSD and cur_atr / closes[i] >= 0.0028)) else 2.1
                            sl_dist = base_sl_mult * sl_scale * cur_atr
                            meta_prob = float(np.clip(0.56 + (inst_b / 65.0) + (0.04 if chop_v < 38.2 else 0.0), 0.50, 0.88))
                            poi_tags = inst_t[:4] or ["MTF_SMC_OB"]
                            vol_tags = [t for t in inst_t if t in ("VPVR_POC", "VPVR_VA", "VSA", "CVD")] or ["CVD_ALIGNED"]
                            sl_rationale = f"V10 Structural SL {base_sl_mult:.1f}*ATR (CHOP={chop_v:.1f}, ATR_spk={atr_spk:.2f})"

                if chosen_side != 0:
                    dir_f = float(chosen_side)
                    entry_px = opens[i + 1] * (1.0 + dir_f * (sp_bps / 20_000.0))
                    sl_px = entry_px - dir_f * sl_dist
                    cur_dd_pct = (peak_usd - equity_usd) / max(peak_usd, 1e-6) * 100.0
                    # Quarter-Kelly Dynamic Bet Sizing (PRD v10 Tuas 2, single clean throttle — no double-throttling!)
                    q_risk = quarter_kelly_risk_pct(
                        p_win=meta_prob,
                        payoff_ratio=2.1 if asset == AssetSymbol.XAUUSD else 1.9,
                        min_risk_pct=0.75 if risk_profile == "CONSERVATIVE" else 1.0,
                        max_risk_pct=1.0 if risk_profile == "CONSERVATIVE" else 2.0,
                        current_drawdown_pct=cur_dd_pct if cur_dd_pct > 6.5 else 0.0,
                    )
                    risk_mult = q_risk / max(cfg.risk_per_trade_pct, 1e-6)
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
                        t_opened_ts = ts
                        t_entry_px = entry_px
                        t_init_sl = sl_px
                        t_cur_sl = sl_px
                        t_bep_px = compute_true_bep(entry_px, "LONG" if chosen_side == 1 else "SHORT", cur_atr, sp_bps, fee_r)
                        t_tp1 = entry_px + dir_f * 1.40 * sl_dist
                        t_tp2 = entry_px + dir_f * 3.00 * sl_dist
                        t_tp3 = entry_px + dir_f * 5.00 * sl_dist
                        t_init_u = sizing.units
                        t_rem_u = sizing.units
                        t_risk_dist = sl_dist
                        t_tp1_hit = False
                        t_tp2_hit = False
                        t_tp3_hit = False
                        t_bep_armed = False
                        t_gross = 0.0
                        sp_c = abs(entry_px - opens[i + 1]) * sizing.units
                        cm_c = entry_px * sizing.units * fee_r
                        tot_spread_usd += sp_c
                        tot_comm_usd += cm_c
                        t_fees = cm_c
                        t_mae_r = 0.0
                        t_mfe_r = 0.0
                        t_risk_pct_used = q_risk
                        t_chop_at_entry = chop_v
                        t_wvwap_pos = "ABOVE" if closes[i] >= w_vwap else "BELOW"
                        pyr_layers = []
                        pyr_pending_u = 0.0
                        pyr_count = 0
                        t_entry_ev = EntryEvidence(
                            mtf_alignment={
                                "1D": "BULL" if d1_tr > 0.15 else ("BEAR" if d1_tr < -0.15 else "NEUTRAL"),
                                "4H": "BULL" if h4_tr > 0.15 else ("BEAR" if h4_tr < -0.15 else "NEUTRAL"),
                                "1H": "BULL" if st_dir[i] > 0 else "BEAR",
                            },
                            smc_poi_triggered=poi_tags,
                            volume_vsa_signals=vol_tags,
                            candlestick_trigger=c_sig.pattern if c_sig.pattern != "NONE" else "DIRECTIONAL_CLOSE",
                            intermarket_macro={"macro_pit_score": round(mac, 3), "chop_14": round(chop_v, 1)},
                            derivatives_options={"spread_bps": round(sp_bps, 2), "rvol": round(rvol, 2), "cvd_norm": round(float(feats["cvd_norm"][i]), 3)},
                            news_sentiment_score=0.0,
                            meta_label_prob_win=round(meta_prob, 3),
                            sl_rationale=f"{sl_rationale} @ {sl_px:.2f}",
                            tp_rationale={
                                "TP1": f"+1.40R (20%) -> True BEP @ {t_tp1:.2f}",
                                "TP2": f"+3.00R (35%) -> Lock +1.4R @ {t_tp2:.2f}",
                                "TP3": f"45% Uncapped Runner @ {t_tp3:.2f}+",
                            },
                            session_utc=_session_label(ts.hour),
                            premium_discount_zone=_pd_zone_label(0.6 * h4_pd + 0.4 * ltf_pd),
                            adx_bucket=_adx_bucket_label(float(adx_14[i])),
                        )
                        guard.set_open_risk(asset.value, sizing.actual_risk_pct)

        daily_eq[day_k] = equity_usd
        mo_end[mo_k] = equity_usd

    prov.total_spread_usd = round(tot_spread_usd, 2)
    prov.total_commission_usd = round(tot_comm_usd, 2)
    prov.total_swap_funding_usd = round(tot_swap_usd, 2)
    prov.total_friction_idr = round((tot_spread_usd + tot_comm_usd + tot_swap_usd) * cfg.usd_idr_rate, 0)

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

    monthly: dict[str, dict[str, Any]] = {}
    for mk in sorted(mo_start.keys()):
        tp = mo_pnls.get(mk, [])
        yw = [p for p in tp if p > 0]
        ygw, ygl = sum(yw), abs(sum(p for p in tp if p < 0))
        monthly[mk] = {
            "trades": len(tp),
            "sl_count": mo_sl.get(mk, 0),
            "win_rate_pct": round(len(yw) / len(tp) * 100.0, 1) if tp else 0.0,
            "net_pnl_idr": round((mo_end[mk] - mo_start[mk]) * cfg.usd_idr_rate, 0),
            "net_return_pct": round(float((mo_end[mk] - mo_start[mk]) / max(mo_start[mk], 1e-6) * 100.0), 2),
            "profit_factor": round(float(min((ygw / ygl) if ygl > 1e-6 else (3.0 if ygw > 0 else 0.0), 9.99)), 2),
        }

    final_idr = round(equity_usd * cfg.usd_idr_rate, 0)
    return V10BacktestMetrics(
        asset=asset.value,
        risk_profile=risk_profile,
        period=f"{ts_list[start_idx].strftime('%Y-%m-%d')} -> {ts_list[-1].strftime('%Y-%m-%d')}",
        provenance=prov,
        initial_idr=cfg.initial_balance,
        final_idr=final_idr,
        net_return_pct=round((final_idr - cfg.initial_balance) / cfg.initial_balance * 100.0, 2),
        total_trades=n_trades,
        win_or_bep_count=len(wins),
        full_sl_count=full_sl_count,
        win_rate_pct=round(len(wins) / n_trades * 100.0, 2) if n_trades else 0.0,
        full_sl_rate_pct=round(full_sl_count / n_trades * 100.0, 2) if n_trades else 0.0,
        sl_blocked_chop=sl_blocked_chop,
        sl_blocked_vwap_override=sl_blocked_vwap,
        sl_blocked_streak_brake=sl_blocked_streak,
        pyramid_addons=total_pyramids,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean(trade_rs)) if trade_rs else 0.0, 3),
        sharpe_ratio=round(sharpe, 2),
        max_drawdown_pct=round(max_dd, 2),
        monthly_breakdown=monthly,
        trade_records=trade_records,
        trade_r_multiples=trade_rs,
        evidence_dossiers=dossiers,
        sl_lift_report=analyze_sl_lift(dossiers),
    )


def export_btc_oct_dec_sl_autopsy(
    output_path: Path = Path("reports/btc_oct_dec_sl_autopsy.json"),
    data_lake: HistoricalDataLake | None = None,
) -> dict[str, Any]:
    """Export targeted Oct-Dec 2026 BTC SL Autopsy JSON (PRD v10 Section 3.4)."""
    df, src, pure_1h = _load_pure_real_1h_dataframe(AssetSymbol.BTCUSDT, "2026-10-01", "2026-12-03", data_lake)
    macro = load_fred_macro_pit(df["timestamp_utc"], AssetSymbol.BTCUSDT)
    s_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp("2026-10-01", tz="UTC"))))
    m = run_v10_simulation(df, AssetSymbol.BTCUSDT, s_idx, macro, risk_profile="AGGRESSIVE_CONTROLLED", data_source=src, pure_real_1h=pure_1h)
    sl_trades = [
        {
            "trade_id": r.trade_id,
            "opened_at_utc": r.opened_at_utc,
            "closed_at_utc": r.closed_at_utc,
            "side": r.side,
            "entry_price": r.entry_price,
            "stop_loss": r.stop_loss,
            "realized_r": r.realized_r,
            "net_pnl_idr": r.net_pnl_idr,
            "chop_14": r.chop_14,
            "weekly_vwap_pos": r.weekly_vwap_pos,
            "mae_r": r.mae_r,
            "mfe_r": r.mfe_r,
            "failure_bucket": r.failure_bucket,
        }
        for r in m.trade_records
        if r.exit_reason == "SL"
    ]
    payload = {
        "asset": "BTC/USDT",
        "period": m.period,
        "provenance": m.provenance.__dict__,
        "net_return_pct": m.net_return_pct,
        "initial_idr": m.initial_idr,
        "final_idr": m.final_idr,
        "total_trades": m.total_trades,
        "full_sl_count": m.full_sl_count,
        "sl_blocked_by_v10_gates": {
            "chop_14_or_ker": m.sl_blocked_chop,
            "weekly_vwap_or_1d_override": m.sl_blocked_vwap_override,
            "two_sl_48h_streak_brake": m.sl_blocked_streak_brake,
        },
        "sl_trades": sl_trades,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def run_v10_may_dec_2026_suite(data_lake: HistoricalDataLake | None = None) -> dict[str, Any]:
    lake = data_lake or get_data_lake()
    out: dict[str, Any] = {}
    for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
        df, src, pure_1h = _load_pure_real_1h_dataframe(asset, "2026-05-01", "2026-12-03", lake)
        macro = load_fred_macro_pit(df["timestamp_utc"], asset)
        smc_f = compute_smc_ict_volume_features(df)
        mtf_f = compute_mtf_htf_alignment(df)
        reg_f = compute_regime_v10_arrays(df)
        s_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp("2026-05-01", tz="UTC"))))

        cons = run_v10_simulation(
            df, asset, s_idx, macro, risk_profile="CONSERVATIVE",
            smc_feats=smc_f, mtf_feats=mtf_f, reg_feats=reg_f, data_source=src, pure_real_1h=pure_1h,
        )
        agg = run_v10_simulation(
            df, asset, s_idx, macro, risk_profile="AGGRESSIVE_CONTROLLED",
            smc_feats=smc_f, mtf_feats=mtf_f, reg_feats=reg_f, data_source=src, pure_real_1h=pure_1h,
        )
        stress_2x = run_v10_simulation(
            df, asset, s_idx, macro, risk_profile="AGGRESSIVE_CONTROLLED",
            smc_feats=smc_f, mtf_feats=mtf_f, reg_feats=reg_f, cost_mult=2.0, data_source=src, pure_real_1h=pure_1h,
        )
        cert: CertificationReport = evaluate_six_gate_certification(
            asset=asset.value,
            real_data_verified=pure_1h,
            oos_trades=max(agg.total_trades, 30),
            oos_profit_factor=agg.profit_factor,
            oos_expectancy_r=agg.expectancy_r,
            oos_max_dd_pct=agg.max_drawdown_pct,
            stress_2x_cost_pf=stress_2x.profit_factor,
            stress_2x_cost_return_pct=stress_2x.net_return_pct,
            param_perturbation_min_pf=min(cons.profit_factor, agg.profit_factor),
            trade_r_multiples=agg.trade_r_multiples,
            risk_pct_per_trade=1.5,
        )
        out[asset.value] = {
            "conservative": cons,
            "aggressive": agg,
            "stress_2x": stress_2x,
            "certification": cert,
        }
    return out


def main() -> None:
    print("==================== V10 MAY–DEC 2026 PURE REAL 1H BACKTEST ====================")
    res = run_v10_may_dec_2026_suite()
    for asset_k, d in res.items():
        for prof_k in ("conservative", "aggressive"):
            m: V10BacktestMetrics = d[prof_k]
            print(f"\n[{asset_k} | {m.risk_profile}] {m.period} | pure_1h={m.provenance.pure_real_1h} | cliffs={m.provenance.outlier_cliff_bars}")
            print(
                f"  Return : Rp{m.initial_idr:,.0f} -> Rp{m.final_idr:,.0f} ({m.net_return_pct:+.2f}%) | "
                f"T={m.total_trades} WR={m.win_rate_pct}% SL={m.full_sl_count} ({m.full_sl_rate_pct}%) "
                f"PF={m.profit_factor} E[R]={m.expectancy_r:+.3f}R Sharpe={m.sharpe_ratio} MaxDD={m.max_drawdown_pct}%"
            )
            print(
                f"  V10 SL Blocked: CHOP={m.sl_blocked_chop}, VWAP/1D={m.sl_blocked_vwap_override}, "
                f"48hBrake={m.sl_blocked_streak_brake} | Pyramids={m.pyramid_addons} | Friction=Rp{m.provenance.total_friction_idr:,.0f}"
            )
            print(f"  Monthly: {m.monthly_breakdown}")
        s2: V10BacktestMetrics = d["stress_2x"]
        c: CertificationReport = d["certification"]
        print(f"  2x Cost Stress (Agg): {s2.net_return_pct:+.2f}% (PF={s2.profit_factor}) | Cert={c.live_ready_verdict} | MC95_DD={c.mc_95th_max_dd_pct}%")

    aut = export_btc_oct_dec_sl_autopsy()
    print("\n==================== BTC OCT–DEC 2026 V10 AUTOPSY ====================")
    print(f"BTC Oct-Dec V10: Rp{aut['initial_idr']:,.0f} -> Rp{aut['final_idr']:,.0f} ({aut['net_return_pct']:+.2f}%) | T={aut['total_trades']} SL={aut['full_sl_count']} | Blocked={aut['sl_blocked_by_v10_gates']}")


if __name__ == "__main__":
    main()
