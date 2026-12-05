"""BTC-Only Multi-Timeframe Backtest ($250 USD | Jan 1 – Dec 5, 2026 | 1D to 5m + LT/ST Stacking).

Uses 100% pure real BTC/USDT data:
- `data/parquet/btc_usdt_5m_2026.csv.gz` (Dec 1, 2025 – Dec 5, 2026 19:40 UTC, 0 gaps)
- `data/parquet/btc_usdt_1h.csv.gz` (2025 warmup for 1H/4H/1D macro indicators)

Evaluates:
1. Single-Timeframe Performance across 6 TFs: 1D, 4H, 1H, 30m, 15m, 5m (1m excluded)
   - Both Fixed 5% Risk and V22 Dynamic Dual-Mode Compounding (5%-14% -> 5%-18% after 3x = $750)
   - Both 1x Real Hyperliquid Friction (0.045% taker + 0.05% builder = 0.095% total + spread + 8h funding)
     and 2x Cost Stress Test
2. Long-Term + Short-Term Multi-TF Stacking Combinations (Double / Triple+ Confirmed Entries):
   - 4H + 1H (MERIDIX V22 Core Dual-Horizon)
   - 1D + 4H + 1H (Macro + Swing + Core Triple-Stack)
   - 4H + 1H + 30m (Swing + Core + 30m Stack)
   - 4H + 1H + 15m (Swing + Core + 15m Stack)
   - 4H + 1H + 15m + 5m (Full 4-Layer Stack)
   - 1D + 4H + 1H + 30m + 15m (5-Layer Stack)
   - Confirmed Pyramid Mode (HTF-Active Double/Multi-Entry: allows extra stacked ST entries when LT is open/in-profit)
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.core.schemas import AssetSymbol
from src.execution.position_manager import compute_true_bep
from src.ingestion.large_orderbook_walls import apply_wall_aware_sl_tp, compute_causal_hvn_walls
from src.portfolio.v14_multi_horizon import V14Trade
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
from src.quant.indicators import atr, ema
from src.quant.indicators_v14 import compute_v14_indicator_signals
from src.quant.indicators_v15 import evaluate_v15_series
from src.quant.indicators_v16 import evaluate_v16_series
from src.quant.indicators_v18 import evaluate_v18_series
from src.quant.intermarket_v12 import project_intermarket_v12_to_ltf
from src.quant.levels import adx
from src.quant.regime import chandelier_exit
from src.quant.regime_v10 import compute_regime_v10_arrays
from src.quant.smc_ict_volume import compute_mtf_htf_alignment

INITIAL_USD = 250.0
START_DATE = "2026-01-01"
END_DATE = "2026-12-06"
SUPPRESSED = {"structure_lh_hl_retest"}

# Hyperliquid Perps realistic friction (Taker 0.045% + Builder 0.05% = 0.095% per side, 1.0 bps spread)
HL_SPREAD_BPS = 1.0
HL_FEE_RATE = 0.00095


def load_btc_timeframes() -> dict[str, pd.DataFrame]:
    df5 = pd.read_csv("data/parquet/btc_usdt_5m_2026.csv.gz")
    df5["timestamp_utc"] = pd.to_datetime(df5["timestamp_utc"], utc=True, format="ISO8601")
    df5 = df5.sort_values("timestamp_utc").drop_duplicates(subset=["timestamp_utc"]).reset_index(drop=True)

    df1h_hist = pd.read_csv("data/parquet/btc_usdt_1h.csv.gz")
    df1h_hist["timestamp_utc"] = pd.to_datetime(df1h_hist["timestamp_utc"], utc=True, format="ISO8601")
    df1h_hist = df1h_hist[df1h_hist["timestamp_utc"] >= "2025-01-01"].copy()

    def _resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
        w = df.set_index("timestamp_utc")
        rs = (
            w.resample(rule, label="left", closed="left")
            .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
            .dropna(subset=["open", "close"])
            .reset_index()
        )
        return rs

    # Stitch 2025 1H warmup with 2026 exact 5m-derived 1H so 1H/4H/1D have full 2025 history up to Dec 5, 2026
    df1h_2026 = _resample(df5, "1h")
    df1h_pre = df1h_hist[df1h_hist["timestamp_utc"] < df1h_2026["timestamp_utc"].iloc[0]][
        ["timestamp_utc", "open", "high", "low", "close", "volume"]
    ]
    df1h_full = pd.concat([df1h_pre, df1h_2026], ignore_index=True).sort_values("timestamp_utc").reset_index(drop=True)

    return {
        "1D": _resample(df1h_full, "1D"),
        "4H": _resample(df1h_full, "4h"),
        "1H": df1h_full,
        "30m": _resample(df5, "30min"),
        "15m": _resample(df5, "15min"),
        "5m": df5[["timestamp_utc", "open", "high", "low", "close", "volume"]].copy(),
    }


def _compute_htf_bias_for_tf(df: pd.DataFrame, df_1d: pd.DataFrame, df_4h: pd.DataFrame, tf: str) -> tuple[np.ndarray, np.ndarray]:
    """Return strictly causal (d1_trend, h4_trend) aligned onto df timestamps (zero look-ahead)."""
    if tf in {"1H", "30m", "15m", "5m"}:
        # Compute D1 and 4H trends from full 2025-2026 1D/4H bars, shifted +1 bar, merge_asof backward
        def _trend_series(htf: pd.DataFrame, col_name: str) -> pd.DataFrame:
            c = htf["close"].to_numpy(dtype=np.float64)
            e20 = ema(c, 20)
            e50 = ema(c, 50)
            tr = np.where(c > e20, 0.5, -0.5) + np.where(e20 > e50, 0.5, -0.5)
            out = pd.DataFrame({"timestamp_utc": htf["timestamp_utc"], col_name: tr})
            out[col_name] = out[col_name].shift(1).fillna(0.0)
            return out

        d1_s = _trend_series(df_1d, "d1_tr")
        h4_s = _trend_series(df_4h, "h4_tr")
        base = pd.DataFrame({"timestamp_utc": df["timestamp_utc"]})
        m1 = pd.merge_asof(base, d1_s, on="timestamp_utc", direction="backward")
        m2 = pd.merge_asof(base, h4_s, on="timestamp_utc", direction="backward")
        return m1["d1_tr"].fillna(0.0).to_numpy(dtype=np.float64), m2["h4_tr"].fillna(0.0).to_numpy(dtype=np.float64)

    if tf == "4H":
        # 4H uses causal 1D trend + its own EMA20/50
        c1d = df_1d["close"].to_numpy(dtype=np.float64)
        e20d, e50d = ema(c1d, 20), ema(c1d, 50)
        tr_d = np.where(c1d > e20d, 0.5, -0.5) + np.where(e20d > e50d, 0.5, -0.5)
        d1_s = pd.DataFrame({"timestamp_utc": df_1d["timestamp_utc"], "d1_tr": pd.Series(tr_d).shift(1).fillna(0.0)})
        m1 = pd.merge_asof(pd.DataFrame({"timestamp_utc": df["timestamp_utc"]}), d1_s, on="timestamp_utc", direction="backward")
        c4 = df["close"].to_numpy(dtype=np.float64)
        e20_4, e50_4 = ema(c4, 20), ema(c4, 50)
        h4_tr = np.where(c4 > e20_4, 0.5, -0.5) + np.where(e20_4 > e50_4, 0.5, -0.5)
        return m1["d1_tr"].fillna(0.0).to_numpy(dtype=np.float64), h4_tr

    # 1D uses weekly trend + 1D EMA20/50
    w = df_1d.set_index("timestamp_utc").resample("1W", label="left", closed="left").agg({"close": "last"}).dropna().reset_index()
    cw = w["close"].to_numpy(dtype=np.float64)
    e10w, e25w = ema(cw, 10), ema(cw, 25)
    tr_w = np.where(cw > e10w, 0.5, -0.5) + np.where(e10w > e25w, 0.5, -0.5)
    w_s = pd.DataFrame({"timestamp_utc": w["timestamp_utc"], "w_tr": pd.Series(tr_w).shift(1).fillna(0.0)})
    mw = pd.merge_asof(pd.DataFrame({"timestamp_utc": df["timestamp_utc"]}), w_s, on="timestamp_utc", direction="backward")
    c1 = df["close"].to_numpy(dtype=np.float64)
    e20_1, e50_1 = ema(c1, 20), ema(c1, 50)
    d1_tr = np.where(c1 > e20_1, 0.5, -0.5) + np.where(e20_1 > e50_1, 0.5, -0.5)
    return mw["w_tr"].fillna(0.0).to_numpy(dtype=np.float64), d1_tr


def simulate_btc_tf(
    df: pd.DataFrame,
    df_1d: pd.DataFrame,
    df_4h: pd.DataFrame,
    tf: str,
    *,
    max_slots: int = 3,
    cost_mult: float = 1.0,
) -> list[V14Trade]:
    """Causal V22 Cycle-Alpha backtest on a single BTC timeframe (1D, 4H, 1H, 30m, 15m, or 5m)."""
    n = len(df)
    start_ts = pd.Timestamp(START_DATE, tz="UTC")
    start_idx = max(200, int(np.searchsorted(df["timestamp_utc"], start_ts)))
    if start_idx >= n - 2:
        return []

    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    volumes = df["volume"].to_numpy(dtype=np.float64)
    ts_list = [t.to_pydatetime() if isinstance(t, pd.Timestamp) else t for t in df["timestamp_utc"].tolist()]

    v14 = compute_v14_indicator_signals(df)
    reg = compute_regime_v10_arrays(df)
    walls = compute_causal_hvn_walls(df)
    d1_arr, h4_arr = _compute_htf_bias_for_tf(df, df_1d, df_4h, tf)

    atr_14 = atr(highs, lows, closes, 14)
    adx_14 = adx(highs, lows, closes, 14)
    ce_l, ce_s = chandelier_exit(highs, lows, closes, 22, 2.8)
    st_line, st_dir = v14["st_line"], v14["st_dir"]
    v15_snaps = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_14)
    v16_snaps = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_14)
    v18_snaps = evaluate_v18_series(opens, highs, lows, closes, atr_14)

    # Timeframe-calibrated parameters
    tf_cfg = {
        "1D":  {"zz_min": 3.0, "sl_mult": 2.2, "min_gap": 1, "cd_hrs": 72, "adx_min": 16.0, "chop_max": 62.0, "horizon": "LT_1D", "funding_bars": 1},
        "4H":  {"zz_min": 2.0, "sl_mult": 2.5, "min_gap": 1, "cd_hrs": 36, "adx_min": 17.0, "chop_max": 60.0, "horizon": "LT_4H", "funding_bars": 2},
        "1H":  {"zz_min": 1.4, "sl_mult": 2.7, "min_gap": 2, "cd_hrs": 18, "adx_min": 17.5, "chop_max": 60.0, "horizon": "ST_1H", "funding_bars": 8},
        "30m": {"zz_min": 1.0, "sl_mult": 2.8, "min_gap": 3, "cd_hrs": 12, "adx_min": 18.5, "chop_max": 58.0, "horizon": "ST_30M", "funding_bars": 16},
        "15m": {"zz_min": 0.7, "sl_mult": 3.0, "min_gap": 4, "cd_hrs": 8,  "adx_min": 19.5, "chop_max": 57.0, "horizon": "ST_15M", "funding_bars": 32},
        "5m":  {"zz_min": 0.4, "sl_mult": 3.2, "min_gap": 6, "cd_hrs": 4,  "adx_min": 21.0, "chop_max": 55.0, "horizon": "ST_5M",  "funding_bars": 96},
    }[tf]

    zz = compute_causal_zigzag_structure(highs, lows, closes, atr_14, min_move_pct=tf_cfg["zz_min"])
    cycle_mvrv = compute_halving_cycle_and_mvrv_proxy(ts_list, closes, is_btc=True)
    moss_sig = compute_moss_five_pillar_signal(opens, highs, lows, closes, volumes, atr_14)
    manip_blocked = detect_perp_manipulation_spike(opens, highs, lows, closes, volumes, atr_14)

    bayes_mem = BayesianSourceMemory(prior_strength=10.0)
    evo_ctrl = WeeklyEvolutionController(window_size=12)

    sp_bps = HL_SPREAD_BPS * cost_mult
    fee_r = HL_FEE_RATE * cost_mult

    slots: list[dict[str, Any]] = []
    closed_list: list[V14Trade] = []
    tid = 0
    last_bar = -100
    consec_sl = 0
    cooldown_until: datetime | None = None

    for i in range(start_idx, n - 1):
        ts = ts_list[i]
        cur_atr = max(float(atr_14[i]), closes[i] * 0.0005)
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

                # Moss Reverse-Signal Pre-SL Tightening
                if not s["bep_armed"] and s["rem"] > 1e-6 and (df_s * cur_moss) <= -0.45:
                    cur_unreal_r = df_s * (closes[i] - s["ent"]) / s["rd"]
                    if cur_unreal_r < -0.25:
                        px = closes[i] * (1.0 - df_s * (sp_bps / 20_000.0))
                        s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                        s["rem"] = 0.0
                        closed = True
                        reason = "MOSS_REVERSE_CUT"

                # 8-hour BTC Perp funding rate (~0.005% per 8h)
                if not closed and s["rem"] > 1e-6:
                    if tf == "1D":
                        s["r"] -= (closes[i] * 0.00015 * cost_mult / s["rd"]) * s["rem"]
                    elif ts.minute == 0 and ts.hour in {0, 8, 16}:
                        s["r"] -= (closes[i] * 0.00005 * cost_mult / s["rd"]) * s["rem"]

                if not closed and s["tp2_hit"]:
                    tr = float(ce_l[i] if s["side"] == 1 else ce_s[i])
                    if (s["side"] == 1 and tr < closes[i] and tr > s["cur_sl"]) or (s["side"] == -1 and tr > closes[i] and tr < s["cur_sl"]):
                        s["cur_sl"] = tr

            if closed:
                is_full_sl = reason == "SL" and s["r"] < -0.10
                bayes_mem.record_outcome(s["triggers"], won_or_bep=not is_full_sl and s["r"] >= -0.05)
                evo_ctrl.record_trade(is_full_sl=is_full_sl)
                if is_full_sl:
                    consec_sl += 1
                    if consec_sl >= 2:
                        cooldown_until = ts + timedelta(hours=tf_cfg["cd_hrs"])
                        consec_sl = 0
                else:
                    consec_sl = 0
                closed_list.append(
                    V14Trade(
                        trade_id=s["id"],
                        horizon=tf_cfg["horizon"],
                        asset="BTC/USDT",
                        side="LONG" if s["side"] == 1 else "SHORT",
                        trigger_signal=s["sig"],
                        opened_at_utc=s["open_ts"],
                        closed_at_utc=ts,
                        entry_price=round(s["ent"], 2),
                        stop_loss=round(s["init_sl"], 2),
                        exit_reason=reason,
                        realized_r=round(s["r"], 3),
                        risk_pct=s["base_risk_tier"],
                        conviction_tier=s["conviction"],
                        entry_analysis=f"{tf} {s['sig']}",
                    )
                )
            else:
                nxt_slots.append(s)
        slots = nxt_slots

        if cooldown_until is not None and ts < cooldown_until:
            continue
        if len(slots) >= max_slots or (i - last_bar) < tf_cfg["min_gap"]:
            continue
        if tf in {"1H", "30m", "15m", "5m"} and ts.weekday() >= 5 and float(adx_14[i]) < 24.0:
            continue
        if float(reg["chop_14"][i]) > tf_cfg["chop_max"] or float(reg["ker_20"][i]) < 0.20 or float(adx_14[i]) < tf_cfg["adx_min"]:
            continue
        if v15_snaps[i].news_spike_blocked or bool(manip_blocked[i]):
            continue

        snap = v15_snaps[i]
        s16 = v16_snaps[i]
        s18 = v18_snaps[i]
        dm = {"LONG": 1, "SHORT": -1, "NEUTRAL": 0}
        triggers: list[tuple[str, int, bool]] = [
            ("RSI_60_80_ENGULF", int(v14["rsi_mom_sig"][i]), True),
            ("MMXM_IFVG", int(v14["mmxm_ifvg_sig"][i]), True),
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
        bull_all = [nm for nm, v, _ in triggers if v == 1]
        bear_all = [nm for nm, v, _ in triggers if v == -1]
        bull_elite = [nm for nm, v, el in triggers if v == 1 and el]
        bear_elite = [nm for nm, v, el in triggers if v == -1 and el]

        extra_conf, sl_delta = evo_ctrl.get_tactical_adjustments()
        # Tighter confluence on lower TFs (15m/5m require >= 2 triggers to filter noise)
        min_req = 2 if tf in {"15m", "5m"} else 1
        cand = 0
        if (len(bull_all) >= (max(2, min_req) + extra_conf) or (min_req == 1 and extra_conf == 0 and len(bull_elite) >= 1)) and len(bull_all) > len(bear_all):
            cand = 1
        elif (len(bear_all) >= (max(2, min_req) + extra_conf) or (min_req == 1 and extra_conf == 0 and len(bear_elite) >= 1)) and len(bear_all) > len(bull_all):
            cand = -1
        if cand == 0:
            continue

        agree_list = bull_all if cand == 1 else bear_all
        avg_trust = float(np.mean([bayes_mem.get_multiplier(nm) for nm in agree_list]))
        if avg_trust < 0.72:
            continue

        zz_b = float(zz["structure_bias"][i])
        if (cand * zz_b) <= -0.9 and len(agree_list) < 3:
            continue
        if cand == -1 and bool(cycle_mvrv["bottom_block_short"][i]):
            continue
        if cand == 1 and bool(cycle_mvrv["overheated_block_long"][i]):
            continue
        if (cand * cur_moss) < -0.10:
            continue

        d1_tr, h4_tr, w_vwap = float(d1_arr[i]), float(h4_arr[i]), float(reg["weekly_vwap"][i])
        if cand == 1:
            if d1_tr < -0.10 or h4_tr <= 0.0 or st_dir[i] <= 0 or closes[i] < w_vwap:
                continue
        else:
            if d1_tr > 0.10 or h4_tr >= 0.0 or st_dir[i] >= 0 or closes[i] > w_vwap:
                continue

        df_c = float(cand)
        ent = opens[i + 1] * (1.0 + df_c * (sp_bps / 20_000.0))
        base_sd = (tf_cfg["sl_mult"] + sl_delta) * cur_atr
        sd, tp2_px, _ = apply_wall_aware_sl_tp(
            cand, ent, base_sd, ent + df_c * 2.25 * base_sd, cur_atr,
            float(walls["nearest_bid_wall"][i]), float(walls["nearest_ask_wall"][i]),
        )
        if sd <= 1e-6:
            continue

        tid += 1
        last_bar = i
        elite_ct = len(bull_elite if cand == 1 else bear_elite)
        strong_v22 = (cand * cur_moss) >= 0.25 and (cand * zz_b) >= 0.5 and avg_trust >= 1.05
        if len(agree_list) >= 3 or elite_ct >= 2 or (len(agree_list) >= 2 and strong_v22):
            tier_risk, conviction = 12.0, "ULTRA_HIGH"
        elif len(agree_list) >= 2 or strong_v22:
            tier_risk, conviction = 8.0, "HIGH"
        else:
            tier_risk, conviction = 5.0, "CONFIRMED"

        slots.append(
            {
                "id": tid,
                "side": cand,
                "sig": "+".join(agree_list[:3]),
                "triggers": list(agree_list),
                "open_ts": ts_list[i + 1],
                "ent": ent,
                "init_sl": ent - df_c * sd,
                "cur_sl": ent - df_c * sd,
                "bep": compute_true_bep(ent, "LONG" if cand == 1 else "SHORT", cur_atr, sp_bps, fee_r),
                "tp1": ent + df_c * 0.28 * sd,
                "tp2": tp2_px,
                "rd": sd,
                "rem": 1.0,
                "r": -(ent * fee_r / sd),
                "tp1_hit": False,
                "tp2_hit": False,
                "bep_armed": False,
                "base_risk_tier": tier_risk,
                "conviction": conviction,
            }
        )

    return closed_list


def replay_usd(
    trades: list[V14Trade],
    *,
    initial_usd: float = INITIAL_USD,
    mode: str = "FIXED_5",
    max_concurrent_cap: int | None = None,
) -> dict[str, Any]:
    """Replay trades chronologically on $250 account with concurrency tracking & risk control."""
    ordered = sorted(trades, key=lambda t: t.opened_at_utc)

    # Optional concurrency cap (e.g., max simultaneous open positions across all stacked TFs)
    if max_concurrent_cap is not None:
        accepted: list[V14Trade] = []
        active: list[V14Trade] = []
        for t in ordered:
            active = [a for a in active if a.closed_at_utc > t.opened_at_utc]
            if len(active) < max_concurrent_cap:
                accepted.append(t)
                active.append(t)
        ordered = accepted

    # Compute peak concurrent open positions & stacked (double/triple+) trade counts
    events: list[tuple[datetime, int]] = []
    for t in ordered:
        events.append((t.opened_at_utc, 1))
        events.append((t.closed_at_utc, -1))
    events.sort(key=lambda x: (x[0], x[1]))
    cur_open = 0
    max_conc = 0
    for _, delta in events:
        cur_open += delta
        if cur_open > max_conc:
            max_conc = cur_open

    # Count how many trades were opened while >=1 same-direction trade was already active (stacked entries!)
    stacked_same_dir = 0
    for idx, t in enumerate(ordered):
        for prev in ordered[:idx]:
            if prev.closed_at_utc > t.opened_at_utc and prev.side == t.side:
                stacked_same_dir += 1
                break

    # Replay PnL in close-time order
    by_close = sorted(ordered, key=lambda t: t.closed_at_utc)
    bal = initial_usd
    peak = initial_usd
    max_dd = 0.0
    mode2_threshold = initial_usd * 3.0  # $750 (same 3x ratio as Rp5jt -> Rp15jt)
    mode2_date: str | None = None

    rs: list[float] = []
    pnls: list[float] = []
    daily_eq: dict[str, float] = {}
    monthly: dict[str, dict[str, Any]] = {}

    for t in by_close:
        cur_dd = ((peak - bal) / peak * 100.0) if peak > 0 else 0.0
        if mode == "FIXED_5":
            eff_risk = 5.0 if cur_dd < 15.0 else 2.5
        elif mode == "FIXED_3":
            eff_risk = 3.0 if cur_dd < 15.0 else 1.5
        else:
            # V22 Dynamic Dual-Mode (same ratio as V22 Rp5jt -> Rp15jt)
            in_m2 = bal >= mode2_threshold or mode2_date is not None
            if cur_dd >= 12.0:
                eff_risk = 5.0
            elif in_m2:
                mult = 1.15 if cur_dd < 5.0 else 0.75
                eff_risk = min(max(t.risk_pct * mult, 5.0), 16.0)
            else:
                mult = 1.00 if cur_dd < 5.0 else 0.70
                eff_risk = min(max(t.risk_pct * mult, 5.0), 12.0)

        pnl = bal * (eff_risk / 100.0) * t.realized_r
        bal = max(bal + pnl, 0.5)
        if mode2_date is None and bal >= mode2_threshold:
            mode2_date = t.closed_at_utc.strftime("%Y-%m-%d")
        peak = max(peak, bal)
        max_dd = max(max_dd, (peak - bal) / peak * 100.0)

        rs.append(t.realized_r)
        pnls.append(pnl)
        daily_eq[t.closed_at_utc.strftime("%Y-%m-%d")] = bal

        mk = t.closed_at_utc.strftime("%Y-%m")
        m = monthly.setdefault(mk, {"start": bal - pnl, "end": bal, "trades": 0, "sl": 0, "pnl": 0.0})
        m["end"] = bal
        m["trades"] += 1
        m["pnl"] += pnl
        if t.exit_reason == "SL" and t.realized_r < -0.10:
            m["sl"] += 1

    n = len(by_close)
    sl_ct = sum(1 for t in by_close if t.exit_reason == "SL" and t.realized_r < -0.10)
    gross_win = sum(p for p in pnls if p > 0)
    gross_loss = abs(sum(p for p in pnls if p < 0))
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
    exp_r = round(float(np.mean(rs)), 3) if rs else 0.0

    # Daily Sharpe
    eq_vals = list(daily_eq.values())
    if len(eq_vals) >= 5:
        rets = np.diff(eq_vals) / np.maximum(eq_vals[:-1], 1e-6)
        sharpe = round(float(np.mean(rets) / max(np.std(rets), 1e-9) * math.sqrt(365)), 2)
    else:
        sharpe = 0.0

    for mk, m in monthly.items():
        m["ret_pct"] = round((m["end"] - m["start"]) / max(m["start"], 1e-6) * 100.0, 2)
        m["wr_bep_pct"] = round((m["trades"] - m["sl"]) / m["trades"] * 100.0, 1) if m["trades"] else 0.0

    return {
        "initial_usd": initial_usd,
        "final_usd": round(bal, 2),
        "net_return_pct": round((bal - initial_usd) / initial_usd * 100.0, 2),
        "trades": n,
        "win_bep_pct": round((n - sl_ct) / n * 100.0, 2) if n else 0.0,
        "full_sl_pct": round(sl_ct / n * 100.0, 2) if n else 0.0,
        "pf": pf,
        "exp_r": exp_r,
        "sharpe": sharpe,
        "max_dd_pct": round(max_dd, 2),
        "max_concurrent": max_conc,
        "stacked_same_dir": stacked_same_dir,
        "mode2_date": mode2_date,
        "monthly": monthly,
    }


def filter_htf_confirmed_stack(lt_trades: list[V14Trade], st_trades: list[V14Trade]) -> list[V14Trade]:
    """Double/Multi-Entry Confirmation Mode:
    Keep ALL LT trades, plus ONLY ST trades that either:
    - Confirm in the EXACT SAME direction while an LT trade is actively open (Double/Triple Entry Stack!), OR
    - Fire when no opposing LT trade is open.
    """
    out = list(lt_trades)
    for st in st_trades:
        opposing = any(
            lt.opened_at_utc <= st.opened_at_utc < lt.closed_at_utc and lt.side != st.side
            for lt in lt_trades
        )
        if opposing:
            continue
        out.append(st)
    return out


def filter_strict_pyramid_only(lt_trades: list[V14Trade], st_trades: list[V14Trade]) -> list[V14Trade]:
    """Strict Double-Entry Pyramid: Keep ALL LT trades, plus ST trades ONLY when an LT trade is ALREADY open in the same direction."""
    out = list(lt_trades)
    for st in st_trades:
        aligned_active = any(
            lt.opened_at_utc <= st.opened_at_utc < lt.closed_at_utc and lt.side == st.side
            for lt in lt_trades
        )
        if aligned_active:
            out.append(st)
    return out


def main() -> None:
    tfs_data = load_btc_timeframes()
    df_1d = tfs_data["1D"]
    df_4h = tfs_data["4H"]

    tf_order = ["1D", "4H", "1H", "30m", "15m", "5m"]
    trades_1x: dict[str, list[V14Trade]] = {}
    trades_2x: dict[str, list[V14Trade]] = {}

    print("=== RUNNING SINGLE-TIMEFRAME BACKTESTS (BTC/USDT | $250 | Jan 1 - Dec 5, 2026) ===")
    single_results: dict[str, dict[str, Any]] = {}
    for tf in tf_order:
        df = tfs_data[tf]
        t1 = simulate_btc_tf(df, df_1d, df_4h, tf, max_slots=3, cost_mult=1.0)
        t2 = simulate_btc_tf(df, df_1d, df_4h, tf, max_slots=3, cost_mult=2.0)
        trades_1x[tf] = t1
        trades_2x[tf] = t2

        r_fix = replay_usd(t1, mode="FIXED_5")
        r_dyn = replay_usd(t1, mode="V22_DYNAMIC")
        r_2x = replay_usd(t2, mode="FIXED_5")
        single_results[tf] = {"fixed_5": r_fix, "v22_dynamic": r_dyn, "stress_2x_fixed_5": r_2x}
        print(
            f"[{tf:>3}] T={r_fix['trades']:>4} | WR/BEP={r_fix['win_bep_pct']:>5.1f}% SL={r_fix['full_sl_pct']:>4.1f}% | "
            f"Fixed5%: ${r_fix['final_usd']:>9,.2f} ({r_fix['net_return_pct']:>+8.1f}%) PF={r_fix['pf']:>4.2f} DD={r_fix['max_dd_pct']:>5.1f}% | "
            f"DynV22: ${r_dyn['final_usd']:>10,.2f} ({r_dyn['net_return_pct']:>+9.1f}%) DD={r_dyn['max_dd_pct']:>5.1f}% | "
            f"2xStress: ${r_2x['final_usd']:>8,.2f} (PF={r_2x['pf']:.2f})"
        )

    print("\n=== RUNNING LONG-TERM + SHORT-TERM MULTI-TF STACKING COMBINATIONS ($250) ===")
    combos_spec: list[tuple[str, list[V14Trade], list[V14Trade], int]] = [
        ("4H + 1H (V22 Core Dual)", trades_1x["4H"] + trades_1x["1H"], trades_2x["4H"] + trades_2x["1H"], 6),
        ("1D + 4H + 1H (Macro Triple)", trades_1x["1D"] + trades_1x["4H"] + trades_1x["1H"], trades_2x["1D"] + trades_2x["4H"] + trades_2x["1H"], 7),
        ("4H + 1H + 30m (Swing+Intraday)", trades_1x["4H"] + trades_1x["1H"] + trades_1x["30m"], trades_2x["4H"] + trades_2x["1H"] + trades_2x["30m"], 7),
        ("4H + 1H + 15m (Swing+Fast)", trades_1x["4H"] + trades_1x["1H"] + trades_1x["15m"], trades_2x["4H"] + trades_2x["1H"] + trades_2x["15m"], 8),
        ("4H + 1H + 15m + 5m (4-Layer)", trades_1x["4H"] + trades_1x["1H"] + trades_1x["15m"] + trades_1x["5m"], trades_2x["4H"] + trades_2x["1H"] + trades_2x["15m"] + trades_2x["5m"], 10),
        ("1D + 4H + 1H + 30m + 15m (5-Layer)", trades_1x["1D"] + trades_1x["4H"] + trades_1x["1H"] + trades_1x["30m"] + trades_1x["15m"], trades_2x["1D"] + trades_2x["4H"] + trades_2x["1H"] + trades_2x["30m"] + trades_2x["15m"], 10),
        ("Strict Pyramid: (1D+4H) + Confirmed 1H/30m", filter_strict_pyramid_only(trades_1x["1D"] + trades_1x["4H"], trades_1x["1H"] + trades_1x["30m"]), filter_strict_pyramid_only(trades_2x["1D"] + trades_2x["4H"], trades_2x["1H"] + trades_2x["30m"]), 6),
        ("Aligned Stack: (1D+4H) + Non-Opposing 1H/30m/15m", filter_htf_confirmed_stack(trades_1x["1D"] + trades_1x["4H"], trades_1x["1H"] + trades_1x["30m"] + trades_1x["15m"]), filter_htf_confirmed_stack(trades_2x["1D"] + trades_2x["4H"], trades_2x["1H"] + trades_2x["30m"] + trades_2x["15m"]), 8),
    ]

    combo_results: dict[str, dict[str, Any]] = {}
    for name, t1, t2, cap in combos_spec:
        r_fix3 = replay_usd(t1, mode="FIXED_3", max_concurrent_cap=cap)
        r_fix5 = replay_usd(t1, mode="FIXED_5", max_concurrent_cap=cap)
        r_dyn = replay_usd(t1, mode="V22_DYNAMIC", max_concurrent_cap=cap)
        r_2x = replay_usd(t2, mode="FIXED_5", max_concurrent_cap=cap)
        combo_results[name] = {"fixed_3": r_fix3, "fixed_5": r_fix5, "v22_dynamic": r_dyn, "stress_2x_fixed_5": r_2x}
        print(
            f"[{name:<48}] T={r_fix5['trades']:>4} MaxConc={r_fix5['max_concurrent']:>2} Stacked={r_fix5['stacked_same_dir']:>3} | "
            f"WR/BEP={r_fix5['win_bep_pct']:>5.1f}% | "
            f"Fix3%: ${r_fix3['final_usd']:>9,.2f} (DD={r_fix3['max_dd_pct']:>4.1f}%) | "
            f"Fix5%: ${r_fix5['final_usd']:>10,.2f} (PF={r_fix5['pf']:>4.2f}, DD={r_fix5['max_dd_pct']:>4.1f}%) | "
            f"Dyn: ${r_dyn['final_usd']:>11,.2f} (DD={r_dyn['max_dd_pct']:>4.1f}%) | "
            f"2xStress: ${r_2x['final_usd']:>9,.2f}"
        )

    out_json = Path("reports/btc_250_mtf_backtest_2026.json")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps({"single": single_results, "combos": combo_results}, indent=2, default=str), encoding="utf-8")
    print(f"\nSAVED JSON: {out_json}")


if __name__ == "__main__":
    main()
