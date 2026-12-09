"""MERIDIX V23 Adaptive Shield & BEP-Gated 6x Pyramid Engine (100% Causal, Zero Look-Ahead).

Synthesizes proven institutional & open-source quant patterns:
1. Volatility & Market Regime Classifier (`SUPER_TREND` / `TRENDING` / `SIDEWAYS` / `VOL_SHOCK`)
   using rolling ATR expansion ratio, ADX, Choppiness Index, KER, and Volume Z-Score.
2. BEP-Gated 6x Pyramid Controller:
   - Slots 1-2 open normally on confirmed 1H setups.
   - Slots 3-6 ONLY open when un-BEP'd live risk slots < 2 (prior entries are already risk-free
     at BEP/Runner) AND regime is not VOL_SHOCK or SIDEWAYS.
3. Smart Two-Stage Adaptive BEP (Immediate Hard-BEP vs Healthy-Retest Delayed-BEP):
   - In high volatility, sideways, or adverse flow: snap to True BEP immediately at +0.28R.
   - In clean low-vol trend retest: move SL to -0.30R retest buffer at +0.28R so healthy
     consolidation near entry doesn't prematurely stop out runners, then snap to True BEP
     at +0.55R or immediately on any adverse momentum/volume warning.
4. Flash-Crash / Adverse Volume-Shock Simultaneous-SL Shield:
   - Detects abnormal adverse volume/velocity bursts (`vol_z >= 2.3` + adverse body velocity)
     to cut un-BEP'd exposure early (`FLASH_SHOCK_CUT`) and lock 50%+ of open runner gains
     across stacked positions before a cascade sweeps all stops.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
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


@dataclass(frozen=True)
class V23RegimeState:
    regime: str  # SUPER_TREND | TRENDING | SIDEWAYS | VOL_SHOCK
    atr_ratio: float
    vol_z: float
    bar_body_atr: float
    is_adverse_long_shock: bool
    is_adverse_short_shock: bool


def compute_v23_regime_arrays(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    atr_14: np.ndarray,
    adx_14: np.ndarray,
    chop_14: np.ndarray,
    ker_20: np.ndarray,
) -> dict[str, np.ndarray]:
    """Causal per-bar volatility regime, volume Z-score, and adverse flash-shock detector."""
    n = len(closes)
    atr_ratio = np.ones(n, dtype=np.float64)
    vol_z = np.zeros(n, dtype=np.float64)
    bar_body_atr = np.zeros(n, dtype=np.float64)
    regime_code = np.zeros(n, dtype=np.int8)  # 0=TRENDING, 1=SUPER_TREND, 2=SIDEWAYS, 3=VOL_SHOCK
    adverse_long_shock = np.zeros(n, dtype=bool)
    adverse_short_shock = np.zeros(n, dtype=bool)

    if n < 25:
        return {
            "atr_ratio": atr_ratio,
            "vol_z": vol_z,
            "bar_body_atr": bar_body_atr,
            "regime_code": regime_code,
            "adverse_long_shock": adverse_long_shock,
            "adverse_short_shock": adverse_short_shock,
        }

    atr_s = pd.Series(atr_14)
    atr_ma100 = atr_s.rolling(100, min_periods=20).mean().to_numpy(dtype=np.float64)
    vol_s = pd.Series(volumes)
    vol_ma20 = vol_s.rolling(20, min_periods=10).mean().to_numpy(dtype=np.float64)
    vol_sd20 = vol_s.rolling(20, min_periods=10).std(ddof=0).to_numpy(dtype=np.float64)

    for i in range(20, n):
        cur_atr = max(float(atr_14[i]), float(closes[i]) * 0.0005)
        ar = cur_atr / max(float(atr_ma100[i]), 1e-6)
        vz = (float(volumes[i]) - float(vol_ma20[i])) / max(float(vol_sd20[i]), 1e-6)
        body_a = (float(closes[i]) - float(opens[i])) / cur_atr
        wick_dn = (min(float(opens[i]), float(closes[i])) - float(lows[i])) / cur_atr
        wick_up = (float(highs[i]) - max(float(opens[i]), float(closes[i]))) / cur_atr

        atr_ratio[i] = ar
        vol_z[i] = vz
        bar_body_atr[i] = body_a

        # Adverse Flash-Crash / News-Spike detectors
        if (vz >= 2.3 and body_a <= -1.25) or body_a <= -2.15 or (vz >= 3.0 and wick_dn >= 1.8 and body_a < -0.5):
            adverse_long_shock[i] = True
        if (vz >= 2.3 and body_a >= 1.25) or body_a >= 2.15 or (vz >= 3.0 and wick_up >= 1.8 and body_a > 0.5):
            adverse_short_shock[i] = True

        # Regime classification
        if (vz >= 2.6 and abs(body_a) >= 1.60) or (ar >= 1.95 and abs(body_a) >= 1.35):
            regime_code[i] = 3  # VOL_SHOCK
        elif float(adx_14[i]) >= 26.0 and float(chop_14[i]) <= 48.0 and float(ker_20[i]) >= 0.30:
            regime_code[i] = 1  # SUPER_TREND
        elif float(chop_14[i]) >= 54.0 or float(adx_14[i]) < 20.0 or float(ker_20[i]) < 0.22:
            regime_code[i] = 2  # SIDEWAYS
        else:
            regime_code[i] = 0  # TRENDING

    return {
        "atr_ratio": atr_ratio,
        "vol_z": vol_z,
        "bar_body_atr": bar_body_atr,
        "regime_code": regime_code,
        "adverse_long_shock": adverse_long_shock,
        "adverse_short_shock": adverse_short_shock,
    }


def classify_live_v23_state(
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
) -> V23RegimeState:
    """Fast single-point regime & shock evaluator for live 24/7 worker ticks."""
    if len(closes) < 30:
        return V23RegimeState("TRENDING", 1.0, 0.0, 0.0, False, False)
    o_arr = np.asarray(opens, dtype=np.float64)
    h_arr = np.asarray(highs, dtype=np.float64)
    l_arr = np.asarray(lows, dtype=np.float64)
    c_arr = np.asarray(closes, dtype=np.float64)
    v_arr = np.asarray(volumes, dtype=np.float64)
    atr_14 = atr(h_arr, l_arr, c_arr, 14)
    adx_14 = adx(h_arr, l_arr, c_arr, 14)
    df_tmp = pd.DataFrame({"open": o_arr, "high": h_arr, "low": l_arr, "close": c_arr, "volume": v_arr})
    reg = compute_regime_v10_arrays(df_tmp)
    arr = compute_v23_regime_arrays(o_arr, h_arr, l_arr, c_arr, v_arr, atr_14, adx_14, reg["chop_14"], reg["ker_20"])
    names = {0: "TRENDING", 1: "SUPER_TREND", 2: "SIDEWAYS", 3: "VOL_SHOCK"}
    return V23RegimeState(
        regime=names.get(int(arr["regime_code"][-1]), "TRENDING"),
        atr_ratio=round(float(arr["atr_ratio"][-1]), 3),
        vol_z=round(float(arr["vol_z"][-1]), 2),
        bar_body_atr=round(float(arr["bar_body_atr"][-1]), 2),
        is_adverse_long_shock=bool(arr["adverse_long_shock"][-1]),
        is_adverse_short_shock=bool(arr["adverse_short_shock"][-1]),
    )


def _sim_v23_bep_gated_pyramid(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    *,
    max_slots: int = 6,
    max_unbep_slots: int = 2,
    cost_mult: float = 1.0,
    suppressed_patterns: set[str] | None = None,
) -> tuple[list[V14Trade], dict[str, int]]:
    """V23 BEP-Gated 6x Pyramid + Adaptive Delayed/Immediate BEP + Flash-Crash Shock Shield."""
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
    st_dir = v14["st_dir"]
    v15_snaps = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_14)
    v16_snaps = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_14)
    v18_snaps = evaluate_v18_series(opens, highs, lows, closes, atr_14)

    is_btc = asset == AssetSymbol.BTCUSDT
    zz = compute_causal_zigzag_structure(highs, lows, closes, atr_14, min_move_pct=1.4 if is_btc else 0.7)
    cycle_mvrv = compute_halving_cycle_and_mvrv_proxy(ts_list, closes, is_btc=is_btc)
    moss_sig = compute_moss_five_pillar_signal(opens, highs, lows, closes, volumes, atr_14)
    manip_blocked = detect_perp_manipulation_spike(opens, highs, lows, closes, volumes, atr_14)
    v23_reg = compute_v23_regime_arrays(
        opens, highs, lows, closes, volumes, atr_14, adx_14, reg["chop_14"], reg["ker_20"]
    )

    bayes_mem = BayesianSourceMemory(prior_strength=10.0)
    evo_ctrl = WeeklyEvolutionController(window_size=12)

    stats = {
        "bep_gate_blocked": 0,
        "vol_shock_entry_blocked": 0,
        "sideways_slot_capped": 0,
        "delayed_bep_used": 0,
        "immediate_bep_used": 0,
        "flash_shock_cut": 0,
        "flash_profit_lock": 0,
        "moss_reverse_cut": 0,
        "pyramid_slots_3_to_6": 0,
        "mid_runner_lock": 0,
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
        rc = int(v23_reg["regime_code"][i])  # 0=TREND, 1=SUPER_TREND, 2=SIDEWAYS, 3=VOL_SHOCK
        ar = float(v23_reg["atr_ratio"][i])
        vz = float(v23_reg["vol_z"][i])
        adv_long = bool(v23_reg["adverse_long_shock"][i])
        adv_short = bool(v23_reg["adverse_short_shock"][i])

        nxt_slots: list[dict[str, Any]] = []
        for s in slots:
            df_s = float(s["side"])
            is_adverse_shock = adv_long if s["side"] == 1 else adv_short
            closed = False
            reason = "SL"

            if (lows[i] <= s["cur_sl"]) if s["side"] == 1 else (highs[i] >= s["cur_sl"]):
                px = s["cur_sl"] * (1.0 - df_s * (sp_bps / 20_000.0))
                s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                s["rem"] = 0.0
                closed = True
                reason = "TP2_RUNNER" if s["tp2_hit"] else ("MID_LOCK" if s.get("mid_hit") else ("BEP" if s["bep_armed"] else "SL"))
            else:
                # Stage 1: +0.28R Partial + Smart Adaptive BEP (Immediate vs Delayed Retest Buffer)
                if not s["tp1_hit"] and ((highs[i] >= s["tp1"]) if s["side"] == 1 else (lows[i] <= s["tp1"])):
                    s["tp1_hit"] = True
                    q = min(s["rem"], 0.18)
                    px = s["tp1"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q

                    # Smart BEP Decision:
                    # Immediate True BEP if high-vol shock, sideways, elevated ATR, or weak/adverse flow.
                    # Healthy-Retest Delayed BEP (-0.30R buffer) ONLY in clean low-vol trend with aligned flow.
                    healthy_retest_env = (
                        rc in {0, 1}
                        and ar < 1.35
                        and vz < 1.8
                        and (df_s * cur_moss) >= 0.15
                        and not is_adverse_shock
                    )
                    if healthy_retest_env:
                        retest_sl = s["ent"] - df_s * 0.30 * s["rd"]
                        s["cur_sl"] = max(s["cur_sl"], retest_sl) if s["side"] == 1 else min(s["cur_sl"], retest_sl)
                        s["bep_pending"] = True
                        stats["delayed_bep_used"] += 1
                    else:
                        s["bep_armed"] = True
                        s["bep_pending"] = False
                        s["cur_sl"] = max(s["cur_sl"], s["bep"]) if s["side"] == 1 else min(s["cur_sl"], s["bep"])
                        stats["immediate_bep_used"] += 1

                # Stage 1b: Promote Delayed-BEP -> Full True BEP at +0.55R OR on any warning/adverse flow
                if s.get("bep_pending") and not s["bep_armed"]:
                    bep_confirm_px = s["ent"] + df_s * 0.55 * s["rd"]
                    reached_confirm = (highs[i] >= bep_confirm_px) if s["side"] == 1 else (lows[i] <= bep_confirm_px)
                    warning_trigger = is_adverse_shock or rc in {2, 3} or (df_s * cur_moss) < 0.0
                    if reached_confirm or warning_trigger:
                        s["bep_armed"] = True
                        s["bep_pending"] = False
                        s["cur_sl"] = max(s["cur_sl"], s["bep"]) if s["side"] == 1 else min(s["cur_sl"], s["bep"])

                # Stage 1.5 (v2.6): Pure Mid-Runner Profit Lock (+1.50R -> lock SL to +0.40R, 0% partial shaving)
                # Prevents +1.5R..+2.1R winners from falling all the way back to +0.08R BEP while keeping 100% size for +5R..+12R runners
                if s["rem"] > 1e-6 and not s.get("mid_hit") and not s["tp2_hit"]:
                    mid_px = s["ent"] + df_s * 1.50 * s["rd"]
                    if (highs[i] >= mid_px) if s["side"] == 1 else (lows[i] <= mid_px):
                        s["mid_hit"] = True
                        s["bep_armed"] = True
                        s["bep_pending"] = False
                        mid_lk = s["ent"] + df_s * 0.40 * s["rd"]
                        s["cur_sl"] = max(s["cur_sl"], mid_lk) if s["side"] == 1 else min(s["cur_sl"], mid_lk)
                        stats["mid_runner_lock"] += 1

                # Stage 2: TP2 Runner Lock (+1.0R floor)
                if s["rem"] > 1e-6 and not s["tp2_hit"] and ((highs[i] >= s["tp2"]) if s["side"] == 1 else (lows[i] <= s["tp2"])):
                    s["tp2_hit"] = True
                    s["bep_armed"] = True
                    s["bep_pending"] = False
                    q = min(s["rem"], 0.30)
                    px = s["tp2"] * (1.0 - df_s * (sp_bps / 20_000.0))
                    s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * q - (px * fee_r / s["rd"]) * q
                    s["rem"] -= q
                    lk = s["ent"] + df_s * 1.00 * s["rd"]
                    s["cur_sl"] = max(s["cur_sl"], lk) if s["side"] == 1 else min(s["cur_sl"], lk)

                # Pillar 4a: Flash-Crash / Adverse Volume-Shock Shield
                cur_unreal_r = df_s * (closes[i] - s["ent"]) / s["rd"]
                if is_adverse_shock and s["rem"] > 1e-6:
                    if not s["bep_armed"] and cur_unreal_r < -0.15:
                        px = closes[i] * (1.0 - df_s * (sp_bps / 20_000.0))
                        s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                        s["rem"] = 0.0
                        closed = True
                        reason = "FLASH_SHOCK_CUT"
                        stats["flash_shock_cut"] += 1
                    elif cur_unreal_r >= 0.45:
                        # Lock 55% of open profit immediately against cascading flash wick!
                        lock_px = s["ent"] + df_s * (0.55 * cur_unreal_r) * s["rd"]
                        s["cur_sl"] = max(s["cur_sl"], lock_px) if s["side"] == 1 else min(s["cur_sl"], lock_px)
                        s["bep_armed"] = True
                        s["bep_pending"] = False
                        stats["flash_profit_lock"] += 1

                # Pillar 4b: Moss Reverse-Signal Pre-SL Tightening
                if not closed and not s["bep_armed"] and s["rem"] > 1e-6 and (df_s * cur_moss) <= -0.45:
                    if cur_unreal_r < -0.25:
                        px = closes[i] * (1.0 - df_s * (sp_bps / 20_000.0))
                        s["r"] += (df_s * (px - s["ent"]) / s["rd"]) * s["rem"] - (px * fee_r / s["rd"]) * s["rem"]
                        s["rem"] = 0.0
                        closed = True
                        reason = "MOSS_REVERSE_CUT"
                        stats["moss_reverse_cut"] += 1

                # 8h Funding Rate
                if not closed and s["rem"] > 1e-6:
                    if asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        s["r"] -= (closes[i] * 0.00005 * cost_mult / s["rd"]) * s["rem"]

                # Uncapped Chandelier Runner trailing after TP2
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
                        cooldown_until = ts + timedelta(hours=18)
                        consec_sl = 0
                else:
                    consec_sl = 0
                closed_list.append(
                    V14Trade(
                        trade_id=s["id"],
                        horizon="V23_PYRAMID_1H",
                        asset=asset.value,
                        side="LONG" if s["side"] == 1 else "SHORT",
                        trigger_signal=s["sig"],
                        opened_at_utc=s["open_ts"],
                        closed_at_utc=ts,
                        entry_price=round(s["ent"], 6),
                        stop_loss=round(s["init_sl"], 6),
                        exit_reason=reason,
                        realized_r=round(s["r"], 3),
                        risk_pct=s["base_risk_tier"],
                        conviction_tier=s["conviction"],
                        entry_analysis=s["analysis"],
                    )
                )
            else:
                nxt_slots.append(s)
        slots = nxt_slots

        if cooldown_until is not None and ts < cooldown_until:
            continue
        if len(slots) >= max_slots or (i - last_bar) < 2:
            continue

        # Pillar 1 & 2: Regime & BEP-Gated 6x Pyramid Gate
        if rc == 3:  # VOL_SHOCK: never open new entries into flash-crash/news spike
            stats["vol_shock_entry_blocked"] += 1
            continue
        if rc == 2 and len(slots) >= 2:  # SIDEWAYS: cap max slots at 2
            stats["sideways_slot_capped"] += 1
            continue

        unbep_count = sum(1 for s in slots if not s["bep_armed"])
        if len(slots) >= max_unbep_slots and unbep_count >= max_unbep_slots:
            # BEP-Gated Pyramid: Slots 3..6 blocked until earlier slots are risk-free at BEP!
            stats["bep_gate_blocked"] += 1
            continue

        if asset == AssetSymbol.BTCUSDT and ts.weekday() >= 5 and float(adx_14[i]) < 24.0:
            continue
        if float(reg["chop_14"][i]) > 60.0 or float(reg["ker_20"][i]) < 0.20 or float(adx_14[i]) < 17.5:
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
        if len(slots) >= 2:
            stats["pyramid_slots_3_to_6"] += 1

        elite_ct = len(bull_elite if cand == 1 else bear_elite)
        strong_v23 = (cand * cur_moss) >= 0.25 and (cand * zz_b) >= 0.5 and avg_trust >= 1.05
        if len(agree_list) >= 3 or elite_ct >= 2 or (len(agree_list) >= 2 and strong_v23):
            tier_risk, conviction = 15.0, "ULTRA_HIGH"
        elif len(agree_list) >= 2 or strong_v23:
            tier_risk, conviction = 10.0, "HIGH"
        else:
            tier_risk, conviction = 6.0, "CONFIRMED"

        reg_lbl = {0: "TRENDING", 1: "SUPER_TREND", 2: "SIDEWAYS", 3: "VOL_SHOCK"}[rc]
        analysis_txt = (
            f"V23 {'LONG' if cand == 1 else 'SHORT'} [Slot {len(slots) + 1}/{max_slots}] @ {ent:.2f} | "
            f"Regime={reg_lbl} ATRx={ar:.2f} VolZ={vz:+.1f} | UnBEP={unbep_count}"
        )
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
                "mid_hit": False,
                "tp2_hit": False,
                "bep_armed": False,
                "bep_pending": False,
                "base_risk_tier": tier_risk,
                "conviction": conviction,
                "analysis": analysis_txt,
            }
        )
    return closed_list, stats
