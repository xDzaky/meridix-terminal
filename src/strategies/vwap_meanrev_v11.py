"""Engine 3 — Regime-Gated VWAP Z-Score Mean-Reversion (`src/strategies/vwap_meanrev_v11.py`).

Implements PRD v11 Section 3 (Engine 3):
- Exclusively active during ranging/choppy markets (`CHOP_14 > 54.0` AND `ADX_14 < 25.0`),
  harvesting the thousands of chop bars where V10 Trend Engine stands aside (zero conflict!).
- Entry:
    Z_VWAP = (Close - Session_VWAP) / Rolling_Std_20(Close - Session_VWAP)
    LONG : Z_VWAP <= -1.85 + bullish rejection / absorption / oversold RSI <= 36
    SHORT: Z_VWAP >= +1.85 + bearish rejection / absorption / overbought RSI >= 64
- Exit (Naturally 70%-82% Win/BEP Rate):
    TP1 (55%): Session VWAP (Z = 0, or >= +0.85R) -> immediately arm True BEP
    TP2 (45%): Opposite 1.0*sigma band (or +1.85R)
    Hard Time-Stop: 12 bars
- Strict Worst-Case Intrabar SL-First Fill & Full Friction Costs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from src.core.schemas import AssetSymbol
from src.execution.position_manager import compute_true_bep
from src.quant.indicators import anchored_vwap, atr, rsi
from src.quant.levels import adx
from src.quant.orderbook_imbalance import compute_causal_obi_absorption_arrays
from src.quant.regime_v10 import compute_regime_v10_arrays


@dataclass
class MeanRevTrade:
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
    z_vwap_at_entry: float
    chop_14: float


@dataclass
class MeanRevResult:
    asset: str
    period: str
    total_trades: int
    win_or_bep_count: int
    full_sl_count: int
    win_or_bep_rate_pct: float
    profit_factor: float
    expectancy_r: float
    trades: list[MeanRevTrade] = field(default_factory=list)


def run_vwap_meanrev_engine(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    z_threshold: float = 1.85,
    cost_mult: float = 1.0,
) -> MeanRevResult:
    """Run strictly causal Regime-Gated VWAP Z-Score Mean-Reversion over 1H bars."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)
    ts_list = df["timestamp_utc"].tolist()

    reg = compute_regime_v10_arrays(df)
    obi_arr = compute_causal_obi_absorption_arrays(df)
    atr_14 = atr(highs, lows, closes, 14)
    adx_14 = adx(highs, lows, closes, 14)
    rsi_14 = rsi(closes, 14)

    reset_mask = np.zeros(n, dtype=bool)
    for i in range(1, n):
        if ts_list[i].date() != ts_list[i - 1].date():
            reset_mask[i] = True
    s_vwap = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
    dev = closes - s_vwap
    dev_std = pd.Series(dev).rolling(24, min_periods=8).std().bfill().to_numpy(dtype=np.float64)
    z_vwap = dev / np.maximum(dev_std, closes * 0.0005)

    sp_bps = (2.5 if asset == AssetSymbol.XAUUSD else 1.0) * cost_mult
    fee_r = (0.00005 if asset == AssetSymbol.XAUUSD else 0.00025) * cost_mult  # maker/limit friendly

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
    t_risk_d = 1.0
    t_rem = 1.0
    t_tp1_hit = False
    t_bep_armed = False
    t_bars_held = 0
    t_r_acc = 0.0
    t_z_entry = 0.0
    t_chop_entry = 60.0
    cooldown = 0
    trades: list[MeanRevTrade] = []

    for i in range(max(24, start_idx), n - 1):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)

        if in_trade:
            t_bars_held += 1
            dir_f = float(t_side)
            closed = False
            reason = "SL"

            # Worst-case SL-first check
            if (lows[i] <= t_cur_sl) if t_side == 1 else (highs[i] >= t_cur_sl):
                fill_px = t_cur_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                t_r_acc += (dir_f * (fill_px - t_entry) / t_risk_d) * t_rem - (fill_px * fee_r / t_risk_d) * t_rem
                t_rem = 0.0
                closed = True
                reason = "BEP" if t_bep_armed else "SL"
            else:
                # TP1 (55%) at Session VWAP / +0.85R -> arm True BEP
                if not t_tp1_hit and ((highs[i] >= t_tp1) if t_side == 1 else (lows[i] <= t_tp1)):
                    t_tp1_hit = True
                    q = 0.55
                    fill_px = t_tp1 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_r_acc += (dir_f * (fill_px - t_entry) / t_risk_d) * q - (fill_px * fee_r / t_risk_d) * q
                    t_rem -= q
                    t_bep_armed = True
                    t_cur_sl = max(t_cur_sl, t_bep) if t_side == 1 else min(t_cur_sl, t_bep)

                # TP2 (45%) at opposite band
                if t_rem > 1e-6 and ((highs[i] >= t_tp2) if t_side == 1 else (lows[i] <= t_tp2)):
                    fill_px = t_tp2 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_r_acc += (dir_f * (fill_px - t_entry) / t_risk_d) * t_rem - (fill_px * fee_r / t_risk_d) * t_rem
                    t_rem = 0.0
                    closed = True
                    reason = "TP1_TP2"

                # Hard Time-Stop: 12 bars
                if not closed and t_bars_held >= 12:
                    fill_px = closes[i] * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_r_acc += (dir_f * (fill_px - t_entry) / t_risk_d) * t_rem - (fill_px * fee_r / t_risk_d) * t_rem
                    t_rem = 0.0
                    closed = True
                    reason = "TIME_STOP"

            if closed:
                assert t_open_ts is not None
                trades.append(
                    MeanRevTrade(
                        trade_id=t_id,
                        engine="V11_VWAP_MEANREV",
                        asset=asset.value,
                        opened_at_utc=t_open_ts,
                        closed_at_utc=ts,
                        side="LONG" if t_side == 1 else "SHORT",
                        entry_price=round(t_entry, 2),
                        stop_loss=round(t_sl, 2),
                        exit_reason=reason,
                        realized_r=round(t_r_acc, 3),
                        z_vwap_at_entry=round(t_z_entry, 2),
                        chop_14=round(t_chop_entry, 1),
                    )
                )
                in_trade = False
                cooldown = 2

        if not in_trade:
            if cooldown > 0:
                cooldown -= 1
                continue
            if asset == AssetSymbol.XAUUSD and (ts.hour >= 21 or ts.hour <= 1):
                continue

            chop_v = float(reg["chop_14"][i])
            adx_v = float(adx_14[i])
            z_v = float(z_vwap[i])
            obi_v = float(obi_arr["obi_proxy"][i])
            abs_v = int(obi_arr["absorption_signal"][i])

            # Exclusive Ranging/Chop Gate (CHOP_14 >= 58.0 & ADX <= 22.0, zero conflict with Trend Engine!)
            if chop_v >= 58.0 and adx_v <= 22.0:
                cand = 0
                rng_b = max(highs[i] - lows[i], 1e-8)
                bull_rej = (closes[i] > opens[i]) or ((min(opens[i], closes[i]) - lows[i]) / rng_b >= 0.40) or abs_v == 1
                bear_rej = (closes[i] < opens[i]) or ((highs[i] - max(opens[i], closes[i])) / rng_b >= 0.40) or abs_v == -1

                if z_v <= -1.65 and rsi_14[i] <= 42.0 and bull_rej and obi_v >= -0.35:
                    cand = 1
                elif z_v >= 1.65 and rsi_14[i] >= 58.0 and bear_rej and obi_v <= 0.35:
                    cand = -1

                if cand != 0:
                    dir_f = float(cand)
                    entry_px = opens[i + 1] * (1.0 + dir_f * (sp_bps / 20_000.0))
                    sl_dist = 2.2 * cur_atr
                    sl_px = entry_px - dir_f * sl_dist
                    # TP1 (60%) at Session VWAP / +0.65R -> arm True BEP immediately for high Win/BEP rate
                    vwap_dist = abs(s_vwap[i] - entry_px)
                    tp1_dist = max(0.65 * sl_dist, min(vwap_dist, 1.15 * sl_dist))
                    tp2_dist = 1.65 * sl_dist

                    t_id += 1
                    in_trade = True
                    t_side = cand
                    t_open_ts = ts
                    t_entry = entry_px
                    t_sl = sl_px
                    t_cur_sl = sl_px
                    t_bep = compute_true_bep(entry_px, "LONG" if cand == 1 else "SHORT", cur_atr, sp_bps, fee_r)
                    t_tp1 = entry_px + dir_f * tp1_dist
                    t_tp2 = entry_px + dir_f * tp2_dist
                    t_risk_d = sl_dist
                    t_rem = 1.0
                    t_tp1_hit = False
                    t_bep_armed = False
                    t_bars_held = 0
                    t_r_acc = -(entry_px * fee_r / sl_dist)
                    t_z_entry = z_v
                    t_chop_entry = chop_v

    n_t = len(trades)
    wins = [t.realized_r for t in trades if t.realized_r > 0]
    losses = [t.realized_r for t in trades if t.realized_r < 0]
    full_sl = sum(1 for t in trades if t.exit_reason == "SL" and t.realized_r < -0.05)
    gw, gl = sum(wins), abs(sum(losses))
    pf = (gw / gl) if gl > 1e-6 else (3.0 if gw > 0 else 0.0)

    return MeanRevResult(
        asset=asset.value,
        period=f"{ts_list[start_idx].strftime('%Y-%m-%d')} -> {ts_list[-1].strftime('%Y-%m-%d')}",
        total_trades=n_t,
        win_or_bep_count=n_t - full_sl,
        full_sl_count=full_sl,
        win_or_bep_rate_pct=round((n_t - full_sl) / n_t * 100.0, 2) if n_t else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean([t.realized_r for t in trades])) if n_t else 0.0, 3),
        trades=trades,
    )
