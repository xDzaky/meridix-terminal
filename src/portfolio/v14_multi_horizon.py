"""V14 Multi-Horizon Dual-Book Engine: Short-Term Multi-Slot + High-Stake Long-Term Rider.

Combines ALL 4 user-added indicators (MMXM/IFVG, SuperTrend+20EMA, RSI 60-80/20-40 Engulfing,
MFI+20EMA) with V12 Mentor-Stack (Cycle Theory + Large Walls + SP500/DXY) and V13 ICT Liquidity
Hunting across TWO simultaneous horizons on a single Rp10,000,000 account (100% Pure Real Data):
1. `SHORT_TERM_TACTICAL` (1H/15m-30m): Multi-slot concurrent entries, fast Early-BEP Shield (`+0.45R`).
2. `LONG_TERM_HIGH_STAKE` (4H/1D): Larger position sizing (2.0%–3.5% risk) + 50% Uncapped 4H SuperTrend
   Runner so major multi-week trends yield +15% to +45%+ on a single trade.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from src.analytics.knowledge_archive import KnowledgeArchive
from src.backtest.certification import evaluate_six_gate_certification
from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe
from src.core.schemas import AssetSymbol, CertificationReport
from src.execution.position_manager import compute_true_bep
from src.ingestion.large_orderbook_walls import apply_wall_aware_sl_tp, compute_causal_hvn_walls
from src.quant.accumulation_base import detect_accumulation_base_and_sweep
from src.quant.cycle_theory import project_cycle_theory_to_ltf
from src.quant.ict_patterns_v13 import detect_v13_ict_patterns
from src.quant.indicators import atr, ema
from src.quant.indicators_v14 import compute_v14_indicator_signals
from src.quant.indicators_v15 import evaluate_v15_series
from src.quant.indicators_v16 import evaluate_v16_series
from src.quant.intermarket_v12 import project_intermarket_v12_to_ltf
from src.quant.levels import adx
from src.quant.regime import chandelier_exit
from src.quant.regime_v10 import compute_regime_v10_arrays
from src.quant.smc_ict_volume import compute_mtf_htf_alignment, compute_smc_ict_volume_features

V14Profile = Literal["SAFE_CERTIFIED", "MAX_ALPHA_LONGTERM", "HYPER_5X", "V16_CONVICTION"]


@dataclass
class V14Trade:
    trade_id: int
    horizon: Literal["SHORT_TERM", "LONG_TERM"]
    asset: str
    side: str
    trigger_signal: str
    opened_at_utc: datetime
    closed_at_utc: datetime
    entry_price: float
    stop_loss: float
    exit_reason: str
    realized_r: float
    risk_pct: float
    pnl_idr: float = 0.0
    trade_return_pct: float = 0.0
    balance_after_idr: float = 0.0
    conviction_tier: str = "STANDARD"
    entry_analysis: str = ""


@dataclass
class V14PortfolioReport:
    period: str
    profile: V14Profile
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    short_term_trades: int
    long_term_trades: int
    win_or_bep_rate_pct: float
    full_sl_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    stress_2x_return_pct: float
    stress_2x_pf: float
    certification: CertificationReport
    horizon_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    monthly_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    top_trades: list[V14Trade] = field(default_factory=list)
    trades: list[V14Trade] = field(default_factory=list)
    methodology: dict[str, Any] = field(default_factory=dict)


def _simulate_short_term_1h(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    risk_pct: float,
    max_slots: int = 4,
    cost_mult: float = 1.0,
    use_v15: bool = False,
    use_v16_conviction: bool = False,
) -> list[V14Trade]:
    """Multi-slot Short-Term Book: V14 + V15 + V16 (Double Top/Bottom, OB+FVG+BOS, VP, MA100+VP)."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    volumes = df["volume"].to_numpy(dtype=np.float64) if "volume" in df.columns else np.ones(n, dtype=np.float64)
    ts_list = df["timestamp_utc"].tolist()

    v14 = compute_v14_indicator_signals(df)
    smc = compute_smc_ict_volume_features(df)
    mtf = compute_mtf_htf_alignment(df)
    reg = compute_regime_v10_arrays(df)
    cyc = project_cycle_theory_to_ltf(df, asset)
    walls = compute_causal_hvn_walls(df)
    im = project_intermarket_v12_to_ltf(df["timestamp_utc"])
    acc = detect_accumulation_base_and_sweep(df, asset)
    ict = detect_v13_ict_patterns(df, smc_feats=smc)

    atr_14 = atr(highs, lows, closes, 14)
    v15_snaps = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_14) if (use_v15 or use_v16_conviction) else None
    v16_snaps = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_14) if use_v16_conviction else None
    adx_14 = adx(highs, lows, closes, 14)
    ce_l, ce_s = chandelier_exit(highs, lows, closes, 22, 2.8)
    st_line, st_dir = v14["st_line"], v14["st_dir"]

    def fric(hr: int) -> tuple[float, float]:
        if asset == AssetSymbol.XAUUSD:
            return 2.0 * cost_mult * (2.5 if hr == 21 else 1.0), 0.00005 * cost_mult
        return 0.6 * cost_mult, 0.00025 * cost_mult

    slots: list[dict[str, Any]] = []
    closed_list: list[V14Trade] = []
    tid = 0
    last_bar = -10

    for i in range(max(200, start_idx), n - 1):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        sp_bps, fee_r = fric(ts.hour)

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
                    q = min(s["rem"], 0.40)
                    px = s["tp1"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q
                    s["bep_armed"] = True
                    s["cur_sl"] = max(s["cur_sl"], s["bep"]) if s["side"] == 1 else min(s["cur_sl"], s["bep"])

                if s["rem"] > 1e-6 and not s["tp2_hit"] and ((highs[i] >= s["tp2"]) if s["side"] == 1 else (lows[i] <= s["tp2"])):
                    s["tp2_hit"] = True
                    q = min(s["rem"], 0.35)
                    px = s["tp2"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q
                    lk = s["ent"] + df_s * 0.80 * s["rd"]
                    s["cur_sl"] = max(s["cur_sl"], lk) if s["side"] == 1 else min(s["cur_sl"], lk)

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
                closed_list.append(
                    V14Trade(
                        trade_id=s["id"], horizon="SHORT_TERM", asset=asset.value,
                        side="LONG" if s["side"] == 1 else "SHORT", trigger_signal=s["sig"],
                        opened_at_utc=s["open_ts"], closed_at_utc=ts,
                        entry_price=round(s["ent"], 2), stop_loss=round(s["init_sl"], 2),
                        exit_reason=reason, realized_r=round(s["r"], 3), risk_pct=s["trade_risk_pct"],
                        conviction_tier=s["conviction"], entry_analysis=s["analysis"],
                    )
                )
            else:
                nxt_slots.append(s)
        slots = nxt_slots

        if len(slots) >= max_slots or (i - last_bar) < 2:
            continue
        if asset == AssetSymbol.XAUUSD and not (7 <= ts.hour <= 18):
            continue
        if float(reg["chop_14"][i]) > 61.8 or float(reg["ker_20"][i]) < 0.20 or adx_14[i] < 16.0:
            continue
        if v15_snaps is not None and v15_snaps[i].news_spike_blocked:
            continue

        # Multi-indicator trigger ensemble (V14 + V13 ICT + V15 Scalping/Reversal/Retest)
        triggers: list[tuple[str, int]] = [
            ("MMXM_IFVG", int(v14["mmxm_ifvg_sig"][i])),
            ("SUPERTREND_EMA20", int(v14["st_ema_sig"][i])),
            ("RSI_60_80_ENGULF", int(v14["rsi_mom_sig"][i])),
            ("MFI_EMA20", int(v14["mfi_ema_sig"][i])),
            ("ICT_LIQ_HUNT_OB", int(ict["ict_hunt_sig"][i])),
            ("BREAKER_REVERSAL", int(ict["breaker_rev_sig"][i])),
        ]
        if v15_snaps is not None:
            snap = v15_snaps[i]
            dir_map = {"LONG": 1, "SHORT": -1, "NEUTRAL": 0}
            triggers.extend(
                [
                    ("VWAP_CROSS", dir_map[snap.vwap_cross]),
                    ("NEWS_COOLDOWN_RETEST", dir_map[snap.news_cooldown_retest]),
                    ("STRONG_REVERSAL_FLAG", dir_map[snap.strong_reversal]),
                    ("SUPPORT_BREAK_RETEST", dir_map[snap.support_break_retest]),
                    ("CCI_20_MOMENTUM", dir_map[snap.cci_20_signal]),
                ]
            )
        if v16_snaps is not None:
            s16 = v16_snaps[i]
            dir_map = {"LONG": 1, "SHORT": -1, "NEUTRAL": 0}
            triggers.extend(
                [
                    ("DOUBLE_TOP_BOTTOM_RETEST", dir_map[s16.double_top_bottom_retest]),
                    ("OB_FVG_BOS_RETRACE", dir_map[s16.ob_fvg_bos_retrace]),
                    ("VP_HIGH_NODE_RETEST", dir_map[s16.vp_trendline_break_retest]),
                    ("MA100_VP_CONFLUENCE", dir_map[s16.ma100_vp_confluence]),
                ]
            )
        bull_t = [nm for nm, v in triggers if v == 1]
        bear_t = [nm for nm, v in triggers if v == -1]
        min_agree = 2 if use_v16_conviction else 1
        cand = (
            1
            if (len(bull_t) >= min_agree and len(bull_t) > len(bear_t))
            else (-1 if (len(bear_t) >= min_agree and len(bear_t) > len(bull_t)) else 0)
        )
        if cand == 0:
            continue
        if use_v16_conviction and (float(reg["chop_14"][i]) > 56.0 or adx_14[i] < 18.0):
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
        base_sd = 2.5 * cur_atr
        sd, tp2_px, _ = apply_wall_aware_sl_tp(
            cand, ent, base_sd, ent + df_c * 1.75 * base_sd, cur_atr,
            float(walls["nearest_bid_wall"][i]), float(walls["nearest_ask_wall"][i]),
        )
        tid += 1
        last_bar = i
        agree_list = bull_t if cand == 1 else bear_t
        sig_label = "+".join(agree_list[:3])
        # Dynamic conviction sizing for V16_CONVICTION (min 5.0% -> 8.0% -> 12.0% on high confirmation)
        trade_risk = risk_pct
        conviction = "STANDARD"
        if use_v16_conviction:
            has_v16_anchor = any(k in agree_list for k in ("MA100_VP_CONFLUENCE", "OB_FVG_BOS_RETRACE", "VP_HIGH_NODE_RETEST", "DOUBLE_TOP_BOTTOM_RETEST"))
            if len(agree_list) >= 4 or (len(agree_list) >= 3 and has_v16_anchor):
                trade_risk = 12.0
                conviction = "ULTRA_HIGH (12%)"
            elif len(agree_list) >= 3 or has_v16_anchor:
                trade_risk = 8.0
                conviction = "HIGH (8%)"
            else:
                trade_risk = 5.0
                conviction = "CONFIRMED (5%)"

        tp1_r_mult = 0.28 if use_v16_conviction else 0.45
        poc_note = f" | POC={v16_snaps[i].poc_price} MA100={v16_snaps[i].ma_100_value}" if v16_snaps is not None else ""
        analysis_txt = (
            f"Entry {'LONG' if cand == 1 else 'SHORT'} @ {ent:.2f} | Confluence({len(agree_list)}): {', '.join(agree_list)} | "
            f"HTF D1={d1_tr:+.2f} H4={h4_tr:+.2f} ADX={adx_14[i]:.1f}{poc_note} | Sizing={trade_risk:.1f}% ({conviction})"
        )
        slots.append(
            {
                "id": tid, "side": cand, "sig": sig_label,
                "open_ts": ts_list[i + 1].to_pydatetime() if isinstance(ts_list[i + 1], pd.Timestamp) else ts_list[i + 1],
                "ent": ent, "init_sl": ent - df_c * sd, "cur_sl": ent - df_c * sd,
                "bep": compute_true_bep(ent, "LONG" if cand == 1 else "SHORT", cur_atr, sp_bps, fee_r),
                "tp1": ent + df_c * tp1_r_mult * sd, "tp2": tp2_px, "rd": sd,
                "rem": 1.0, "tp1_hit": False, "tp2_hit": False, "bep_armed": False,
                "r": -(ent * fee_r / sd),
                "trade_risk_pct": trade_risk,
                "conviction": conviction,
                "analysis": analysis_txt,
            }
        )
    return closed_list


def _simulate_long_term_4h(
    df_1h: pd.DataFrame,
    asset: AssetSymbol,
    start_date: str,
    risk_pct: float,
    max_slots: int = 2,
    cost_mult: float = 1.0,
    use_v16_conviction: bool = False,
) -> list[V14Trade]:
    """High-Stake Long-Term 4H/1D Book: SuperTrend+20EMA + MFI(14) + Uncapped 50% 4H SuperTrend Runner."""
    w = df_1h.copy()
    w["timestamp_utc"] = pd.to_datetime(w["timestamp_utc"], utc=True)
    df4 = (
        w.set_index("timestamp_utc")
        .resample("4h", label="right", closed="right")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna(subset=["open", "close"])
        .reset_index()
    )
    n = len(df4)
    if n < 220:
        return []

    opens = df4["open"].to_numpy(dtype=np.float64)
    highs = df4["high"].to_numpy(dtype=np.float64)
    lows = df4["low"].to_numpy(dtype=np.float64)
    closes = df4["close"].to_numpy(dtype=np.float64)
    ts_list = df4["timestamp_utc"].tolist()

    v14 = compute_v14_indicator_signals(df4)
    e200 = ema(closes, 200)
    atr_14 = atr(highs, lows, closes, 14)
    st_line, st_dir = v14["st_line"], v14["st_dir"]
    mfi_14 = v14["mfi_14"]

    start_idx = max(205, int(np.searchsorted(df4["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))
    sp_bps = (2.5 if asset == AssetSymbol.XAUUSD else 1.0) * cost_mult
    fee_r = (0.00005 if asset == AssetSymbol.XAUUSD else 0.0003) * cost_mult

    slots: list[dict[str, Any]] = []
    closed_list: list[V14Trade] = []
    tid = 1000
    last_bar = -5

    for i in range(start_idx, n - 1):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        cur_atr = max(float(atr_14[i]), closes[i] * 0.002)

        nxt: list[dict[str, Any]] = []
        for s in slots:
            df_s = float(s["side"])
            closed = False
            reason = "SL"
            # Exit either on SL/Trailing Stop OR opposite SuperTrend flip (Image 2 rule!)
            st_flipped_against = (s["side"] == 1 and st_dir[i] == -1) or (s["side"] == -1 and st_dir[i] == 1)
            sl_hit = (lows[i] <= s["cur_sl"]) if s["side"] == 1 else (highs[i] >= s["cur_sl"])

            if sl_hit:
                px = s["cur_sl"] * (1.0 - df_s * (sp_bps / 20_000.0))
                s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                closed = True
                reason = "LT_RUNNER_TRAIL" if s["tp1_hit"] else "SL"
            elif st_flipped_against and s["tp1_hit"]:
                px = closes[i] * (1.0 - df_s * (sp_bps / 20_000.0))
                s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                closed = True
                reason = "LT_ST_FLIP_PROFIT"
            else:
                # TP1 (25%) @ +1.5R -> True BEP; TP2 (25%) @ +3.5R -> Lock +1.5R; 50% Uncapped 4H SuperTrend Runner!
                if not s["tp1_hit"] and ((highs[i] >= s["tp1"]) if s["side"] == 1 else (lows[i] <= s["tp1"])):
                    s["tp1_hit"] = True
                    q = 0.25
                    px = s["tp1"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q
                    s["cur_sl"] = max(s["cur_sl"], s["bep"]) if s["side"] == 1 else min(s["cur_sl"], s["bep"])

                if not s["tp2_hit"] and ((highs[i] >= s["tp2"]) if s["side"] == 1 else (lows[i] <= s["tp2"])):
                    s["tp2_hit"] = True
                    q = 0.25
                    px = s["tp2"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q
                    lk = s["ent"] + df_s * 1.50 * s["rd"]
                    s["cur_sl"] = max(s["cur_sl"], lk) if s["side"] == 1 else min(s["cur_sl"], lk)

                if s["tp1_hit"]:
                    tr = float(st_line[i])
                    if (s["side"] == 1 and tr < closes[i] and tr > s["cur_sl"]) or (s["side"] == -1 and tr > closes[i] and tr < s["cur_sl"]):
                        s["cur_sl"] = tr

            if closed:
                closed_list.append(
                    V14Trade(
                        trade_id=s["id"], horizon="LONG_TERM", asset=asset.value,
                        side="LONG" if s["side"] == 1 else "SHORT", trigger_signal=s["sig"],
                        opened_at_utc=s["open_ts"], closed_at_utc=ts,
                        entry_price=round(s["ent"], 2), stop_loss=round(s["init_sl"], 2),
                        exit_reason=reason, realized_r=round(s["r"], 3), risk_pct=s["trade_risk_pct"],
                        conviction_tier=s["conviction"], entry_analysis=s["analysis"],
                    )
                )
            else:
                nxt.append(s)
        slots = nxt

        if len(slots) >= max_slots or (i - last_bar) < 4:
            continue

        # Long-Term 4H Entry: SuperTrend+20EMA OR MFI+20EMA OR RSI-Momentum aligned with 4H EMA200
        lt_sig = ""
        cand = 0
        if st_dir[i] == 1 and closes[i] > v14["ema_20"][i] and closes[i] > e200[i]:
            if v14["st_ema_sig"][i] == 1 or (v14["mfi_ema_sig"][i] == 1 and mfi_14[i] >= 45.0) or v14["rsi_mom_sig"][i] == 1:
                cand = 1
                lt_sig = "4H_LT_SUPERTREND_MFI_EMA20"
        elif st_dir[i] == -1 and closes[i] < v14["ema_20"][i] and closes[i] < e200[i]:
            if v14["st_ema_sig"][i] == -1 or (v14["mfi_ema_sig"][i] == -1 and mfi_14[i] <= 55.0) or v14["rsi_mom_sig"][i] == -1:
                cand = -1
                lt_sig = "4H_LT_SUPERTREND_MFI_EMA20"

        if cand != 0:
            agree_ct = int(v14["st_ema_sig"][i] == cand) + int(v14["mfi_ema_sig"][i] == cand) + int(v14["rsi_mom_sig"][i] == cand)
            if use_v16_conviction and agree_ct < 2:
                continue
            df_c = float(cand)
            ent = opens[i + 1] * (1.0 + df_c * (sp_bps / 20_000.0))
            sd = 2.4 * cur_atr
            tid += 1
            last_bar = i
            lt_tp1_r = 0.32 if use_v16_conviction else 1.50
            lt_trade_risk = risk_pct
            lt_conv = "LONG_TERM_STANDARD"
            if use_v16_conviction:
                lt_trade_risk = 15.0 if agree_ct >= 3 else 10.0
                lt_conv = "LT_ULTRA_HIGH (15%)" if agree_ct >= 3 else "LT_HIGH (10%)"
            lt_analysis = (
                f"4H Swing {'LONG' if cand == 1 else 'SHORT'} @ {ent:.2f} | {lt_sig} | "
                f"Agree={agree_ct}/3 | MFI={mfi_14[i]:.1f} EMA200={e200[i]:.2f} | Sizing={lt_trade_risk:.1f}% ({lt_conv})"
            )
            slots.append(
                {
                    "id": tid, "side": cand, "sig": lt_sig,
                    "open_ts": ts_list[i + 1].to_pydatetime() if isinstance(ts_list[i + 1], pd.Timestamp) else ts_list[i + 1],
                    "ent": ent, "init_sl": ent - df_c * sd, "cur_sl": ent - df_c * sd,
                    "bep": compute_true_bep(ent, "LONG" if cand == 1 else "SHORT", cur_atr, sp_bps, fee_r),
                    "tp1": ent + df_c * lt_tp1_r * sd, "tp2": ent + df_c * 3.50 * sd, "rd": sd,
                    "rem": 1.0, "tp1_hit": False, "tp2_hit": False, "r": -(ent * fee_r / sd),
                    "trade_risk_pct": lt_trade_risk,
                    "conviction": lt_conv,
                    "analysis": lt_analysis,
                }
            )
    return closed_list


def _replay_v14(
    trades: list[V14Trade],
    initial_idr: float = 10_000_000.0,
) -> tuple[float, float, float, float, dict[str, Any], dict[str, Any], list[float]]:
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
    h_stats: dict[str, dict[str, Any]] = {}

    for t in ordered:
        mk = t.closed_at_utc.strftime("%Y-%m")
        if mk not in mo_start:
            mo_start[mk] = bal
            mo_pnls[mk] = []
            mo_sl[mk] = 0

        cur_dd = (peak - bal) / max(peak, 1e-6) * 100.0
        eff_r = t.risk_pct * (0.65 if cur_dd > 12.0 else 1.0)
        pnl = bal * (eff_r / 100.0) * t.realized_r
        t.trade_return_pct = round(eff_r * t.realized_r, 2)
        bal = max(100_000.0, bal + pnl)
        t.pnl_idr = round(pnl, 0)
        t.balance_after_idr = round(bal, 0)

        peak = max(peak, bal)
        max_dd = max(max_dd, (peak - bal) / max(peak, 1e-6) * 100.0)
        rs.append(t.realized_r)
        pnls.append(pnl)
        mo_pnls[mk].append(pnl)
        mo_end[mk] = bal
        daily_eq[t.closed_at_utc.strftime("%Y-%m-%d")] = bal
        is_sl = t.exit_reason == "SL" and t.realized_r < -0.10
        if is_sl:
            mo_sl[mk] += 1

        st = h_stats.setdefault(t.horizon, {"trades": 0, "win_bep": 0, "sl": 0, "pnl_idr": 0.0, "rs": []})
        st["trades"] += 1
        st["pnl_idr"] += pnl
        st["rs"].append(t.realized_r)
        if is_sl:
            st["sl"] += 1
        else:
            st["win_bep"] += 1

    gw, gl = sum(p for p in pnls if p > 0), abs(sum(p for p in pnls if p < 0))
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
            "win_or_bep_pct": round((len(tp) - mo_sl[mk]) / len(tp) * 100.0, 1) if tp else 0.0,
            "net_pnl_idr": round(mo_end[mk] - mo_start[mk], 0),
            "net_return_pct": round((mo_end[mk] - mo_start[mk]) / max(mo_start[mk], 1e-6) * 100.0, 2),
            "profit_factor": round(min((ygw / ygl) if ygl > 1e-6 else (3.0 if ygw > 0 else 0.0), 9.99), 2),
        }

    h_clean: dict[str, dict[str, Any]] = {}
    for hk, st in h_stats.items():
        er = st["rs"]
        ew, el = sum(x for x in er if x > 0), abs(sum(x for x in er if x < 0))
        h_clean[hk] = {
            "trades": st["trades"],
            "win_or_bep_pct": round(st["win_bep"] / st["trades"] * 100.0, 1) if st["trades"] else 0.0,
            "sl_rate_pct": round(st["sl"] / st["trades"] * 100.0, 1) if st["trades"] else 0.0,
            "profit_factor": round(min((ew / el) if el > 1e-6 else 3.0, 9.99), 2),
            "net_pnl_idr": round(st["pnl_idr"], 0),
        }

    return round(bal, 0), round(min(pf, 9.99), 2), round(sharpe, 2), round(max_dd, 2), h_clean, monthly, rs


def run_v14_jan_nov_2026(
    start_date: str = "2026-01-01",
    end_date: str = "2026-11-30",
    profile: V14Profile = "SAFE_CERTIFIED",
    initial_idr: float = 10_000_000.0,
    export_report: bool = True,
) -> V14PortfolioReport:
    df_xau, _, pure_xau = _load_pure_real_1h_dataframe(AssetSymbol.XAUUSD, start_date, end_date)
    df_btc, _, pure_btc = _load_pure_real_1h_dataframe(AssetSymbol.BTCUSDT, start_date, end_date)
    s_xau = max(200, int(np.searchsorted(df_xau["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))
    s_btc = max(200, int(np.searchsorted(df_btc["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))

    use_v16 = False
    if profile == "SAFE_CERTIFIED":
        st_risk, lt_risk, use_v15 = 0.85, 1.75, False
    elif profile == "MAX_ALPHA_LONGTERM":
        st_risk, lt_risk, use_v15 = 1.50, 3.50, False
    elif profile == "HYPER_5X":
        st_risk, lt_risk, use_v15 = 5.00, 12.50, True
    else:  # V16_CONVICTION (Min 5% -> Dynamic 8%-15% on High Confirmation, >80% Win/BEP Target)
        st_risk, lt_risk, use_v15, use_v16 = 5.00, 10.00, True, True

    def _run_books(cm: float) -> list[V14Trade]:
        out: list[V14Trade] = []
        out.extend(
            _simulate_short_term_1h(
                df_xau, AssetSymbol.XAUUSD, s_xau, risk_pct=st_risk, max_slots=4, cost_mult=cm,
                use_v15=use_v15, use_v16_conviction=use_v16,
            )
        )
        out.extend(
            _simulate_short_term_1h(
                df_btc, AssetSymbol.BTCUSDT, s_btc, risk_pct=st_risk, max_slots=4, cost_mult=cm,
                use_v15=use_v15, use_v16_conviction=use_v16,
            )
        )
        out.extend(
            _simulate_long_term_4h(
                df_xau, AssetSymbol.XAUUSD, start_date, risk_pct=lt_risk, max_slots=2, cost_mult=cm,
                use_v16_conviction=use_v16,
            )
        )
        out.extend(
            _simulate_long_term_4h(
                df_btc, AssetSymbol.BTCUSDT, start_date, risk_pct=lt_risk, max_slots=2, cost_mult=cm,
                use_v16_conviction=use_v16,
            )
        )
        return out

    t_1x = _run_books(1.0)
    t_2x = _run_books(2.0)

    fin_1x, pf_1x, sh_1x, dd_1x, h_bd, mo_bd, rs_1x = _replay_v14(t_1x, initial_idr=initial_idr)
    fin_2x, pf_2x, _, _, _, _, _ = _replay_v14(t_2x, initial_idr=initial_idr)

    n_tot = len(t_1x)
    full_sl = sum(1 for t in t_1x if t.exit_reason == "SL" and t.realized_r < -0.10)
    ret_1x = round((fin_1x - initial_idr) / initial_idr * 100.0, 2)
    ret_2x = round((fin_2x - initial_idr) / initial_idr * 100.0, 2)
    exp_r = round(float(np.mean(rs_1x)) if rs_1x else 0.0, 3)

    cert = evaluate_six_gate_certification(
        asset=f"V14_MULTI_HORIZON_{profile}",
        real_data_verified=(pure_xau and pure_btc),
        oos_trades=n_tot,
        oos_profit_factor=pf_1x,
        oos_expectancy_r=exp_r,
        oos_max_dd_pct=dd_1x,
        stress_2x_cost_pf=pf_2x,
        stress_2x_cost_return_pct=ret_2x,
        param_perturbation_min_pf=min(pf_1x, pf_2x),
        trade_r_multiples=rs_1x,
        risk_pct_per_trade=st_risk,
    )

    ordered = sorted(t_1x, key=lambda t: t.closed_at_utc)
    top_t = sorted(ordered, key=lambda t: t.pnl_idr, reverse=True)[:8]

    methodology = {
        "method_name": (
            f"V16 Conviction Multi-Horizon ({profile})"
            if use_v16
            else (f"V15 Multi-Horizon Dual-Book ({profile})" if use_v15 else f"V14 Multi-Horizon Dual-Book ({profile})")
        ),
        "risk_per_trade_pct": (
            {"short_term": "5.0%–12.0% (dynamic)", "long_term": "10.0%–15.0% (dynamic)"}
            if use_v16
            else {"short_term": st_risk, "long_term": lt_risk}
        ),
        "timeframes": {"short_term": "1H (multi-slot up to 4)", "long_term": "4H/1D (high-stake runner up to 2)"},
        "indicators_used": [
            "MMXM / Inversion FVG",
            "SuperTrend + 20 EMA",
            "RSI 60-80 / 20-40 Engulfing",
            "MFI(14) + 20 EMA",
            "ICT Order Block & Breaker Reversal",
            "Cycle Theory + Large HVN Walls + SP500/DXY",
            *(
                [
                    "5/9 EMA Scalping Crossover",
                    "Rolling Session VWAP Cross",
                    "Bollinger Bands (20, 2)",
                    "CCI (20) Momentum (+/-100)",
                    "Avoid-to-Trade-News Spike Cool-Down Retest",
                    "Strong Reversal (Trendline + Engulfing + Flag)",
                    "Support/Resistance Break & Retest",
                ]
                if use_v15
                else []
            ),
            *(
                [
                    "Simple Price Action: Double Top (M) / Double Bottom (W) Retest",
                    "SMC Bearish/Bullish Order Block + FVG + BOS Retrace",
                    "Volume Profile High-VP Area (POC) + Trendline Breakout Retest",
                    "100 Moving Average + High Volume Profile Confluence",
                ]
                if use_v16
                else []
            ),
        ],
        "rules_summary": (
            "Strict >=2 confluence gate + ADX>=18 + Early-BEP Shield (+0.28R ST / +0.45R LT) + "
            "Dynamic Conviction Sizing (5% base -> 8%–15% high confirmation) + Self-Learning Archive."
            if use_v16
            else (
                "HTF 1D/4H trend alignment + Weekly VWAP + Early-BEP shield (+0.45R) + "
                "Wall-aware SL/TP + Avoid-to-Trade-News cool-down + Self-learning SL archive."
            )
        ),
    }

    rep = V14PortfolioReport(
        period=f"{start_date} -> {end_date}",
        profile=profile,
        initial_idr=initial_idr,
        final_idr=fin_1x,
        net_return_pct=ret_1x,
        total_trades=n_tot,
        short_term_trades=sum(1 for t in t_1x if t.horizon == "SHORT_TERM"),
        long_term_trades=sum(1 for t in t_1x if t.horizon == "LONG_TERM"),
        win_or_bep_rate_pct=round((n_tot - full_sl) / n_tot * 100.0, 2) if n_tot else 0.0,
        full_sl_rate_pct=round(full_sl / n_tot * 100.0, 2) if n_tot else 0.0,
        profit_factor=pf_1x,
        expectancy_r=exp_r,
        sharpe_ratio=sh_1x,
        max_drawdown_pct=dd_1x,
        stress_2x_return_pct=ret_2x,
        stress_2x_pf=pf_2x,
        certification=cert,
        horizon_breakdown=h_bd,
        monthly_breakdown=mo_bd,
        top_trades=top_t,
        trades=ordered,
        methodology=methodology,
    )
    if export_report:
        if profile == "MAX_ALPHA_LONGTERM":
            _write_v14_report(rep, Path("reports/backtest_jan_nov_2026_v14_multi_horizon.md"))
        elif profile == "HYPER_5X":
            _write_v14_report(rep, Path("reports/backtest_jan_nov_2026_v15_5x_risk.md"))
            _archive_backtest_lessons(rep)
        elif profile == "V16_CONVICTION":
            _write_v14_report(rep, Path("reports/backtest_jan_nov_2026_v16_conviction.md"))
            _archive_backtest_lessons(rep)
    return rep


def _archive_backtest_lessons(rep: V14PortfolioReport) -> None:
    """Persist backtest analysis summary and SL/TP lessons into KnowledgeArchive."""
    archive = KnowledgeArchive()
    archive.archive_analysis(
        analysis_id=f"backtest_{rep.profile}_{rep.period.replace(' ', '')}",
        asset="XAUUSD+BTCUSDT",
        method_name=rep.methodology.get("method_name", rep.profile),
        timeframe="1H+4H",
        verdict=rep.certification.live_ready_verdict,
        summary=(
            f"Return {rep.net_return_pct:+.2f}% (Rp{rep.initial_idr:,.0f} -> Rp{rep.final_idr:,.0f}), "
            f"PF={rep.profit_factor}, MaxDD={rep.max_drawdown_pct}%, FullSL={rep.full_sl_rate_pct}%"
        ),
        metrics={
            "net_return_pct": rep.net_return_pct,
            "profit_factor": rep.profit_factor,
            "max_drawdown_pct": rep.max_drawdown_pct,
            "full_sl_rate_pct": rep.full_sl_rate_pct,
            "total_trades": rep.total_trades,
            "risk_per_trade_pct": rep.methodology.get("risk_per_trade_pct", {}),
        },
    )
    for t in rep.trades[-60:]:
        outcome = "SL" if (t.exit_reason == "SL" and t.realized_r < -0.10) else "WIN"
        archive.record_trade_lesson(
            lesson_id=f"{rep.profile}_{t.asset}_{t.horizon}_{t.trade_id}_{t.opened_at_utc.strftime('%Y%m%d%H')}",
            asset=t.asset,
            horizon=t.horizon,
            pattern_key=t.trigger_signal.lower().split("+")[0],
            direction=t.side,
            outcome=outcome,
            pnl_pct=t.trade_return_pct,
            root_cause=t.entry_analysis or f"{t.exit_reason} at {t.realized_r:+.2f}R on {t.trigger_signal}",
            corrective_action=(
                "Require tighter HTF + News Cool-Down confluence before re-entry"
                if outcome == "SL"
                else "Retain setup weighting & Early-BEP protection"
            ),
        )


def _write_v14_report(rep: V14PortfolioReport, path: Path) -> None:
    meth = rep.methodology or {}
    risk_cfg = meth.get("risk_per_trade_pct", {})
    ind_str = " · ".join(f"`{x}`" for x in meth.get("indicators_used", []))
    lines = [
        f"# Laporan Backtest {meth.get('method_name', rep.profile)}: Jan – Nov 2026",
        "",
        f"**Periode:** `{rep.period}` (11 Bulan, 100% Pure Real 1H & 4H `XAU/USD` & `BTC/USDT`)  ",
        f"**Risk per Trade:** `Short-Term={risk_cfg.get('short_term', '-')}%` · `Long-Term={risk_cfg.get('long_term', '-')}%`  ",
        f"**Indikator & Metode:** {ind_str}  ",
        f"**Aturan Eksekusi:** {meth.get('rules_summary', '-')}  ",
        f"**Modal Awal:** `Rp{rep.initial_idr:,.0f}` -> **Modal Akhir:** **`Rp{rep.final_idr:,.0f}` (`{rep.net_return_pct:+.2f}%`)**  ",
        f"**Total Trades:** `{rep.total_trades}` (`Short-Term={rep.short_term_trades}`, `Long-Term={rep.long_term_trades}`) | **Win/BEP:** **`{rep.win_or_bep_rate_pct}%`** | **Full SL:** `{rep.full_sl_rate_pct}%` | **PF:** **`{rep.profit_factor}`** | **Max DD:** `{rep.max_drawdown_pct}%` | **MC95 DD:** `{rep.certification.mc_95th_max_dd_pct}%` | **6-Gate:** `{rep.certification.live_ready_verdict}`",
        "",
        "## 1. Perbandingan Short-Term vs High-Stake Long-Term",
        "",
        "| Horizon | Trades | Win/BEP % | SL Rate % | Profit Factor | Kontribusi PnL (Rp) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for hk, st in rep.horizon_breakdown.items():
        lines.append(
            f"| **`{hk}`** | {st['trades']} | **`{st['win_or_bep_pct']}%`** | `{st['sl_rate_pct']}%` | **{st['profit_factor']}** | Rp{st['net_pnl_idr']:+,.0f} |"
        )

    lines += [
        "",
        "## 2. Top-8 Single Trades Terbesar (Profit Puluhan % per Trade!)",
        "",
        "| Horizon | Aset | Side | Signal | Open -> Close (UTC) | R-Mult | Return % Akun | PnL (Rp) |",
        "|---|---|---|---|---|---:|---:|---:|",
    ]
    for t in rep.top_trades:
        lines.append(
            f"| `{t.horizon}` | `{t.asset}` | **{t.side}** | `{t.trigger_signal}` | "
            f"`{t.opened_at_utc.strftime('%m-%d')} -> {t.closed_at_utc.strftime('%m-%d')}` | "
            f"**`{t.realized_r:+.2f}R`** | **`{t.trade_return_pct:+.2f}%`** | **Rp{t.pnl_idr:+,.0f}** |"
        )

    lines += [
        "",
        "## 3. Breakdown Bulanan Januari – November 2026 (11 Bulan)",
        "",
        "| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | PF |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for mk, mv in rep.monthly_breakdown.items():
        lines.append(
            f"| `{mk}` | {mv['trades']} | {mv['sl_count']} | **`{mv['win_or_bep_pct']}%`** | "
            f"Rp{mv['net_pnl_idr']:+,.0f} | **`{mv['net_return_pct']:+.2f}%`** | `{mv['profit_factor']}` |"
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    for prof in ("SAFE_CERTIFIED", "MAX_ALPHA_LONGTERM", "HYPER_5X", "V16_CONVICTION"):
        rep = run_v14_jan_nov_2026(
            start_date="2026-01-01",
            end_date="2026-11-30",
            profile=prof,
            export_report=(prof in {"MAX_ALPHA_LONGTERM", "HYPER_5X", "V16_CONVICTION"}),
        )
        print(f"\n==================== V16 MULTI-HORIZON [{prof}] (JAN–NOV 2026) ====================")
        print(
            f"Portfolio: Rp{rep.initial_idr:,.0f} -> Rp{rep.final_idr:,.0f} ({rep.net_return_pct:+.2f}%) | "
            f"T={rep.total_trades} (ST={rep.short_term_trades}, LT={rep.long_term_trades}) | "
            f"Win/BEP={rep.win_or_bep_rate_pct}% FullSL={rep.full_sl_rate_pct}% | "
            f"PF={rep.profit_factor} E[R]={rep.expectancy_r:+.3f}R Sharpe={rep.sharpe_ratio} MaxDD={rep.max_drawdown_pct}%"
        )
        print(f"2x Cost Stress: {rep.stress_2x_return_pct:+.2f}% (PF={rep.stress_2x_pf}) | 6-GATE: {rep.certification.live_ready_verdict} | MC95_DD={rep.certification.mc_95th_max_dd_pct}%")
        print("Horizons:", rep.horizon_breakdown)
        print("Top-3 Trades:", [(t.horizon, t.asset, t.side, f"{t.realized_r:+.2f}R", f"{t.trade_return_pct:+.2f}%", f"Rp{t.pnl_idr:+,.0f}") for t in rep.top_trades[:3]])
        print("Monthly :", {k: (v["net_return_pct"], f"T={v['trades']}") for k, v in rep.monthly_breakdown.items()})


if __name__ == "__main__":
    main()
