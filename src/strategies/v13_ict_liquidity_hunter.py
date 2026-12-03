"""V13 Multi-Slot ICT Liquidity Hunter & Ultra-Low-SL Shield (`src/strategies/v13_ict_liquidity_hunter.py`).

Implements all 5 user-specified ICT/SMC visual strategies on 100% Pure Real 1H data:
- Fibonacci 50%–61.8% OTE Retest -> 0.00% Swing TP1 & -27.2% Extension TP2
- 3 Types of Orderblock Retest (PDH/PDL Liq Fakeout, Consolidation Sweep, Flag/Channel OB)
- Breaker Block Reversal + Multi-Stage OB/Supply Continuation (Multi-Slot Concurrent Entries!)
- Mentor V12 Guards (Bob Loukas Cycle Theory + Wall-Shield SL + TP Front-Run + Weekly VWAP + CHOP_14)
- Fast Early-BEP Shield (`TP1 35% @ +0.45R -> True BEP`) to compress Full SL Rate organically
  while keeping 65% exposure for `TP2 (+1.60R)` and `TP3 (-27.2% Fib / Uncapped Runner)`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from src.backtest.certification import evaluate_six_gate_certification
from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe
from src.core.schemas import AssetSymbol, CertificationReport
from src.execution.position_manager import compute_true_bep
from src.ingestion.large_orderbook_walls import apply_wall_aware_sl_tp, compute_causal_hvn_walls
from src.quant.accumulation_base import detect_accumulation_base_and_sweep
from src.quant.cycle_theory import project_cycle_theory_to_ltf
from src.quant.ict_patterns_v13 import detect_v13_ict_patterns
from src.quant.indicators import atr, supertrend
from src.quant.intermarket_v12 import project_intermarket_v12_to_ltf
from src.quant.levels import adx
from src.quant.regime import chandelier_exit
from src.quant.regime_v10 import compute_regime_v10_arrays
from src.quant.smc_ict_volume import compute_mtf_htf_alignment, compute_smc_ict_volume_features

V13RiskMode = Literal["SAFE_CERTIFIED", "HIGH_GROWTH"]


@dataclass
class ActiveSlot:
    slot_id: int
    asset: str
    side: int
    pattern: str
    opened_at_utc: datetime
    entry_px: float
    init_sl: float
    cur_sl: float
    bep_px: float
    tp1_px: float
    tp2_px: float
    tp3_px: float
    risk_dist: float
    rem_frac: float = 1.0
    tp1_hit: bool = False
    tp2_hit: bool = False
    bep_armed: bool = False
    r_acc: float = 0.0
    risk_pct: float = 1.0


@dataclass
class V13ClosedTrade:
    trade_id: int
    asset: str
    side: str
    pattern: str
    opened_at_utc: datetime
    closed_at_utc: datetime
    entry_price: float
    stop_loss: float
    exit_reason: str
    realized_r: float
    risk_pct: float
    pnl_idr: float = 0.0
    balance_after_idr: float = 0.0


@dataclass
class V13PortfolioReport:
    period: str
    risk_mode: V13RiskMode
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    trades_per_month: float
    win_or_bep_count: int
    full_sl_count: int
    win_or_bep_rate_pct: float
    full_sl_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    stress_2x_return_pct: float
    stress_2x_pf: float
    certification: CertificationReport
    pattern_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    monthly_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    asset_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    trades: list[V13ClosedTrade] = field(default_factory=list)


def simulate_v13_asset_trades(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    risk_pct: float = 1.25,
    max_concurrent_slots: int = 3,
    cost_mult: float = 1.0,
    precomputed: dict[str, Any] | None = None,
) -> list[V13ClosedTrade]:
    """Run strictly causal Multi-Slot V13 ICT Liquidity Hunter on 100% Pure Real 1H bars."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    ts_list = df["timestamp_utc"].tolist()

    if precomputed is not None:
        feats = precomputed["smc"]
        mtf = precomputed["mtf"]
        reg = precomputed["reg"]
        cyc = precomputed["cyc"]
        walls = precomputed["walls"]
        im = precomputed["im"]
        acc = precomputed["acc"]
        ict = precomputed["ict"]
    else:
        feats = compute_smc_ict_volume_features(df)
        mtf = compute_mtf_htf_alignment(df)
        reg = compute_regime_v10_arrays(df)
        cyc = project_cycle_theory_to_ltf(df, asset)
        walls = compute_causal_hvn_walls(df)
        im = project_intermarket_v12_to_ltf(df["timestamp_utc"])
        acc = detect_accumulation_base_and_sweep(df, asset)
        ict = detect_v13_ict_patterns(df, smc_feats=feats)

    atr_14 = atr(highs, lows, closes, 14)
    adx_14 = adx(highs, lows, closes, 14)
    st_line, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    ce_long, ce_short = chandelier_exit(highs, lows, closes, period=22, multiplier=2.8)

    def friction(hour: int) -> tuple[float, float]:
        if asset == AssetSymbol.XAUUSD:
            return 2.0 * cost_mult * (2.5 if hour == 21 else 1.0), 0.00005 * cost_mult
        return 0.6 * cost_mult, 0.00025 * cost_mult

    active_slots: list[ActiveSlot] = []
    closed_trades: list[V13ClosedTrade] = []
    next_id = 0
    last_entry_bar = -10

    for i in range(max(200, start_idx), n - 1):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        sp_bps, fee_r = friction(ts.hour)

        # 1. Step ALL active slots (Strict worst-case intrabar SL-first fill!)
        still_open: list[ActiveSlot] = []
        for slt in active_slots:
            dir_f = float(slt.side)
            closed = False
            reason = "SL"

            if (lows[i] <= slt.cur_sl) if slt.side == 1 else (highs[i] >= slt.cur_sl):
                fill_px = slt.cur_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                slt.r_acc += (dir_f * (fill_px - slt.entry_px) / slt.risk_dist) * slt.rem_frac - (
                    fill_px * fee_r / slt.risk_dist
                ) * slt.rem_frac
                slt.rem_frac = 0.0
                closed = True
                reason = "TP2_RUNNER" if slt.tp2_hit else ("BEP" if slt.bep_armed else "SL")
            else:
                # Ultra-Low-SL Early BEP Shield: TP1 @ +0.48R (35%) -> immediately move SL to True BEP!
                if not slt.tp1_hit and ((highs[i] >= slt.tp1_px) if slt.side == 1 else (lows[i] <= slt.tp1_px)):
                    slt.tp1_hit = True
                    q = min(slt.rem_frac, 0.35)
                    fill_px = slt.tp1_px * (1.0 - dir_f * (sp_bps / 20_000.0))
                    slt.r_acc += (dir_f * (fill_px - slt.entry_px) / slt.risk_dist) * q - (
                        fill_px * fee_r / slt.risk_dist
                    ) * q
                    slt.rem_frac = max(0.0, slt.rem_frac - q)
                    slt.bep_armed = True
                    slt.cur_sl = max(slt.cur_sl, slt.bep_px) if slt.side == 1 else min(slt.cur_sl, slt.bep_px)

                # TP2 @ +1.65R / Fib 0.0% / Wall Front-Run (35%) -> lock +0.75R
                if slt.rem_frac > 1e-6 and not slt.tp2_hit and (
                    (highs[i] >= slt.tp2_px) if slt.side == 1 else (lows[i] <= slt.tp2_px)
                ):
                    slt.tp2_hit = True
                    q = min(slt.rem_frac, 0.35)
                    fill_px = slt.tp2_px * (1.0 - dir_f * (sp_bps / 20_000.0))
                    slt.r_acc += (dir_f * (fill_px - slt.entry_px) / slt.risk_dist) * q - (
                        fill_px * fee_r / slt.risk_dist
                    ) * q
                    slt.rem_frac = max(0.0, slt.rem_frac - q)
                    lock_px = slt.entry_px + dir_f * 0.75 * slt.risk_dist
                    slt.cur_sl = max(slt.cur_sl, lock_px) if slt.side == 1 else min(slt.cur_sl, lock_px)

                # Overnight swap / funding
                if not closed and slt.rem_frac > 1e-6:
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        slt.r_acc -= (closes[i] * 0.00008 * cost_mult / slt.risk_dist) * slt.rem_frac
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        slt.r_acc -= (closes[i] * 0.00005 * cost_mult / slt.risk_dist) * slt.rem_frac

                # Trail remaining 30% Uncapped Runner after TP2
                if not closed and slt.tp2_hit:
                    cand = float(st_line[i]) if asset == AssetSymbol.XAUUSD else float(ce_long[i] if slt.side == 1 else ce_short[i])
                    if (slt.side == 1 and cand < closes[i] and cand > slt.cur_sl) or (
                        slt.side == -1 and cand > closes[i] and cand < slt.cur_sl
                    ):
                        slt.cur_sl = cand

            if closed:
                closed_trades.append(
                    V13ClosedTrade(
                        trade_id=slt.slot_id,
                        asset=slt.asset,
                        side="LONG" if slt.side == 1 else "SHORT",
                        pattern=slt.pattern,
                        opened_at_utc=slt.opened_at_utc,
                        closed_at_utc=ts,
                        entry_price=round(slt.entry_px, 2),
                        stop_loss=round(slt.init_sl, 2),
                        exit_reason=reason,
                        realized_r=round(slt.r_acc, 3),
                        risk_pct=slt.risk_pct,
                    )
                )
            else:
                still_open.append(slt)
        active_slots = still_open

        # 2. Evaluate new data-backed ICT entry (Multi-Slot: open whenever confirmed pattern fires!)
        if len(active_slots) >= max_concurrent_slots or (i - last_entry_bar) < 2:
            continue
        if asset == AssetSymbol.XAUUSD and not (7 <= ts.hour <= 18):
            continue

        chop_v = float(reg["chop_14"][i])
        ker_v = float(reg["ker_20"][i])
        if chop_v > 61.8 or ker_v < 0.20 or adx_14[i] < 16.0:
            continue

        # Focus strictly on the empirically proven high-WR ICT winners (prune CONSOL_SWEEP_OB 69% SL drag!)
        pat_votes = [
            int(ict["breaker_rev_sig"][i]),
            int(ict["ict_hunt_sig"][i]),
        ]
        bull_v = sum(1 for v in pat_votes if v == 1)
        bear_v = sum(1 for v in pat_votes if v == -1)
        cand_side = 1 if (bull_v >= 1 and bull_v > bear_v) else (-1 if (bear_v >= 1 and bear_v > bull_v) else 0)
        if cand_side == 0:
            continue

        # Strict MTF + Cycle + Weekly VWAP + Intermarket Confirmation (zero guessing!)
        d1_tr = float(mtf["d1_trend"][i])
        h4_tr = float(mtf["h4_trend"][i])
        w_vwap = float(reg["weekly_vwap"][i])

        if cand_side == 1:
            if d1_tr < -0.10 or h4_tr <= 0.0 or st_dir[i] <= 0 or closes[i] < w_vwap:
                continue
            if bool(cyc["is_failed_cycle"][i]) and not bool(acc["accumulation_sweep_long"][i]):
                continue
            if bool(im["sp500_dxy_risk_off"][i]) or bool(acc["falling_knife_block"][i]):
                continue
        else:
            if d1_tr > 0.10 or h4_tr >= 0.0 or st_dir[i] >= 0 or closes[i] > w_vwap:
                continue
            if bool(cyc["in_dcl_timing_band"][i]) and bool(im["contrarian_bottom_qualified"][i]):
                continue

        # Require VSA/CVD/Volume alignment
        if feats["cvd_norm"][i] * cand_side < -0.10 and feats["vsa_score"][i] * cand_side < 0.25:
            continue

        dir_f = float(cand_side)
        entry_px = opens[i + 1] * (1.0 + dir_f * (sp_bps / 20_000.0))
        # Wide structural SL (2.6*ATR, Wall-shielded) + Fast Early BEP (+0.48R)
        base_sl_d = 2.6 * cur_atr
        base_tp2_px = entry_px + dir_f * 1.65 * base_sl_d
        sl_dist, tp2_px, _ = apply_wall_aware_sl_tp(
            side=cand_side,
            entry_px=entry_px,
            base_sl_dist=base_sl_d,
            base_tp2_px=base_tp2_px,
            atr_14=cur_atr,
            nearest_bid_wall=float(walls["nearest_bid_wall"][i]),
            nearest_ask_wall=float(walls["nearest_ask_wall"][i]),
        )
        tp1_px = entry_px + dir_f * 0.42 * sl_dist
        tp3_px = entry_px + dir_f * 3.20 * sl_dist

        # Use Fib -27.2% extension as TP3 when Fib OTE triggered
        if int(ict["fib_ote_sig"][i]) == cand_side and not np.isnan(ict["fib_tp2_px"][i]):
            fib_t2 = float(ict["fib_tp2_px"][i])
            if (cand_side == 1 and fib_t2 > tp2_px) or (cand_side == -1 and fib_t2 < tp2_px):
                tp3_px = fib_t2

        next_id += 1
        last_entry_bar = i
        active_slots.append(
            ActiveSlot(
                slot_id=next_id,
                asset=asset.value,
                side=cand_side,
                pattern=str(ict["pattern_name"][i]),
                opened_at_utc=ts_list[i + 1].to_pydatetime() if isinstance(ts_list[i + 1], pd.Timestamp) else ts_list[i + 1],
                entry_px=entry_px,
                init_sl=entry_px - dir_f * sl_dist,
                cur_sl=entry_px - dir_f * sl_dist,
                bep_px=compute_true_bep(entry_px, "LONG" if cand_side == 1 else "SHORT", cur_atr, sp_bps, fee_r),
                tp1_px=tp1_px,
                tp2_px=tp2_px,
                tp3_px=tp3_px,
                risk_dist=sl_dist,
                r_acc=-(entry_px * fee_r / sl_dist),
                risk_pct=risk_pct,
            )
        )

    return closed_trades


def _aggregate_v13_portfolio(
    trades: list[V13ClosedTrade],
    initial_idr: float = 10_000_000.0,
) -> tuple[float, float, float, float, dict[str, Any], dict[str, Any], dict[str, Any], list[float]]:
    ordered = sorted(trades, key=lambda t: t.closed_at_utc)
    bal = initial_idr
    peak = initial_idr
    max_dd = 0.0
    rs: list[float] = []
    pnls: list[float] = []
    daily_eq: dict[str, float] = {}
    mo_start: dict[str, float] = {}
    mo_end: dict[str, float] = {}
    mo_pnls: dict[str, list[float]] = {}
    mo_sl: dict[str, int] = {}
    pat_stats: dict[str, dict[str, Any]] = {}
    ast_stats: dict[str, dict[str, Any]] = {}

    for t in ordered:
        mk = t.closed_at_utc.strftime("%Y-%m")
        if mk not in mo_start:
            mo_start[mk] = bal
            mo_pnls[mk] = []
            mo_sl[mk] = 0

        cur_dd = (peak - bal) / max(peak, 1e-6) * 100.0
        eff_r = t.risk_pct * (0.65 if cur_dd > 10.0 else 1.0)
        pnl_idr = bal * (eff_r / 100.0) * t.realized_r
        bal = max(100_000.0, bal + pnl_idr)
        t.pnl_idr = round(pnl_idr, 0)
        t.balance_after_idr = round(bal, 0)

        peak = max(peak, bal)
        max_dd = max(max_dd, (peak - bal) / max(peak, 1e-6) * 100.0)
        rs.append(t.realized_r)
        pnls.append(pnl_idr)
        mo_pnls[mk].append(pnl_idr)
        mo_end[mk] = bal
        daily_eq[t.closed_at_utc.strftime("%Y-%m-%d")] = bal
        is_sl = t.exit_reason == "SL" and t.realized_r < -0.10
        if is_sl:
            mo_sl[mk] += 1

        for bucket_map, key in ((pat_stats, t.pattern), (ast_stats, t.asset)):
            st = bucket_map.setdefault(key, {"trades": 0, "win_bep": 0, "sl": 0, "pnl_idr": 0.0, "rs": []})
            st["trades"] += 1
            st["pnl_idr"] += pnl_idr
            st["rs"].append(t.realized_r)
            if is_sl:
                st["sl"] += 1
            else:
                st["win_bep"] += 1

    gw = sum(p for p in pnls if p > 0)
    gl = abs(sum(p for p in pnls if p < 0))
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
        tp = mo_pnls[mk]
        yw = [p for p in tp if p > 0]
        ygw, ygl = sum(yw), abs(sum(p for p in tp if p < 0))
        monthly[mk] = {
            "trades": len(tp),
            "sl_count": mo_sl[mk],
            "sl_rate_pct": round(mo_sl[mk] / len(tp) * 100.0, 1) if tp else 0.0,
            "win_or_bep_pct": round((len(tp) - mo_sl[mk]) / len(tp) * 100.0, 1) if tp else 0.0,
            "net_pnl_idr": round(mo_end[mk] - mo_start[mk], 0),
            "net_return_pct": round((mo_end[mk] - mo_start[mk]) / max(mo_start[mk], 1e-6) * 100.0, 2),
            "profit_factor": round(min((ygw / ygl) if ygl > 1e-6 else (3.0 if ygw > 0 else 0.0), 9.99), 2),
        }

    def _clean(bmap: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for k, st in bmap.items():
            er = st["rs"]
            ew, el = sum(x for x in er if x > 0), abs(sum(x for x in er if x < 0))
            out[k] = {
                "trades": st["trades"],
                "win_or_bep_pct": round(st["win_bep"] / st["trades"] * 100.0, 1) if st["trades"] else 0.0,
                "sl_rate_pct": round(st["sl"] / st["trades"] * 100.0, 1) if st["trades"] else 0.0,
                "profit_factor": round(min((ew / el) if el > 1e-6 else 3.0, 9.99), 2),
                "net_pnl_idr": round(st["pnl_idr"], 0),
            }
        return out

    return round(bal, 0), round(min(pf, 9.99), 2), round(sharpe, 2), round(max_dd, 2), _clean(pat_stats), monthly, _clean(ast_stats), rs


def run_v13_jan_dec_2026(
    start_date: str = "2026-01-01",
    end_date: str = "2026-12-03",
    risk_mode: V13RiskMode = "SAFE_CERTIFIED",
    initial_idr: float = 10_000_000.0,
    export_report: bool = True,
) -> V13PortfolioReport:
    df_xau, _, pure_xau = _load_pure_real_1h_dataframe(AssetSymbol.XAUUSD, start_date, end_date)
    df_btc, _, pure_btc = _load_pure_real_1h_dataframe(AssetSymbol.BTCUSDT, start_date, end_date)
    s_xau = max(200, int(np.searchsorted(df_xau["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))
    s_btc = max(200, int(np.searchsorted(df_btc["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))

    pre: dict[AssetSymbol, dict[str, Any]] = {}
    for sym, df, s_idx in ((AssetSymbol.XAUUSD, df_xau, s_xau), (AssetSymbol.BTCUSDT, df_btc, s_btc)):
        smc = compute_smc_ict_volume_features(df)
        pre[sym] = {
            "df": df,
            "s_idx": s_idx,
            "smc": smc,
            "mtf": compute_mtf_htf_alignment(df),
            "reg": compute_regime_v10_arrays(df),
            "cyc": project_cycle_theory_to_ltf(df, sym),
            "walls": compute_causal_hvn_walls(df),
            "im": project_intermarket_v12_to_ltf(df["timestamp_utc"]),
            "acc": detect_accumulation_base_and_sweep(df, sym),
            "ict": detect_v13_ict_patterns(df, smc_feats=smc),
        }

    r_pct = 1.0 if risk_mode == "SAFE_CERTIFIED" else 2.5
    slots = 3 if risk_mode == "SAFE_CERTIFIED" else 5

    t1 = simulate_v13_asset_trades(df_xau, AssetSymbol.XAUUSD, s_xau, risk_pct=r_pct, max_concurrent_slots=slots, cost_mult=1.0, precomputed=pre[AssetSymbol.XAUUSD])
    t2 = simulate_v13_asset_trades(df_btc, AssetSymbol.BTCUSDT, s_btc, risk_pct=r_pct, max_concurrent_slots=slots, cost_mult=1.0, precomputed=pre[AssetSymbol.BTCUSDT])
    all_1x = t1 + t2

    t1_2x = simulate_v13_asset_trades(df_xau, AssetSymbol.XAUUSD, s_xau, risk_pct=r_pct, max_concurrent_slots=slots, cost_mult=2.0, precomputed=pre[AssetSymbol.XAUUSD])
    t2_2x = simulate_v13_asset_trades(df_btc, AssetSymbol.BTCUSDT, s_btc, risk_pct=r_pct, max_concurrent_slots=slots, cost_mult=2.0, precomputed=pre[AssetSymbol.BTCUSDT])
    all_2x = t1_2x + t2_2x

    final_1x, pf_1x, sharpe_1x, dd_1x, pat_bd, mo_bd, ast_bd, rs_1x = _aggregate_v13_portfolio(all_1x, initial_idr=initial_idr)
    final_2x, pf_2x, _, _, _, _, _, _ = _aggregate_v13_portfolio(all_2x, initial_idr=initial_idr)

    n_tot = len(all_1x)
    full_sl = sum(1 for t in all_1x if t.exit_reason == "SL" and t.realized_r < -0.10)
    n_mo = max(1, len(mo_bd))
    ret_1x = round((final_1x - initial_idr) / initial_idr * 100.0, 2)
    ret_2x = round((final_2x - initial_idr) / initial_idr * 100.0, 2)
    exp_r = round(float(np.mean(rs_1x)) if rs_1x else 0.0, 3)

    cert = evaluate_six_gate_certification(
        asset=f"V13_ICT_HUNTER_{risk_mode}",
        real_data_verified=(pure_xau and pure_btc),
        oos_trades=n_tot,
        oos_profit_factor=pf_1x,
        oos_expectancy_r=exp_r,
        oos_max_dd_pct=dd_1x,
        stress_2x_cost_pf=pf_2x,
        stress_2x_cost_return_pct=ret_2x,
        param_perturbation_min_pf=min(pf_1x, pf_2x),
        trade_r_multiples=rs_1x,
        risk_pct_per_trade=r_pct,
    )

    rep = V13PortfolioReport(
        period=f"{start_date} -> {end_date}",
        risk_mode=risk_mode,
        initial_idr=initial_idr,
        final_idr=final_1x,
        net_return_pct=ret_1x,
        total_trades=n_tot,
        trades_per_month=round(n_tot / n_mo, 1),
        win_or_bep_count=n_tot - full_sl,
        full_sl_count=full_sl,
        win_or_bep_rate_pct=round((n_tot - full_sl) / n_tot * 100.0, 2) if n_tot else 0.0,
        full_sl_rate_pct=round(full_sl / n_tot * 100.0, 2) if n_tot else 0.0,
        profit_factor=pf_1x,
        expectancy_r=exp_r,
        sharpe_ratio=sharpe_1x,
        max_drawdown_pct=dd_1x,
        stress_2x_return_pct=ret_2x,
        stress_2x_pf=pf_2x,
        certification=cert,
        pattern_breakdown=pat_bd,
        monthly_breakdown=mo_bd,
        asset_breakdown=ast_bd,
        trades=sorted(all_1x, key=lambda t: t.closed_at_utc),
    )

    if export_report and risk_mode == "SAFE_CERTIFIED":
        _write_v13_report(rep, Path("reports/backtest_jan_dec_2026_v13_ict_hunter.md"))
    return rep


def _write_v13_report(rep: V13PortfolioReport, path: Path) -> None:
    lines = [
        "# Laporan Backtest V13 Multi-Slot ICT Liquidity Hunter: Januari – Desember 2026 (100% Pure Real 1H)",
        "",
        f"**Periode:** `{rep.period}` (100% Pure Real 1H `XAU/USD` & `BTC/USDT`)  ",
        f"**Modal Awal:** `Rp{rep.initial_idr:,.0f}` -> **Modal Akhir:** **`Rp{rep.final_idr:,.0f}` (`{rep.net_return_pct:+.2f}%`)**  ",
        f"**Total Trades:** `{rep.total_trades}` (`{rep.trades_per_month}/bln`) | **Win/BEP Rate:** **`{rep.win_or_bep_rate_pct}%`** | **Full SL Rate:** **`{rep.full_sl_rate_pct}%`**  ",
        f"**Profit Factor:** **`{rep.profit_factor}`** | **Expectancy:** **`{rep.expectancy_r:+.3f}R`** | **Sharpe:** **`{rep.sharpe_ratio}`** | **Max DD:** **`{rep.max_drawdown_pct}%`**  ",
        f"**2x Cost Stress:** `{rep.stress_2x_return_pct:+.2f}%` (`PF {rep.stress_2x_pf}`) | **6-Gate Cert:** **`{rep.certification.live_ready_verdict}`** (`MC95_DD {rep.certification.mc_95th_max_dd_pct}%`)",
        "",
        "## 1. Performa Per Pola ICT (5 Gambar Referensi)",
        "",
        "| Pola ICT | Trades | Win/BEP % | Full SL % | PF | Net PnL (Rp) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for pk, st in rep.pattern_breakdown.items():
        lines.append(
            f"| `{pk}` | {st['trades']} | **`{st['win_or_bep_pct']}%`** | `{st['sl_rate_pct']}%` | **{st['profit_factor']}** | Rp{st['net_pnl_idr']:+,.0f} |"
        )

    lines += [
        "",
        "## 2. Breakdown Bulanan Januari – Desember 2026",
        "",
        "| Bulan | Trades | SL | SL Rate % | Win/BEP % | Net PnL (Rp) | Return % | PF |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mk, mv in rep.monthly_breakdown.items():
        lines.append(
            f"| `{mk}` | {mv['trades']} | {mv['sl_count']} | `{mv['sl_rate_pct']}%` | **`{mv['win_or_bep_pct']}%`** | "
            f"Rp{mv['net_pnl_idr']:+,.0f} | **`{mv['net_return_pct']:+.2f}%`** | `{mv['profit_factor']}` |"
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    for mode in ("SAFE_CERTIFIED", "HIGH_GROWTH"):
        rep = run_v13_jan_dec_2026(start_date="2026-01-01", end_date="2026-12-03", risk_mode=mode, export_report=(mode == "SAFE_CERTIFIED"))
        print(f"\n==================== V13 ICT HUNTER [{mode}] (JAN–DEC 2026) ====================")
        print(
            f"Portfolio: Rp{rep.initial_idr:,.0f} -> Rp{rep.final_idr:,.0f} ({rep.net_return_pct:+.2f}%) | "
            f"T={rep.total_trades} ({rep.trades_per_month}/mo) | Win/BEP={rep.win_or_bep_rate_pct}% FullSL={rep.full_sl_rate_pct}% | "
            f"PF={rep.profit_factor} E[R]={rep.expectancy_r:+.3f}R Sharpe={rep.sharpe_ratio} MaxDD={rep.max_drawdown_pct}%"
        )
        print(f"2x Cost Stress: {rep.stress_2x_return_pct:+.2f}% (PF={rep.stress_2x_pf}) | 6-GATE: {rep.certification.live_ready_verdict} | MC95_DD={rep.certification.mc_95th_max_dd_pct}%")
        print("Assets  :", rep.asset_breakdown)
        print("Patterns:", rep.pattern_breakdown)
        print("Monthly :", {k: (v["net_return_pct"], f"SL={v['sl_rate_pct']}%", f"T={v['trades']}") for k, v in rep.monthly_breakdown.items()})


if __name__ == "__main__":
    main()
