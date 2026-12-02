"""2026 YTD Fundamental + Multi-Timeframe (4H/1H/15m/5m) Staged-Profit Backtester (`src/backtest/ytd_mtf_runner.py`).

Implements:
- Staged Profit Ladder:
    - Profit 1 (TP1 @ +1.0R): Close 30%, arm True BEP on remaining 70%
    - Profit 2 (TP2 @ +2.2R): Close 30%, lock SL at +1.1R on remaining 40%
    - Profit 3 (TP3 @ +3.8R): Close 20%, lock SL at +2.4R on remaining 20%
    - Uncapped Runner (20%): Trailed by SuperTrend(10,3) / 2.5*ATR with NO upper TP cap
- Risk-Free Trend Pyramiding (up to 2 add-on slices when core is BEP/TP2 risk-free & MTF aligns)
- Fundamental FRED PIT + Technical 4H -> 1H -> 15m -> 5m Cascade (`quant_alpha_v4.py`)
- Combined XAU/USD + BTC/USDT Portfolio Compounding (IDR & USD)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from src.core.schemas import AssetSymbol
from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake
from src.execution.position_manager import compute_true_bep
from src.quant.quant_alpha_v4 import compute_mtf_fundamental_technical_bundle


@dataclass
class StagedPosition:
    trade_id: int
    asset: AssetSymbol
    side: Literal["LONG", "SHORT"]
    entry_time: datetime
    entry_price: float
    current_sl: float
    bep_price: float
    tp1_price: float
    tp2_price: float
    tp3_price: float
    initial_risk_dist: float
    initial_units: float
    remaining_units: float
    fee_rate: float
    spread_bps: float
    tp1_hit: bool = False
    tp2_hit: bool = False
    tp3_hit: bool = False
    bep_armed: bool = False
    pyramids_added: int = 0
    bars_held: int = 0
    peak_price: float = 0.0
    max_r: float = 0.0
    realized_gross_usd: float = 0.0
    realized_fees_usd: float = 0.0
    funding_usd: float = 0.0
    exit_reason: str = "SL"
    closed: bool = False

    @property
    def direction(self) -> float:
        return 1.0 if self.side == "LONG" else -1.0


@dataclass
class YTDBacktestResult:
    asset: str
    period: str
    bars_evaluated: int
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    pyramids_executed: int
    win_rate_pct: float
    bep_rate_pct: float
    tp1_count: int
    tp2_count: int
    tp3_count: int
    runner_exits: int
    max_trade_r: float
    profit_factor: float
    expectancy_r: float
    max_drawdown_pct: float
    rank_ic: float
    monthly_returns: dict[str, float] = field(default_factory=dict)
    daily_equity_usd: dict[str, float] = field(default_factory=dict)


def _friction(asset: AssetSymbol, ts: datetime) -> tuple[float, float]:
    if asset == AssetSymbol.XAUUSD:
        sp = 3.0 * (3.0 if ts.hour == 21 else 1.0)
        return sp, 0.00005
    return 1.0, 0.0004


def run_ytd_mtf_backtest(
    asset: AssetSymbol,
    start_date: str = "2026-01-01",
    end_date: str = "2026-12-02",
    initial_balance_idr: float = 10_000_000.0,
    usd_idr_rate: float = 16_000.0,
    base_risk_pct: float = 1.5,
    enable_pyramiding: bool = True,
    max_leverage: float = 20.0,
    data_lake: HistoricalDataLake | None = None,
) -> YTDBacktestResult:
    """Run causal 2026 YTD Fundamental + 4H/1H/15m/5m Staged-Profit backtest."""
    lake = data_lake or get_data_lake()
    # Load 1H canonical bars (includes 2025-11 warmup so 200-EMA & 4H/1H indicators are warm on Jan 1 2026)
    warmup_start = "2025-10-15"
    df_full, _ = lake.load_dataframe(asset, timeframe="1h", start_date=warmup_start, end_date=end_date)
    bundle = compute_mtf_fundamental_technical_bundle(df_full, asset)

    ts_all = df_full["timestamp_utc"].tolist()
    opens = df_full["open"].to_numpy(dtype=np.float64)
    highs = df_full["high"].to_numpy(dtype=np.float64)
    lows = df_full["low"].to_numpy(dtype=np.float64)
    closes = df_full["close"].to_numpy(dtype=np.float64)

    eval_start_ts = pd.Timestamp(start_date, tz="UTC")
    start_idx = 0
    for idx, t in enumerate(ts_all):
        if t >= eval_start_ts:
            start_idx = max(idx, 120)
            break

    n = len(df_full)
    init_usd = initial_balance_idr / usd_idr_rate
    equity_usd = init_usd
    peak_usd = init_usd
    max_dd_pct = 0.0

    pos: StagedPosition | None = None
    cooldown = 0
    trade_id = 1
    base_sl_mult = 2.8 if asset == AssetSymbol.XAUUSD else 2.1

    trade_rs: list[float] = []
    trade_pnls: list[float] = []
    bep_hits = 0
    tp1_hits = 0
    tp2_hits = 0
    tp3_hits = 0
    runner_exits = 0
    pyramids_total = 0
    daily_eq: dict[str, float] = {}
    monthly_start: dict[str, float] = {}
    monthly_end: dict[str, float] = {}

    def close_slice(p: StagedPosition, qty: float, price: float, ts: datetime, reason: str, final: bool) -> None:
        q = min(p.remaining_units, max(0.0, qty))
        if q <= 1e-12:
            return
        sp, fee = _friction(p.asset, ts)
        fill = price * (1.0 - p.direction * (sp / 20_000.0))
        p.realized_gross_usd += p.direction * (fill - p.entry_price) * q
        p.realized_fees_usd += fill * q * fee
        p.remaining_units = max(0.0, p.remaining_units - q)
        if final or p.remaining_units <= 1e-9:
            p.remaining_units = 0.0
            p.closed = True
            p.exit_reason = reason

    for i in range(start_idx, n):
        ts = ts_all[i].to_pydatetime() if isinstance(ts_all[i], pd.Timestamp) else ts_all[i]
        cur_atr = max(float(bundle.atr_14[i]), closes[i] * 0.001)
        cur_st = float(bundle.st_line[i]) if bundle.st_line[i] > 0 else None
        day_k = ts.strftime("%Y-%m-%d")
        mon_k = ts.strftime("%Y-%m")
        if mon_k not in monthly_start:
            monthly_start[mon_k] = equity_usd

        # 1. Step active staged position
        if pos is not None:
            is_long = pos.side == "LONG"
            fav = highs[i] if is_long else lows[i]
            pos.peak_price = max(pos.peak_price, fav) if is_long else min(pos.peak_price, fav)
            cur_r = pos.direction * (pos.peak_price - pos.entry_price) / pos.initial_risk_dist
            pos.max_r = max(pos.max_r, cur_r)

            # Worst-case intrabar check: SL checked BEFORE TP
            sl_hit = (lows[i] <= pos.current_sl) if is_long else (highs[i] >= pos.current_sl)
            if sl_hit:
                if pos.tp3_hit or pos.tp2_hit:
                    reason = "RUNNER_TRAIL"
                elif pos.bep_armed:
                    reason = "BEP"
                else:
                    reason = "SL"
                close_slice(pos, pos.remaining_units, pos.current_sl, ts, reason, final=True)
            else:
                # Profit 1 (TP1 @ +1.0R -> 30% close + True BEP)
                if not pos.tp1_hit and ((highs[i] >= pos.tp1_price) if is_long else (lows[i] <= pos.tp1_price)):
                    pos.tp1_hit = True
                    pos.bep_armed = True
                    close_slice(pos, pos.initial_units * 0.30, pos.tp1_price, ts, "TP1", final=False)
                    pos.current_sl = max(pos.current_sl, pos.bep_price) if is_long else min(pos.current_sl, pos.bep_price)

                # Profit 2 (TP2 @ +2.2R -> 30% close + Lock +1.1R)
                if not pos.closed and not pos.tp2_hit and ((highs[i] >= pos.tp2_price) if is_long else (lows[i] <= pos.tp2_price)):
                    pos.tp2_hit = True
                    close_slice(pos, pos.initial_units * 0.30, pos.tp2_price, ts, "TP2", final=False)
                    lock_1 = pos.entry_price + pos.direction * 1.10 * pos.initial_risk_dist
                    pos.current_sl = max(pos.current_sl, lock_1) if is_long else min(pos.current_sl, lock_1)

                # Profit 3 (TP3 @ +3.8R -> 20% close + Lock +2.4R; remaining 20% UNCAPPED RUNNER)
                if not pos.closed and not pos.tp3_hit and ((highs[i] >= pos.tp3_price) if is_long else (lows[i] <= pos.tp3_price)):
                    pos.tp3_hit = True
                    close_slice(pos, pos.initial_units * 0.20, pos.tp3_price, ts, "TP3", final=False)
                    lock_2 = pos.entry_price + pos.direction * 2.40 * pos.initial_risk_dist
                    pos.current_sl = max(pos.current_sl, lock_2) if is_long else min(pos.current_sl, lock_2)

                # Uncapped Runner Trailing Stop (after TP2 or TP3)
                if not pos.closed and (pos.tp2_hit or pos.tp3_hit):
                    trail_mult = 2.6 if bundle.hurst[i] >= 0.52 else 2.0
                    atr_trail = pos.peak_price - pos.direction * trail_mult * cur_atr
                    cand = atr_trail
                    if cur_st is not None:
                        if is_long and cur_st < closes[i]:
                            cand = max(cand, cur_st)
                        elif not is_long and cur_st > closes[i]:
                            cand = min(cand, cur_st)
                    pos.current_sl = max(pos.current_sl, cand) if is_long else min(pos.current_sl, cand)

                # Risk-Free Trend Pyramiding (add 0.50x continuation slice once core is risk-free at BEP in strong trend!)
                if (
                    enable_pyramiding
                    and not pos.closed
                    and pos.bep_armed
                    and pos.pyramids_added < 2
                    and cur_r >= (1.6 + 1.2 * pos.pyramids_added)
                    and bundle.hurst[i] >= 0.51
                    and bundle.adx_14[i] >= 24.0
                ):
                    aligned_cont = (
                        (is_long and bundle.composite_v4[i] >= 0.34 and bundle.bias_4h[i] > 0.25 and bundle.bias_1h[i] > 0.20)
                        or (not is_long and bundle.composite_v4[i] <= -0.34 and bundle.bias_4h[i] < -0.25 and bundle.bias_1h[i] < -0.20)
                    )
                    if aligned_cont:
                        add_units = pos.initial_units * 0.50
                        max_lev_u = (equity_usd * max_leverage) / max(closes[i], 1.0)
                        if pos.remaining_units + add_units <= max_lev_u:
                            sp, fee = _friction(pos.asset, ts)
                            add_px = closes[i] * (1.0 + pos.direction * (sp / 20_000.0))
                            # Weighted average entry price for remaining units
                            tot_u = pos.remaining_units + add_units
                            pos.entry_price = (pos.entry_price * pos.remaining_units + add_px * add_units) / tot_u
                            pos.remaining_units = tot_u
                            pos.realized_fees_usd += add_px * add_units * fee
                            pos.pyramids_added += 1
                            pyramids_total += 1
                            # Keep combined SL safely above breakeven so pyramid stays risk-controlled
                            safe_floor = pos.entry_price + pos.direction * 0.05 * cur_atr
                            pos.current_sl = max(pos.current_sl, safe_floor) if is_long else min(pos.current_sl, safe_floor)

                # BTC 8h funding
                if not pos.closed and pos.asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                    pos.funding_usd += pos.direction * 0.0001 * (closes[i] * pos.remaining_units)

                pos.bars_held += 1
                # Time stop only if stalled (< +0.45R after horizon: 60 bars XAU macro swing, 28 bars BTC)
                max_stall = 60 if asset == AssetSymbol.XAUUSD else 28
                if not pos.closed and not pos.bep_armed and pos.bars_held >= max_stall and pos.max_r < 0.45:
                    close_slice(pos, pos.remaining_units, closes[i], ts, "TIME_STOP", final=True)

            if pos.closed:
                net_pnl = pos.realized_gross_usd - pos.realized_fees_usd - pos.funding_usd
                equity_usd = max(1.0, equity_usd + net_pnl)
                peak_usd = max(peak_usd, equity_usd)
                dd = (peak_usd - equity_usd) / max(peak_usd, 1e-6) * 100.0
                max_dd_pct = max(max_dd_pct, dd)
                risk_usd = max(pos.initial_risk_dist * pos.initial_units, 1e-6)
                r_val = net_pnl / risk_usd
                trade_rs.append(r_val)
                trade_pnls.append(net_pnl)
                if pos.bep_armed:
                    bep_hits += 1
                if pos.tp1_hit:
                    tp1_hits += 1
                if pos.tp2_hit:
                    tp2_hits += 1
                if pos.tp3_hit:
                    tp3_hits += 1
                if pos.exit_reason == "RUNNER_TRAIL":
                    runner_exits += 1
                pos = None
                cooldown = 3

        # 2. Evaluate new MTF (4H -> 1H -> 15m -> 5m) + Fundamental entry
        if pos is None:
            if cooldown > 0:
                cooldown -= 1
            elif i + 1 < n:
                # Hummingbot session liquidity gate: Gold trades cleanest in London & NY (07:00-20:00 UTC)
                if asset == AssetSymbol.XAUUSD and not (7 <= ts.hour <= 20):
                    daily_eq[day_k] = equity_usd
                    monthly_end[mon_k] = equity_usd
                    continue
                sc = float(bundle.composite_v4[i])
                b4 = float(bundle.bias_4h[i])
                b1 = float(bundle.bias_1h[i])
                mac = float(bundle.macro_pit[i])
                h_exp = float(bundle.hurst[i])
                adx_v = float(bundle.adx_14[i])

                # Require 4H + 1H directional alignment + Fundamental FRED Macro alignment
                min_adx = 22.0 if asset == AssetSymbol.XAUUSD else 18.0
                min_score = 0.34 if asset == AssetSymbol.XAUUSD else 0.30
                side: Literal["LONG", "SHORT"] | None = None
                if sc >= min_score and b4 >= 0.25 and b1 >= 0.15 and bundle.st_dir[i] > 0 and adx_v >= min_adx:
                    if (asset == AssetSymbol.XAUUSD and mac >= 0.05) or (asset == AssetSymbol.BTCUSDT and mac > -0.55):
                        side = "LONG"
                elif sc <= -min_score and b4 <= -0.25 and b1 <= -0.15 and bundle.st_dir[i] < 0 and adx_v >= min_adx:
                    if (asset == AssetSymbol.XAUUSD and mac <= -0.05) or (asset == AssetSymbol.BTCUSDT and mac < 0.55):
                        side = "SHORT"

                if side is not None:
                    # GS-Quant volatility targeting + DD throttle (> 6% DD halves risk)
                    cur_dd = (peak_usd - equity_usd) / max(peak_usd, 1e-6) * 100.0
                    eff_risk = base_risk_pct * float(bundle.vol_target_mult[i])
                    # Macro tailwind conviction boost (+20% when FRED macro agrees with technical MTF)
                    if (side == "LONG" and mac > 0.15) or (side == "SHORT" and mac < -0.15):
                        eff_risk *= 1.20
                    # Hurst persistence boost
                    if h_exp >= 0.54:
                        eff_risk *= 1.15
                    if cur_dd > 6.0:
                        eff_risk *= 0.50
                    eff_risk = float(np.clip(eff_risk, 0.40, 2.50))

                    entry_px = opens[i + 1]
                    direction = 1.0 if side == "LONG" else -1.0
                    sp, fee = _friction(asset, ts)
                    fill_entry = entry_px * (1.0 + direction * (sp / 20_000.0))
                    sl_dist = base_sl_mult * cur_atr
                    sl_px = fill_entry - direction * sl_dist

                    risk_usd = equity_usd * (eff_risk / 100.0)
                    units = min(risk_usd / max(sl_dist, 1e-6), (equity_usd * max_leverage) / max(fill_entry, 1.0))

                    if units > 0:
                        bep_px = compute_true_bep(fill_entry, side, cur_atr, sp, fee, bep_atr_buffer=0.10)
                        pos = StagedPosition(
                            trade_id=trade_id,
                            asset=asset,
                            side=side,
                            entry_time=ts,
                            entry_price=fill_entry,
                            current_sl=sl_px,
                            bep_price=bep_px,
                            tp1_price=fill_entry + direction * 1.0 * sl_dist,
                            tp2_price=fill_entry + direction * 2.2 * sl_dist,
                            tp3_price=fill_entry + direction * 3.8 * sl_dist,
                            initial_risk_dist=sl_dist,
                            initial_units=units,
                            remaining_units=units,
                            fee_rate=fee,
                            spread_bps=sp,
                            peak_price=fill_entry,
                            realized_fees_usd=fill_entry * units * fee,
                        )
                        trade_id += 1

        daily_eq[day_k] = equity_usd
        monthly_end[mon_k] = equity_usd

    # Close any open position at end of YTD
    if pos is not None:
        last_ts = ts_all[-1].to_pydatetime() if isinstance(ts_all[-1], pd.Timestamp) else ts_all[-1]
        close_slice(pos, pos.remaining_units, closes[-1], last_ts, "YTD_CLOSE", final=True)
        net_pnl = pos.realized_gross_usd - pos.realized_fees_usd - pos.funding_usd
        equity_usd = max(1.0, equity_usd + net_pnl)
        trade_pnls.append(net_pnl)
        trade_rs.append(net_pnl / max(pos.initial_risk_dist * pos.initial_units, 1e-6))
        daily_eq[last_ts.strftime("%Y-%m-%d")] = equity_usd
        monthly_end[last_ts.strftime("%Y-%m")] = equity_usd

    # RankIC on 2026 YTD slice
    s_slice = bundle.composite_v4[start_idx:-12]
    fwd = (closes[start_idx + 12 :] - closes[start_idx:-12]) / np.maximum(closes[start_idx:-12], 1e-6)
    rank_ic = 0.0
    if len(s_slice) > 20 and np.std(s_slice) > 1e-9 and np.std(fwd) > 1e-9:
        c_val, _ = spearmanr(s_slice, fwd)
        rank_ic = 0.0 if np.isnan(c_val) else float(c_val)

    total_t = len(trade_pnls)
    wins = [p for p in trade_pnls if p > 0]
    losses = [p for p in trade_pnls if p < 0]
    gw = sum(wins)
    gl = abs(sum(losses))
    pf = (gw / gl) if gl > 1e-6 else (5.0 if gw > 0 else 0.0)

    monthly_ret = {
        m: round(((monthly_end[m] - monthly_start[m]) / max(monthly_start[m], 1e-6)) * 100.0, 2)
        for m in sorted(monthly_start.keys())
    }

    return YTDBacktestResult(
        asset=asset.value,
        period=f"{start_date} -> {end_date}",
        bars_evaluated=n - start_idx,
        initial_idr=initial_balance_idr,
        final_idr=round(equity_usd * usd_idr_rate, 0),
        net_return_pct=round(((equity_usd - init_usd) / init_usd) * 100.0, 2),
        total_trades=total_t,
        pyramids_executed=pyramids_total,
        win_rate_pct=round((len(wins) / total_t) * 100.0, 2) if total_t else 0.0,
        bep_rate_pct=round((bep_hits / total_t) * 100.0, 2) if total_t else 0.0,
        tp1_count=tp1_hits,
        tp2_count=tp2_hits,
        tp3_count=tp3_hits,
        runner_exits=runner_exits,
        max_trade_r=round(max(trade_rs, default=0.0), 2),
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean(trade_rs)) if trade_rs else 0.0, 3),
        max_drawdown_pct=round(max_dd_pct, 2),
        rank_ic=round(rank_ic, 4),
        monthly_returns=monthly_ret,
        daily_equity_usd=daily_eq,
    )
