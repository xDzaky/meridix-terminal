"""V12 Mentor-Stack Cycle & Wall Sniper Engine (`src/strategies/v12_cycle_wall_sniper.py`).

Implements PRD v12 Sections 3 & 4:
Combines the proven V10 SMC/Regime edge with all 4 Mentor-Stack V12 pillars:
1. Bob Loukas Cycle Theory (`cycle_theory.py`):
   - Blocks swing/breakout LONGS during `IsFailedCycle` (Left-Translated bearish warning).
   - Blocks late-cycle SHORTS when `in_dcl_timing_band` & prolonged Extreme Fear.
2. Multi-Exchange Large Limit Order Walls (`large_orderbook_walls.py`):
   - Wall-Shield SL placement behind nearest HVN Bid/Ask Wall.
   - TP2 Front-Running `0.25%` ahead of opposing Mega-Wall.
3. Intermarket Leaders (`intermarket_v12.py`):
   - SP500 + DXY Risk-Off Sync filter & DXY Exhaustion `1.25x` Green-Light multiplier.
   - Prolonged Fear (`>= 21 days`) Contrarian Bottom qualification.
4. Accumulation Base + Final Sweep (`accumulation_base.py`) + High-Win-Rate Exit:
   - Mode `SNIPER_HIGH_WR`: `TP1 50% @ +0.85R -> True BEP`, `TP2 30% @ Front-Run Wall / +2.10R`, `20%` Runner
     (targets `70%–80%` Win/BEP Rate & `<= 30%` Full SL Rate without negative-skew blowup!).
   - Mode `TREND_RUNNER`: `TP1 20% @ +1.40R -> True BEP`, `TP2 35% @ Front-Run Wall / +3.00R`, `45%` Uncapped Runner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

import numpy as np
import pandas as pd

from src.backtest.v8_smc_mtf_runner import score_v8_institutional_bonus
from src.core.schemas import AssetSymbol
from src.execution.limit_poi_entry import compute_limit_poi_price, simulate_limit_order_fill
from src.execution.position_manager import compute_true_bep
from src.ingestion.large_orderbook_walls import apply_wall_aware_sl_tp, compute_causal_hvn_walls
from src.quant.accumulation_base import detect_accumulation_base_and_sweep
from src.quant.cycle_theory import project_cycle_theory_to_ltf
from src.quant.indicators import anchored_vwap, atr, ema, supertrend
from src.quant.intermarket_v12 import project_intermarket_v12_to_ltf
from src.quant.levels import adx
from src.quant.price_action import compute_weighted_confluence_points, detect_candlestick_pattern
from src.quant.regime import chandelier_exit
from src.quant.regime_v10 import DirectionalStreakBrake, compute_regime_v10_arrays
from src.quant.smc_ict_volume import compute_mtf_htf_alignment, compute_smc_ict_volume_features

V12SubMode = Literal["SNIPER_HIGH_WR", "TREND_RUNNER"]


@dataclass
class V12Trade:
    trade_id: int
    engine: str
    asset: str
    opened_at_utc: datetime
    closed_at_utc: datetime
    side: str
    entry_price: float
    stop_loss: float
    exit_reason: str
    realized_r: float
    risk_pct: float
    cycle_day: int
    wall_front_ran: bool
    used_limit_poi: bool


@dataclass
class V12EngineResult:
    asset: str
    sub_mode: V12SubMode
    total_trades: int
    win_or_bep_count: int
    full_sl_count: int
    win_or_bep_rate_pct: float
    full_sl_rate_pct: float
    profit_factor: float
    expectancy_r: float
    blocked_failed_cycle: int
    blocked_risk_off_or_knife: int
    wall_tp_front_runs: int
    limit_poi_fills: int
    trades: list[V12Trade] = field(default_factory=list)


def run_v12_cycle_wall_engine(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    macro_arr: np.ndarray,
    sub_mode: V12SubMode = "SNIPER_HIGH_WR",
    use_limit_poi: bool = True,
    cost_mult: float = 1.0,
    smc_feats: dict[str, np.ndarray] | None = None,
    mtf_feats: dict[str, np.ndarray] | None = None,
    reg_feats: dict[str, np.ndarray] | None = None,
    cyc_feats: dict[str, np.ndarray] | None = None,
    wall_feats: dict[str, np.ndarray] | None = None,
    im_feats: dict[str, np.ndarray] | None = None,
    acc_feats: dict[str, np.ndarray] | None = None,
) -> V12EngineResult:
    """Run V12 Mentor-Stack Engine on 100% Pure Real 1H bars (strictly causal, SL-first intrabar)."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)
    ts_list = df["timestamp_utc"].tolist()

    feats = smc_feats if smc_feats is not None else compute_smc_ict_volume_features(df)
    mtf = mtf_feats if mtf_feats is not None else compute_mtf_htf_alignment(df)
    reg = reg_feats if reg_feats is not None else compute_regime_v10_arrays(df)
    cyc = cyc_feats if cyc_feats is not None else project_cycle_theory_to_ltf(df, asset)
    walls = wall_feats if wall_feats is not None else compute_causal_hvn_walls(df)
    im = im_feats if im_feats is not None else project_intermarket_v12_to_ltf(df["timestamp_utc"])
    acc = acc_feats if acc_feats is not None else detect_accumulation_base_and_sweep(df, asset)

    atr_14 = atr(highs, lows, closes, 14)
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    adx_14 = adx(highs, lows, closes, 14)
    st_line, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    ce_long, ce_short = chandelier_exit(highs, lows, closes, period=22, multiplier=2.8)

    reset_mask = np.zeros(n, dtype=bool)
    for k in range(1, n):
        if ts_list[k].date() != ts_list[k - 1].date():
            reset_mask[k] = True
    vwap_arr = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
    vol_sma = pd.Series(vols).rolling(20, min_periods=1).mean().to_numpy(dtype=np.float64)

    streak_brake = DirectionalStreakBrake(freeze_hours=48)
    trades: list[V12Trade] = []

    blocked_cycle = 0
    blocked_im_knife = 0
    wall_front_runs = 0
    limit_fills = 0

    in_trade = False
    t_id = 0
    t_side = 1
    t_open_ts: datetime | None = None
    t_entry = 0.0
    t_sl = 0.0
    t_cur_sl = 0.0
    t_bep = 0.0
    t_tp1 = 0.0
    t_tp2 = 0.0
    t_tp1_pct = 0.50 if sub_mode == "SNIPER_HIGH_WR" else 0.20
    t_tp2_pct = 0.30 if sub_mode == "SNIPER_HIGH_WR" else 0.35
    t_risk_d = 1.0
    t_rem = 1.0
    t_tp1_hit = False
    t_tp2_hit = False
    t_bep_armed = False
    t_r_acc = 0.0
    t_risk_pct = 1.00 if sub_mode == "SNIPER_HIGH_WR" else 0.90
    t_cyc_day = 15
    t_front_ran = False
    t_used_limit = False
    cooldown = 0
    active_from_bar = -1

    def friction(hour: int, is_maker: bool) -> tuple[float, float]:
        if asset == AssetSymbol.XAUUSD:
            sp = (1.5 if is_maker else 2.5) * cost_mult * (3.0 if hour == 21 else 1.0)
            return sp, 0.00005 * cost_mult
        sp = (0.4 if is_maker else 1.0) * cost_mult
        return sp, (0.0002 if is_maker else 0.0004) * cost_mult

    for i in range(max(200, start_idx), n - 1):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        sp_bps, fee_r = friction(ts.hour, is_maker=t_used_limit)

        if in_trade and i >= active_from_bar:
            dir_f = float(t_side)
            closed = False
            reason = "SL"

            # Strict worst-case intrabar SL-first fill
            if (lows[i] <= t_cur_sl) if t_side == 1 else (highs[i] >= t_cur_sl):
                fill_px = t_cur_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                t_r_acc += (dir_f * (fill_px - t_entry) / t_risk_d) * t_rem - (fill_px * fee_r / t_risk_d) * t_rem
                t_rem = 0.0
                closed = True
                reason = "TP1_TP2" if t_tp2_hit else ("BEP" if t_bep_armed else "SL")
            else:
                # TP1 -> Fast True BEP Lock
                if not t_tp1_hit and ((highs[i] >= t_tp1) if t_side == 1 else (lows[i] <= t_tp1)):
                    t_tp1_hit = True
                    q = min(t_rem, t_tp1_pct)
                    fill_px = t_tp1 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_r_acc += (dir_f * (fill_px - t_entry) / t_risk_d) * q - (fill_px * fee_r / t_risk_d) * q
                    t_rem = max(0.0, t_rem - q)
                    t_bep_armed = True
                    t_cur_sl = max(t_cur_sl, t_bep) if t_side == 1 else min(t_cur_sl, t_bep)

                # TP2 (Front-Ran Opposing Wall) -> Lock profit
                if t_rem > 1e-6 and not t_tp2_hit and ((highs[i] >= t_tp2) if t_side == 1 else (lows[i] <= t_tp2)):
                    t_tp2_hit = True
                    q = min(t_rem, t_tp2_pct)
                    fill_px = t_tp2 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_r_acc += (dir_f * (fill_px - t_entry) / t_risk_d) * q - (fill_px * fee_r / t_risk_d) * q
                    t_rem = max(0.0, t_rem - q)
                    lock_mult = 1.00 if sub_mode == "SNIPER_HIGH_WR" else 1.40
                    lock_px = t_entry + dir_f * lock_mult * t_risk_d
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)

                # Overnight swap / funding
                if not closed and t_rem > 1e-6:
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        t_r_acc -= (closes[i] * 0.00008 * cost_mult / t_risk_d) * t_rem
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        t_r_acc -= (closes[i] * 0.00005 * cost_mult / t_risk_d) * t_rem

                # Uncapped Runner Trail after TP2
                if not closed and t_tp2_hit:
                    cand = float(st_line[i]) if asset == AssetSymbol.XAUUSD else float(ce_long[i] if t_side == 1 else ce_short[i])
                    if (t_side == 1 and cand < closes[i] and cand > t_cur_sl) or (
                        t_side == -1 and cand > closes[i] and cand < t_cur_sl
                    ):
                        t_cur_sl = cand

            if closed:
                is_full_sl = reason == "SL" and t_r_acc < -0.10
                streak_brake.record_trade_outcome(t_side, is_full_sl, ts)
                assert t_open_ts is not None
                trades.append(
                    V12Trade(
                        trade_id=t_id,
                        engine=f"V12_{sub_mode}",
                        asset=asset.value,
                        opened_at_utc=t_open_ts,
                        closed_at_utc=ts,
                        side="LONG" if t_side == 1 else "SHORT",
                        entry_price=round(t_entry, 2),
                        stop_loss=round(t_sl, 2),
                        exit_reason=reason,
                        realized_r=round(t_r_acc, 3),
                        risk_pct=t_risk_pct,
                        cycle_day=t_cyc_day,
                        wall_front_ran=t_front_ran,
                        used_limit_poi=t_used_limit,
                    )
                )
                in_trade = False
                cooldown = 2

        if not in_trade:
            if cooldown > 0:
                cooldown -= 1
                continue
            if asset == AssetSymbol.XAUUSD and 21 <= ts.hour <= 22:
                continue

            chop_v = float(reg["chop_14"][i])
            ker_v = float(reg["ker_20"][i])
            if chop_v > 61.8 or ker_v < 0.22:
                continue

            w_vwap = float(reg["weekly_vwap"][i])
            atr_spk = float(reg["atr_spike_ratio"][i])
            mac = float(macro_arr[i])
            d1_tr = float(mtf["d1_trend"][i])
            h4_tr = float(mtf["h4_trend"][i])
            h4_st = float(mtf["h4_st_dir"][i])
            h4_pd = float(mtf["h4_pd_ratio"][i])
            ltf_pd = float(feats["pd_ratio"][i])
            rvol = float(vols[i] / max(vol_sma[i], 1e-6))

            htf_bull = closes[i] > e50[i] and e50[i] > e200[i]
            htf_bear = closes[i] < e50[i] and e50[i] < e200[i]
            htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if closes[i] > e50[i] else -0.35))

            cand_side = 0
            if asset == AssetSymbol.XAUUSD:
                if 7 <= ts.hour <= 17 and adx_14[i] >= 18.0:
                    cand_side = 1 if (htf_bias > 0 and st_dir[i] > 0) else (-1 if (htf_bias < 0 and st_dir[i] < 0) else 0)
            else:
                if adx_14[i] >= 18.0:
                    if closes[i] > w_vwap and h4_tr > 0.15 and st_dir[i] > 0 and d1_tr >= -0.10:
                        cand_side = 1
                    elif closes[i] < w_vwap and h4_tr < -0.15 and st_dir[i] < 0 and d1_tr <= 0.10:
                        cand_side = -1

            if cand_side == 0:
                continue

            # V12 Mentor Pillar 1: Bob Loukas Cycle Theory Gate
            is_failed_cyc = bool(cyc["is_failed_cycle"][i])
            in_dcl_band = bool(cyc["in_dcl_timing_band"][i])
            contrarian_bot = bool(im["contrarian_bottom_qualified"][i])
            if cand_side == 1 and is_failed_cyc and not bool(acc["accumulation_sweep_long"][i]):
                blocked_cycle += 1
                continue
            if cand_side == -1 and in_dcl_band and contrarian_bot:
                blocked_cycle += 1
                continue

            # V12 Mentor Pillar 3 & 4: Intermarket SP500+DXY Risk-Off & Falling-Knife Blocker
            if cand_side == 1 and (bool(im["sp500_dxy_risk_off"][i]) or bool(acc["falling_knife_block"][i])):
                blocked_im_knife += 1
                continue

            # V10 Weekly VWAP + Hard 1D Alignment + 48h Streak Brake
            if (cand_side == 1 and d1_tr < -0.25) or (cand_side == -1 and d1_tr > 0.25):
                continue
            if streak_brake.is_blocked(cand_side, ts, has_fresh_4h_bos=(feats["bos_dir"][i] == cand_side)):
                continue

            key_lvls = {
                "VWAP": float(vwap_arr[i]),
                "W_VWAP": w_vwap,
                "POC": float(feats["vp_poc"][i]),
                "BID_WALL": None if np.isnan(walls["nearest_bid_wall"][i]) else float(walls["nearest_bid_wall"][i]),
                "ASK_WALL": None if np.isnan(walls["nearest_ask_wall"][i]) else float(walls["nearest_ask_wall"][i]),
            }
            c_sig = detect_candlestick_pattern(
                opens[i], highs[i], lows[i], closes[i],
                opens[i - 1], highs[i - 1], lows[i - 1], closes[i - 1],
                highs[i - 2], lows[i - 2],
                atr_14=cur_atr, rvol=rvol, key_levels=key_lvls,
            )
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
                meta_prob_win=0.68,
            )
            inst_b, _ = score_v8_institutional_bonus(
                side=cand_side, asset=asset, htf_d1_trend=d1_tr, htf_h4_trend=h4_tr, h4_st_dir=h4_st,
                struct_bias=int(feats["struct_bias"][i]), bos_dir=int(feats["bos_dir"][i]),
                choch_dir=int(feats["choch_dir"][i]), in_poi=in_p,
                liq_swept=int(feats["ssl_swept"][i] if cand_side == 1 else feats["bsl_swept"][i]),
                idm_swept=int(feats["idm_swept_bull"][i] if cand_side == 1 else feats["idm_swept_bear"][i]),
                pd_ratio=ltf_pd, h4_pd_ratio=h4_pd, close_px=float(closes[i]),
                vp_poc=float(feats["vp_poc"][i]), vp_val=float(feats["vp_val"][i]), vp_vah=float(feats["vp_vah"][i]),
                vsa_score=float(feats["vsa_score"][i]), cvd_norm=float(feats["cvd_norm"][i]),
                cvd_div=int(feats["cvd_div"][i]), mom_div=int(feats["mom_div"][i]),
                killzone_score=float(feats["killzone_score"][i]), atr_14=cur_atr,
            )
            req_base = 63.0 if asset == AssetSymbol.XAUUSD else 60.0
            req_inst = 6.0 if asset == AssetSymbol.XAUUSD else 5.0
            if base_pts < req_base or inst_b < req_inst:
                continue

            # Optional Passive Limit-Order POI Entry (TTL = 3 bars)
            used_lim = False
            fill_bar = i + 1
            dir_f = float(cand_side)
            if use_limit_poi:
                fvg_lo = float(feats["bull_fvg_lo"][i] if cand_side == 1 else feats["bear_fvg_lo"][i])
                fvg_hi = float(feats["bull_fvg_hi"][i] if cand_side == 1 else feats["bear_fvg_hi"][i])
                lim_px = compute_limit_poi_price(cand_side, highs[i], lows[i], closes[i], cur_atr, fvg_lo, fvg_hi, retrace_frac=0.30)
                lim_res = simulate_limit_order_fill(cand_side, lim_px, opens, highs, lows, i, cur_atr, ttl_bars=3)
                if lim_res.filled:
                    entry_px = lim_res.fill_price
                    fill_bar = lim_res.fill_bar_idx
                    used_lim = True
                    limit_fills += 1
                else:
                    # Fallback skip runaway fakeout in SNIPER_HIGH_WR; market entry in TREND_RUNNER
                    if sub_mode == "SNIPER_HIGH_WR":
                        continue
                    sp_m, _ = friction(ts.hour, is_maker=False)
                    entry_px = opens[i + 1] * (1.0 + dir_f * (sp_m / 20_000.0))
            else:
                sp_m, _ = friction(ts.hour, is_maker=False)
                entry_px = opens[i + 1] * (1.0 + dir_f * (sp_m / 20_000.0))

            # V12 Mentor Pillar 2: Wall-Shield SL & TP2 Front-Running Opposing Wall
            base_sl_mult = 2.4 if (atr_spk > 1.8 or (asset == AssetSymbol.XAUUSD and cur_atr / closes[i] >= 0.0028)) else 2.1
            base_sl_d = base_sl_mult * cur_atr
            tp1_r = 0.85 if sub_mode == "SNIPER_HIGH_WR" else 1.40
            tp2_r = 2.15 if sub_mode == "SNIPER_HIGH_WR" else 3.00
            base_tp2_px = entry_px + dir_f * tp2_r * base_sl_d

            sl_dist, tp2_px, front_ran = apply_wall_aware_sl_tp(
                side=cand_side,
                entry_px=entry_px,
                base_sl_dist=base_sl_d,
                base_tp2_px=base_tp2_px,
                atr_14=cur_atr,
                nearest_bid_wall=float(walls["nearest_bid_wall"][i]),
                nearest_ask_wall=float(walls["nearest_ask_wall"][i]),
            )
            if front_ran:
                wall_front_runs += 1

            sp_e, fee_e = friction(ts.hour, is_maker=used_lim)
            dxy_mult = 1.25 if (cand_side == 1 and bool(im["dxy_exhaustion_greenlight"][i])) else 1.0

            t_id += 1
            in_trade = True
            t_side = cand_side
            t_open_ts = ts_list[fill_bar].to_pydatetime() if isinstance(ts_list[fill_bar], pd.Timestamp) else ts_list[fill_bar]
            t_entry = entry_px
            t_sl = entry_px - dir_f * sl_dist
            t_cur_sl = t_sl
            t_bep = compute_true_bep(entry_px, "LONG" if cand_side == 1 else "SHORT", cur_atr, sp_e, fee_e)
            t_tp1 = entry_px + dir_f * tp1_r * sl_dist
            t_tp2 = tp2_px
            t_risk_d = sl_dist
            t_rem = 1.0
            t_tp1_hit = False
            t_tp2_hit = False
            t_bep_armed = False
            t_r_acc = -(entry_px * fee_e / sl_dist)
            t_risk_pct = round((1.00 if sub_mode == "SNIPER_HIGH_WR" else 0.90) * dxy_mult, 3)
            t_cyc_day = int(cyc["day_of_cycle"][i])
            t_front_ran = front_ran
            t_used_limit = used_lim
            active_from_bar = fill_bar + 1  # Never fill TP on same bar as limit fill!

    n_t = len(trades)
    full_sl = sum(1 for t in trades if t.exit_reason == "SL" and t.realized_r < -0.10)
    wins = [t.realized_r for t in trades if t.realized_r > 0]
    losses = [t.realized_r for t in trades if t.realized_r < 0]
    gw, gl = sum(wins), abs(sum(losses))
    pf = (gw / gl) if gl > 1e-6 else (5.0 if gw > 0 else 0.0)

    return V12EngineResult(
        asset=asset.value,
        sub_mode=sub_mode,
        total_trades=n_t,
        win_or_bep_count=n_t - full_sl,
        full_sl_count=full_sl,
        win_or_bep_rate_pct=round((n_t - full_sl) / n_t * 100.0, 2) if n_t else 0.0,
        full_sl_rate_pct=round(full_sl / n_t * 100.0, 2) if n_t else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean([t.realized_r for t in trades])) if n_t else 0.0, 3),
        blocked_failed_cycle=blocked_cycle,
        blocked_risk_off_or_knife=blocked_im_knife,
        wall_tp_front_runs=wall_front_runs,
        limit_poi_fills=limit_fills,
        trades=trades,
    )
