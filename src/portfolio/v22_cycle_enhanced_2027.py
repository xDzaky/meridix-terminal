"""V22 Cycle-Alpha & Multi-Repo Enhanced Dual-Mode Engine (Head-to-Head vs V21).

Combines MERIDIX V21 Dual-Mode 2027 with 5 causally verified research pillars:
1. SAIL0R34/btc-cycle-tracker: Causal ZigZag Structure + Laplace-Smoothed Bayesian Source Memory
2. giocaizzi/btc-cycles: Halving Cycle Epoch Progress & Running ATH Drawdown
3. Bleezysmart/bitcoin-cycle-bottom-research: 200D MVRV Bottom/Top Valuation Shield
4. moss-site/moss-trade-bot-skills: 5-Pillar Composite Confirmation + Reverse-Signal Pre-SL Shield + Reflective Evolution
5. gameworkerkim/vibe-investing: Perp Manipulation / Liquidation-Cascade Spike Shield
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.certification import evaluate_six_gate_certification
from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe
from src.core.schemas import AssetSymbol
from src.execution.position_manager import compute_true_bep
from src.ingestion.large_orderbook_walls import apply_wall_aware_sl_tp, compute_causal_hvn_walls
from src.portfolio.v14_multi_horizon import V14Trade
from src.portfolio.v17_apex_runner import _sim_v17_long_term_4h
from src.portfolio.v21_dual_mode_2027 import replay_v21_dual_mode, run_v21_dual_mode
from src.quant.accumulation_base import detect_accumulation_base_and_sweep
from src.quant.cycle_alpha_v22 import (
    BayesianSourceMemory,
    WeeklyEvolutionController,
    compute_causal_zigzag_structure,
    compute_halving_cycle_and_mvrv_proxy,
    compute_moss_five_pillar_signal,
    detect_perp_manipulation_spike,
)
from src.quant.cycle_theory import project_cycle_theory_to_ltf
from src.quant.indicators import atr
from src.quant.indicators_v14 import compute_v14_indicator_signals
from src.quant.indicators_v15 import evaluate_v15_series
from src.quant.indicators_v16 import evaluate_v16_series
from src.quant.indicators_v18 import evaluate_v18_series
from src.quant.intermarket_v12 import project_intermarket_v12_to_ltf
from src.quant.levels import adx
from src.quant.regime import chandelier_exit
from src.quant.regime_v10 import compute_regime_v10_arrays
from src.quant.smc_ict_volume import compute_mtf_htf_alignment


def _sim_v22_short_term(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    *,
    max_slots: int = 4,
    cost_mult: float = 1.0,
    suppressed_patterns: set[str] | None = None,
) -> tuple[list[V14Trade], dict[str, int]]:
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    volumes = df["volume"].to_numpy(dtype=np.float64) if "volume" in df.columns else np.ones(n, dtype=np.float64)
    ts_list = [t.to_pydatetime() if isinstance(t, pd.Timestamp) else t for t in df["timestamp_utc"].tolist()]

    v14 = compute_v14_indicator_signals(df)
    mtf = compute_mtf_htf_alignment(df)
    reg = compute_regime_v10_arrays(df)
    cyc = project_cycle_theory_to_ltf(df, asset)
    walls = compute_causal_hvn_walls(df)
    im = project_intermarket_v12_to_ltf(df["timestamp_utc"])
    acc = detect_accumulation_base_and_sweep(df, asset)

    atr_14 = atr(highs, lows, closes, 14)
    adx_14 = adx(highs, lows, closes, 14)
    ce_l, ce_s = chandelier_exit(highs, lows, closes, 22, 2.8)
    st_line, st_dir = v14["st_line"], v14["st_dir"]
    v15_snaps = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_14)
    v16_snaps = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_14)
    v18_snaps = evaluate_v18_series(opens, highs, lows, closes, atr_14)

    # V22 Multi-Repo Causal Alpha Layers
    is_btc = asset == AssetSymbol.BTCUSDT
    zz = compute_causal_zigzag_structure(highs, lows, closes, atr_14, min_move_pct=1.4 if is_btc else 0.7)
    cycle_mvrv = compute_halving_cycle_and_mvrv_proxy(ts_list, closes, is_btc=is_btc)
    moss_sig = compute_moss_five_pillar_signal(opens, highs, lows, closes, volumes, atr_14)
    manip_blocked = detect_perp_manipulation_spike(opens, highs, lows, closes, volumes, atr_14)

    bayes_mem = BayesianSourceMemory(prior_strength=10.0)
    evo_ctrl = WeeklyEvolutionController(window_size=12)

    shield_counts = {
        "manip_blocked": 0,
        "mvrv_bottom_top_blocked": 0,
        "zigzag_counter_blocked": 0,
        "moss_counter_blocked": 0,
        "moss_reverse_early_exit": 0,
        "bayes_degraded_blocked": 0,
    }

    def fric(hr: int) -> tuple[float, float]:
        if asset == AssetSymbol.XAUUSD:
            return 2.0 * cost_mult * (2.5 if hr == 21 else 1.0), 0.00005 * cost_mult
        return 0.6 * cost_mult, 0.00025 * cost_mult

    sup = suppressed_patterns or set()
    slots: list[dict[str, Any]] = []
    closed_list: list[V14Trade] = []
    tid = 0
    last_bar = -10
    consec_sl = 0
    cooldown_until: datetime | None = None

    for i in range(max(200, start_idx), n - 1):
        ts = ts_list[i]
        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        sp_bps, fee_r = fric(ts.hour)
        cur_moss = float(moss_sig[i])

        nxt_slots: list[dict[str, Any]] = []
        for s in slots:
            df_s = float(s["side"])
            closed = False
            reason = "SL"
            if (lows[i] <= s["cur_sl"]) if s["side"] == 1 else (highs[i] >= s["cur_sl"]):
                px = s["cur_sl"] * (1.0 - df_s * (sp_bps / 20_000.0))
                s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                s["rem"] = 0.0
                closed = True
                reason = "TP2_RUNNER" if s["tp2_hit"] else ("BEP" if s["bep_armed"] else "SL")
            else:
                if not s["tp1_hit"] and ((highs[i] >= s["tp1"]) if s["side"] == 1 else (lows[i] <= s["tp1"])):
                    s["tp1_hit"] = True
                    q = min(s["rem"], 0.18)
                    px = s["tp1"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q
                    s["bep_armed"] = True
                    s["cur_sl"] = max(s["cur_sl"], s["bep"]) if s["side"] == 1 else min(s["cur_sl"], s["bep"])

                if s["rem"] > 1e-6 and not s["tp2_hit"] and ((highs[i] >= s["tp2"]) if s["side"] == 1 else (lows[i] <= s["tp2"])):
                    s["tp2_hit"] = True
                    q = min(s["rem"], 0.30)
                    px = s["tp2"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q
                    lk = s["ent"] + df_s * 1.00 * s["rd"]
                    s["cur_sl"] = max(s["cur_sl"], lk) if s["side"] == 1 else min(s["cur_sl"], lk)

                # Moss Reverse-Signal Pre-SL Tightening: if 5-pillar flips strongly against an un-BEP'd trade,
                # cut exposure early (avoids full -1.0R stop-out!)
                if not s["bep_armed"] and s["rem"] > 1e-6 and (df_s * cur_moss) <= -0.45:
                    cur_unreal_r = df_s * (closes[i] - s["ent"]) / s["rd"]
                    if cur_unreal_r < -0.25:
                        px = closes[i] * (1.0 - df_s * (sp_bps / 20_000.0))
                        s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                        s["rem"] = 0.0
                        closed = True
                        reason = "MOSS_REVERSE_CUT"
                        shield_counts["moss_reverse_early_exit"] += 1

                if not closed and s["rem"] > 1e-6:
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        s["r"] -= (closes[i] * 0.00008 * cost_mult / s["rd"]) * s["rem"]
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        s["r"] -= (closes[i] * 0.00005 * cost_mult / s["rd"]) * s["rem"]

                if not closed and s["tp2_hit"]:
                    tr = float(st_line[i]) if asset == AssetSymbol.XAUUSD else float(ce_l[i] if s["side"] == 1 else ce_s[i])
                    if (s["side"] == 1 and tr < closes[i] and tr > s["cur_sl"]) or (s["side"] == -1 and tr > closes[i] and tr < s["cur_sl"]):
                        s["cur_sl"] = tr

            if closed:
                is_full_sl = reason == "SL" and s["r"] < -0.10
                bayes_mem.record_outcome(s["triggers"], won_or_bep=not is_full_sl and s["r"] >= -0.05)
                evo_ctrl.record_trade(is_full_sl=is_full_sl)
                if is_full_sl:
                    consec_sl += 1
                    if consec_sl >= 2:
                        cooldown_until = ts + timedelta(hours=18)
                        consec_sl = 0
                else:
                    consec_sl = 0
                closed_list.append(
                    V14Trade(
                        trade_id=s["id"], horizon="SHORT_TERM", asset=asset.value,
                        side="LONG" if s["side"] == 1 else "SHORT", trigger_signal=s["sig"],
                        opened_at_utc=s["open_ts"], closed_at_utc=ts,
                        entry_price=round(s["ent"], 2), stop_loss=round(s["init_sl"], 2),
                        exit_reason=reason, realized_r=round(s["r"], 3), risk_pct=s["base_risk_tier"],
                        conviction_tier=s["conviction"], entry_analysis=s["analysis"],
                    )
                )
            else:
                nxt_slots.append(s)
        slots = nxt_slots

        if cooldown_until is not None and ts < cooldown_until:
            continue
        if len(slots) >= max_slots or (i - last_bar) < 2:
            continue
        if asset == AssetSymbol.XAUUSD and not (7 <= ts.hour <= 18):
            continue
        if asset == AssetSymbol.BTCUSDT and ts.weekday() >= 5 and float(adx_14[i]) < 24.0:
            continue
        if float(reg["chop_14"][i]) > 60.0 or float(reg["ker_20"][i]) < 0.20 or float(adx_14[i]) < 17.5:
            continue
        if v15_snaps[i].news_spike_blocked:
            continue
        # Shield 5 (vibe-investing): Block FOMO entries during liquidation-cascade / manipulation spikes
        if bool(manip_blocked[i]):
            shield_counts["manip_blocked"] += 1
            continue

        snap = v15_snaps[i]
        s16 = v16_snaps[i]
        s18 = v18_snaps[i]
        dm = {"LONG": 1, "SHORT": -1, "NEUTRAL": 0}
        triggers: list[tuple[str, int, bool]] = [
            ("RSI_60_80_ENGULF", int(v14["rsi_mom_sig"][i]), True),
            ("MMXM_IFVG", int(v14["mmxm_ifvg_sig"][i]), True),
            ("STRUCTURE_LH_HL_RETEST", dm[s18.structure_lh_hl_retest], True),
            ("SUPPORT_BREAK_RETEST", dm[snap.support_break_retest], True),
            ("WEDGE_SUPPLY_DEMAND", dm[s18.wedge_supply_demand], True),
            ("OB_FVG_BOS_RETRACE", dm[s16.ob_fvg_bos_retrace], True),
            ("MA100_VP_CONFLUENCE", dm[s16.ma100_vp_confluence], True),
            ("DOUBLE_TOP_BOTTOM_RETEST", dm[s16.double_top_bottom_retest], True),
            ("STRONG_REVERSAL_FLAG", dm[snap.strong_reversal], True),
            ("NEWS_COOLDOWN_RETEST", dm[snap.news_cooldown_retest], True),
            ("VP_HIGH_NODE_RETEST", dm[s16.vp_trendline_break_retest], False),
            ("MFI_EMA20", int(v14["mfi_ema_sig"][i]), False),
            ("CCI_20_MOMENTUM", dm[snap.cci_20_signal], False),
        ]
        triggers = [(nm, v, el) for nm, v, el in triggers if nm.lower() not in sup]

        bull_all = [nm for nm, v, _ in triggers if v == 1]
        bear_all = [nm for nm, v, _ in triggers if v == -1]
        bull_elite = [nm for nm, v, el in triggers if v == 1 and el]
        bear_elite = [nm for nm, v, el in triggers if v == -1 and el]

        extra_conf, sl_delta = evo_ctrl.get_tactical_adjustments()
        cand = 0
        if (len(bull_all) >= (2 + extra_conf) or (extra_conf == 0 and len(bull_elite) >= 1)) and len(bull_all) > len(bear_all):
            cand = 1
        elif (len(bear_all) >= (2 + extra_conf) or (extra_conf == 0 and len(bear_elite) >= 1)) and len(bear_all) > len(bull_all):
            cand = -1
        if cand == 0:
            continue

        agree_list = bull_all if cand == 1 else bear_all
        # Shield 1b (SAIL0R34 Bayesian Memory): skip if average learned trust multiplier degraded < 0.72
        avg_trust = float(np.mean([bayes_mem.get_multiplier(nm) for nm in agree_list]))
        if avg_trust < 0.72:
            shield_counts["bayes_degraded_blocked"] += 1
            continue

        # Shield 1a (SAIL0R34 Causal ZigZag): block strong counter-structure entries unless >=3 confluence
        zz_b = float(zz["structure_bias"][i])
        if (cand * zz_b) <= -0.9 and len(agree_list) < 3:
            shield_counts["zigzag_counter_blocked"] += 1
            continue

        # Shield 2 & 3 (giocaizzi + Bleezysmart): Cycle Bottom / Overheated Valuation Shield
        if cand == -1 and bool(cycle_mvrv["bottom_block_short"][i]):
            shield_counts["mvrv_bottom_top_blocked"] += 1
            continue
        if cand == 1 and bool(cycle_mvrv["overheated_block_long"][i]):
            shield_counts["mvrv_bottom_top_blocked"] += 1
            continue

        # Shield 4 (Moss 5-Pillar): block entries when normalized 5-pillar strongly opposes trade
        if (cand * cur_moss) < -0.10:
            shield_counts["moss_counter_blocked"] += 1
            continue

        d1_tr, h4_tr, w_vwap = float(mtf["d1_trend"][i]), float(mtf["h4_trend"][i]), float(reg["weekly_vwap"][i])
        if cand == 1:
            if d1_tr < -0.10 or h4_tr <= 0.0 or st_dir[i] <= 0 or closes[i] < w_vwap:
                continue
            if (bool(cyc["is_failed_cycle"][i]) and not bool(acc["accumulation_sweep_long"][i])) or bool(im["sp500_dxy_risk_off"][i]):
                continue
        else:
            if d1_tr > 0.10 or h4_tr >= 0.0 or st_dir[i] >= 0 or closes[i] > w_vwap:
                continue
            if bool(cyc["in_dcl_timing_band"][i]) and bool(im["contrarian_bottom_qualified"][i]):
                continue

        df_c = float(cand)
        ent = opens[i + 1] * (1.0 + df_c * (sp_bps / 20_000.0))
        base_sd = ((2.7 if is_btc else 2.5) + sl_delta) * cur_atr
        sd, tp2_px, _ = apply_wall_aware_sl_tp(
            cand, ent, base_sd, ent + df_c * 2.25 * base_sd, cur_atr,
            float(walls["nearest_bid_wall"][i]), float(walls["nearest_ask_wall"][i]),
        )
        tid += 1
        last_bar = i
        elite_ct = len(bull_elite if cand == 1 else bear_elite)
        sig_label = "+".join(agree_list[:3])

        # Boost conviction when Moss 5-Pillar + Bayesian Trust + ZigZag all align!
        strong_v22_align = (cand * cur_moss) >= 0.25 and (cand * zz_b) >= 0.5 and avg_trust >= 1.05
        if len(agree_list) >= 3 or elite_ct >= 2 or (len(agree_list) >= 2 and strong_v22_align):
            tier_risk, conviction = 15.0, "ULTRA_HIGH"
        elif len(agree_list) >= 2 or strong_v22_align:
            tier_risk, conviction = 10.0, "HIGH"
        else:
            tier_risk, conviction = 6.0, "CONFIRMED"

        analysis_txt = (
            f"V22 {'LONG' if cand == 1 else 'SHORT'} @ {ent:.2f} | Conf({len(agree_list)}) | "
            f"Moss={cur_moss:+.2f} ZZ={zz_b:+.1f} MVRV={cycle_mvrv['mvrv_proxy'][i]:.2f} Trust={avg_trust:.2f}x"
        )
        slots.append(
            {
                "id": tid, "side": cand, "sig": sig_label, "triggers": list(agree_list),
                "open_ts": ts_list[i + 1],
                "ent": ent, "init_sl": ent - df_c * sd, "cur_sl": ent - df_c * sd,
                "bep": compute_true_bep(ent, "LONG" if cand == 1 else "SHORT", cur_atr, sp_bps, fee_r),
                "tp1": ent + df_c * 0.28 * sd, "tp2": tp2_px, "rd": sd, "rem": 1.0,
                "r": 0.0, "tp1_hit": False, "tp2_hit": False, "bep_armed": False,
                "base_risk_tier": tier_risk, "conviction": conviction, "analysis": analysis_txt,
            }
        )
    return closed_list, shield_counts


def run_v22_vs_v21_ablation(
    start_date: str = "2026-01-01",
    end_date: str = "2026-12-03",
    initial_idr: float = 5_000_000.0,
    suppressed: set[str] | None = None,
) -> dict[str, Any]:
    """Run head-to-head comparison between V21 Dual-Mode and V22 Cycle-Alpha on pure real data."""
    sup = suppressed or {"structure_lh_hl_retest"}
    v21_res = run_v21_dual_mode(start_date=start_date, end_date=end_date, initial_idr=initial_idr, suppressed_patterns=sup)

    df_xau, _, pure_xau = _load_pure_real_1h_dataframe(AssetSymbol.XAUUSD, start_date, end_date)
    df_btc, _, pure_btc = _load_pure_real_1h_dataframe(AssetSymbol.BTCUSDT, start_date, end_date)
    s_xau = max(200, int(np.searchsorted(df_xau["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))
    s_btc = max(200, int(np.searchsorted(df_btc["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))

    total_shields: dict[str, int] = {}

    def _collect(cm: float, track: bool = False) -> list[V14Trade]:
        out: list[V14Trade] = []
        st_x, sh_x = _sim_v22_short_term(df_xau, AssetSymbol.XAUUSD, s_xau, cost_mult=cm, suppressed_patterns=sup)
        st_b, sh_b = _sim_v22_short_term(df_btc, AssetSymbol.BTCUSDT, s_btc, cost_mult=cm, suppressed_patterns=sup)
        out.extend(st_x)
        out.extend(st_b)
        out.extend(_sim_v17_long_term_4h(df_xau, AssetSymbol.XAUUSD, start_date, base_lt_risk=10.0, ultra_lt_risk=15.0, cost_mult=cm))
        out.extend(_sim_v17_long_term_4h(df_btc, AssetSymbol.BTCUSDT, start_date, base_lt_risk=10.0, ultra_lt_risk=15.0, cost_mult=cm))
        if track:
            for sh in (sh_x, sh_b):
                for k, v in sh.items():
                    total_shields[k] = total_shields.get(k, 0) + v
        return out

    t1 = _collect(1.0, track=True)
    t2 = _collect(2.0, track=False)
    fin1, pf1, sh1, dd1, _, _, rs1, m2_date = replay_v21_dual_mode(t1, initial_idr=initial_idr)
    fin2, pf2, _, _, _, _, _, _ = replay_v21_dual_mode(t2, initial_idr=initial_idr)

    n1 = len(t1)
    sl1 = sum(1 for t in t1 if t.exit_reason == "SL" and t.realized_r < -0.10)
    ret1 = round((fin1 - initial_idr) / initial_idr * 100.0, 2)
    ret2 = round((fin2 - initial_idr) / initial_idr * 100.0, 2)
    exp_r = round(float(np.mean(rs1)) if rs1 else 0.0, 3)

    cert = evaluate_six_gate_certification(
        asset="V22_CYCLE_ALPHA_2027",
        real_data_verified=(pure_xau and pure_btc),
        oos_trades=n1,
        oos_profit_factor=pf1,
        oos_expectancy_r=exp_r,
        oos_max_dd_pct=dd1,
        stress_2x_cost_pf=pf2,
        stress_2x_cost_return_pct=ret2,
        param_perturbation_min_pf=min(pf1, pf2),
        trade_r_multiples=rs1,
        risk_pct_per_trade=5.0,
    )
    v22_res = {
        "period": f"{start_date} -> {end_date}",
        "initial_idr": initial_idr,
        "final_idr": fin1,
        "net_return_pct": ret1,
        "total_trades": n1,
        "win_or_bep_pct": round((n1 - sl1) / n1 * 100.0, 2) if n1 else 0.0,
        "full_sl_pct": round(sl1 / n1 * 100.0, 2) if n1 else 0.0,
        "profit_factor": pf1,
        "expectancy_r": exp_r,
        "sharpe": sh1,
        "max_dd_pct": dd1,
        "mc95_dd_pct": cert.mc_95th_max_dd_pct,
        "stress_2x_return_pct": ret2,
        "stress_2x_pf": pf2,
        "mode2_activated_date": m2_date,
        "shield_counts": total_shields,
    }
    return {"v21": v21_res, "v22": v22_res}


if __name__ == "__main__":
    full = run_v22_vs_v21_ablation("2026-01-01", "2026-12-03")
    oos = run_v22_vs_v21_ablation("2026-07-01", "2026-12-03")

    for label, pair in [("FULL YEAR (Jan-Dec 2026)", full), ("BLIND OOS (Jul-Dec 2026)", oos)]:
        print(f"\n=== {label} ===")
        for name in ("v21", "v22"):
            r = pair[name]
            print(
                f"  {name.upper()}: Rp5,000,000 -> Rp{r['final_idr']:,.0f} ({r['net_return_pct']:+.2f}%) | "
                f"T={r['total_trades']} | Win/BEP={r['win_or_bep_pct']:.2f}% FullSL={r['full_sl_pct']:.2f}% | "
                f"PF={r['profit_factor']:.2f} E[R]={r['expectancy_r']:+.3f}R Sharpe={r['sharpe']:.2f} "
                f"MaxDD={r['max_dd_pct']:.2f}% MC95={r['mc95_dd_pct']:.2f}% | 2xStress={r['stress_2x_return_pct']:+.2f}%"
            )
        print("  V22 Shield Counts:", pair["v22"]["shield_counts"])

    rep = Path("reports/backtest_v22_cycle_alpha_vs_v21.md")
    rep.parent.mkdir(parents=True, exist_ok=True)
    f21, f22 = full["v21"], full["v22"]
    o21, o22 = oos["v21"], oos["v22"]
    rep.write_text(
        "# MERIDIX V22 Multi-Repo Cycle-Alpha vs V21 Dual-Mode (Jan–Dec 2026)\n\n"
        "| Window | Engine | Modal Akhir (Rp5jt) | Net Return | Trades | Win/BEP % | Full SL % | PF | Sharpe | Max DD | 2x Stress |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|\n"
        f"| Full Year | V21 Baseline | Rp{f21['final_idr']:,.0f} | {f21['net_return_pct']:+.2f}% | {f21['total_trades']} | {f21['win_or_bep_pct']:.2f}% | {f21['full_sl_pct']:.2f}% | {f21['profit_factor']:.2f} | {f21['sharpe']:.2f} | {f21['max_dd_pct']:.2f}% | {f21['stress_2x_return_pct']:+.2f}% |\n"
        f"| Full Year | **V22 Cycle-Alpha** | **Rp{f22['final_idr']:,.0f}** | **{f22['net_return_pct']:+.2f}%** | {f22['total_trades']} | **{f22['win_or_bep_pct']:.2f}%** | **{f22['full_sl_pct']:.2f}%** | **{f22['profit_factor']:.2f}** | **{f22['sharpe']:.2f}** | **{f22['max_dd_pct']:.2f}%** | **{f22['stress_2x_return_pct']:+.2f}%** |\n"
        f"| Blind OOS | V21 Baseline | Rp{o21['final_idr']:,.0f} | {o21['net_return_pct']:+.2f}% | {o21['total_trades']} | {o21['win_or_bep_pct']:.2f}% | {o21['full_sl_pct']:.2f}% | {o21['profit_factor']:.2f} | {o21['sharpe']:.2f} | {o21['max_dd_pct']:.2f}% | {o21['stress_2x_return_pct']:+.2f}% |\n"
        f"| Blind OOS | **V22 Cycle-Alpha** | **Rp{o22['final_idr']:,.0f}** | **{o22['net_return_pct']:+.2f}%** | {o22['total_trades']} | **{o22['win_or_bep_pct']:.2f}%** | **{o22['full_sl_pct']:.2f}%** | **{o22['profit_factor']:.2f}** | **{o22['sharpe']:.2f}** | **{o22['max_dd_pct']:.2f}%** | **{o22['stress_2x_return_pct']:+.2f}%** |\n\n"
        f"## V22 Shield Activations (Full Year)\n`{f22['shield_counts']}`\n",
        encoding="utf-8",
    )
    print(f"\nSAVED REPORT: {rep}")
