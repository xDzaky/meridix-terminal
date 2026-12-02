"""v6 Autonomous Multi-Year Backtester & SL-Recovery Ablation Runner (`src/backtest/v6_autonomous_runner.py`).

Integrates ALL v6 engines:
- `LeverageMarginEngine` (Spread-adjusted sizing, 1:200 XAU / 10x BTC, CENT_MICRO_1OZ, FreeMargin>=70%, LiqDist>=3.5x SL)
- `price_action.py` (PIN_BAR, ENGULFING_VOL, DISPLACEMENT_FVG, IB_BREAKOUT + Weighted Confluence Points 0..100 >= 65)
- `SLRecoveryEngine` (SECOND_CHANCE_SWEEP & STRUCTURAL_FLIP at 0.75x anti-martingale cap)
- `AutonomousSurvivalGuard` (Tiered -2%/-5%/-10% Circuit Breakers + High-Water Mark >4% De-Risking)
- 6-Gate Real-Money Certification (`G1..G6`: Full Friction + Overnight Swap, 2x Cost, +-15% Perturb, 10k MC DD)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from src.analytics.sl_recovery import SLRecoveryEngine
from src.backtest.certification import evaluate_six_gate_certification
from src.core.schemas import AssetSymbol, CertificationReport, LeverageAccountConfig
from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake
from src.execution.leverage_margin import LeverageMarginEngine
from src.execution.position_manager import compute_true_bep
from src.live.autonomous_guard import AutonomousSurvivalGuard
from src.quant.indicators import anchored_vwap, atr, ema, macd, rsi, supertrend
from src.quant.levels import adx
from src.quant.price_action import compute_weighted_confluence_points, detect_candlestick_pattern
from src.quant.quant_alpha_v4 import load_fred_macro_pit
from src.quant.regime import chandelier_exit, kaufman_efficiency_ratio, volatility_target_multiplier


@dataclass
class V6BacktestMetrics:
    asset: str
    period: str
    recovery_enabled: bool
    bars_evaluated: int
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    recovery_trades: int
    recovery_wins: int
    win_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    circuit_breaker_halts: int
    pattern_counts: dict[str, int] = field(default_factory=dict)
    yearly_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)
    trade_r_multiples: list[float] = field(default_factory=list)


def run_v6_simulation(
    df: pd.DataFrame,
    asset: AssetSymbol,
    start_idx: int,
    macro_arr: np.ndarray,
    account_cfg: LeverageAccountConfig | None = None,
    enable_recovery: bool = True,
    cost_mult: float = 1.0,
    sl_scale: float = 1.0,
    confluence_threshold: float = 65.0,
) -> V6BacktestMetrics:
    cfg = account_cfg or LeverageAccountConfig()
    lev_engine = LeverageMarginEngine(cfg)
    init_usd = lev_engine.equity_to_usd()
    guard = AutonomousSurvivalGuard(initial_equity_usd=init_usd, base_risk_pct=cfg.risk_per_trade_pct)
    recovery = SLRecoveryEngine(max_bars_after_sl=3, recovery_risk_mult=0.75)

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
    _, _, macd_hist = macd(closes, 12, 26, 9)
    ker_20 = kaufman_efficiency_ratio(closes, 20)
    st_line, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    ce_long, ce_short = chandelier_exit(highs, lows, closes, period=22, multiplier=3.0)
    w_vol = volatility_target_multiplier(closes, bars_per_day=24, lookback_days=14, target_daily_vol=0.025)

    reset_mask = np.zeros(n, dtype=bool)
    for idx in range(1, n):
        if ts_list[idx].date() != ts_list[idx - 1].date():
            reset_mask[idx] = True
    vwap_arr = anchored_vwap(highs, lows, closes, vols, anchor_reset_mask=reset_mask)
    vol_sma = pd.Series(vols).rolling(20, min_periods=1).mean().to_numpy(dtype=np.float64)

    equity_usd = init_usd
    peak_usd = init_usd
    max_dd = 0.0
    cb_halts = 0

    # Active position state
    in_trade = False
    t_id = 0
    t_side = 1  # +1 LONG, -1 SHORT
    t_is_rec = False
    t_entry_px = 0.0
    t_init_sl = 0.0
    t_cur_sl = 0.0
    t_bep_px = 0.0
    t_tp1 = 0.0
    t_tp2 = 0.0
    t_tp1_pct = 0.25
    t_tp2_pct = 0.35
    t_init_u = 0.0
    t_rem_u = 0.0
    t_risk_dist = 1.0
    t_tp1_hit = False
    t_tp2_hit = False
    t_bep_armed = False
    t_gross = 0.0
    t_fees = 0.0

    trade_rs: list[float] = []
    trade_pnls: list[float] = []
    rec_trades = 0
    rec_wins = 0
    pattern_counts: dict[str, int] = {}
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

        # 1. Step active position (worst-case intrabar: SL checked BEFORE TP)
        if in_trade:
            dir_f = float(t_side)
            closed_now = False
            exit_reason = "SL"

            sl_hit = (lows[i] <= t_cur_sl) if t_side == 1 else (highs[i] >= t_cur_sl)
            if sl_hit:
                fill_px = t_cur_sl * (1.0 - dir_f * (sp_bps / 20_000.0))
                t_gross += dir_f * (fill_px - t_entry_px) * t_rem_u
                t_fees += fill_px * t_rem_u * fee_r
                t_rem_u = 0.0
                closed_now = True
                exit_reason = "TRAILING_STOP" if t_tp2_hit else ("BEP" if t_bep_armed else "SL")
            else:
                if not t_tp1_hit and ((highs[i] >= t_tp1) if t_side == 1 else (lows[i] <= t_tp1)):
                    t_tp1_hit = True
                    q = min(t_rem_u, t_init_u * t_tp1_pct)
                    fill_px = t_tp1 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    t_bep_armed = True
                    t_cur_sl = max(t_cur_sl, t_bep_px) if t_side == 1 else min(t_cur_sl, t_bep_px)

                if t_rem_u > 1e-9 and not t_tp2_hit and ((highs[i] >= t_tp2) if t_side == 1 else (lows[i] <= t_tp2)):
                    t_tp2_hit = True
                    q = min(t_rem_u, t_init_u * t_tp2_pct)
                    fill_px = t_tp2 * (1.0 - dir_f * (sp_bps / 20_000.0))
                    t_gross += dir_f * (fill_px - t_entry_px) * q
                    t_fees += fill_px * q * fee_r
                    t_rem_u = max(0.0, t_rem_u - q)
                    lock_px = t_entry_px + dir_f * 1.15 * t_risk_dist
                    t_cur_sl = max(t_cur_sl, lock_px) if t_side == 1 else min(t_cur_sl, lock_px)

                # Overnight swap (XAU 21:00 UTC) & 8h perp funding (BTC)
                if not closed_now and t_rem_u > 1e-9:
                    if asset == AssetSymbol.XAUUSD and ts.hour == 21:
                        t_fees += closes[i] * t_rem_u * 0.00008 * cost_mult
                    elif asset == AssetSymbol.BTCUSDT and ts.hour in {0, 8, 16}:
                        t_fees += dir_f * 0.0001 * (closes[i] * t_rem_u)

                # Runner trail
                if not closed_now and t_tp2_hit:
                    cand = float(ce_long[i] if t_side == 1 else ce_short[i]) if asset == AssetSymbol.BTCUSDT else float(st_line[i])
                    if (t_side == 1 and cand < closes[i] and cand > t_cur_sl) or (t_side == -1 and cand > closes[i] and cand < t_cur_sl):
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
                if t_is_rec:
                    rec_trades += 1
                    if net_pnl > 0:
                        rec_wins += 1
                if enable_recovery and exit_reason == "SL" and net_pnl < 0:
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
                cooldown = 1 if (enable_recovery and exit_reason == "SL") else 2

        # 2. Evaluate new entry (SL Recovery FIRST, then Primary Weighted Confluence)
        if not in_trade and i + 1 < n:
            g_dec = guard.evaluate_entry(asset.value, ts)
            if not g_dec.allowed:
                cb_halts += 1
                if g_dec.mode == "AUTO_PAUSE_SAFE_MODE":
                    # In multi-year simulation, auto-resume on next month after audit log
                    if ts.day == 1 and ts.hour == 0:
                        guard.manual_resume()
                daily_eq[day_k] = equity_usd
                yr_end[yr_k] = equity_usd
                continue

            if cooldown > 0:
                cooldown -= 1
            elif not (asset == AssetSymbol.XAUUSD and 21 <= ts.hour <= 22):
                key_lvls = {
                    "VWAP": float(vwap_arr[i]),
                    "EMA20_SWING": float(e20[i]),
                    "PDH": None if np.isnan(pdh) else float(pdh),
                    "PDL": None if np.isnan(pdl) else float(pdl),
                    "ASIAN_HI": None if np.isnan(asian_hi) else float(asian_hi),
                    "ASIAN_LO": None if np.isnan(asian_lo) else float(asian_lo),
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
                htf_bull = closes[i] > e50[i] and e50[i] > e200[i]
                htf_bear = closes[i] < e50[i] and e50[i] < e200[i]
                htf_bias = 1.0 if htf_bull else (-1.0 if htf_bear else (0.35 if closes[i] > e50[i] else -0.35))

                chosen_side: int = 0
                is_rec_entry = False
                sl_dist = 2.0 * sl_scale * cur_atr
                tp1_r, tp2_r = 1.2, 2.5
                tp1_p, tp2_p = 0.30, 0.35
                risk_mult = g_dec.effective_risk_pct / max(cfg.risk_per_trade_pct, 1e-6)

                # A. Check SL-to-Profit Active Recovery
                if enable_recovery:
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
                        chosen_side = int(rec_act.direction)
                        is_rec_entry = True
                        sl_dist = max(abs(opens[i + 1] - rec_act.new_sl_price), 1.5 * sl_scale * cur_atr)
                        risk_mult *= rec_act.risk_multiplier
                        pattern_counts[rec_act.recovery_type] = pattern_counts.get(rec_act.recovery_type, 0) + 1

                # B. Primary Context-Gated Confluence Entry
                if chosen_side == 0:
                    if asset == AssetSymbol.XAUUSD:
                        in_active = 7 <= ts.hour <= 17
                        if in_active and adx_14[i] >= 18.0:
                            cand_side = 1 if (htf_bias > 0 and st_dir[i] > 0) else (-1 if (htf_bias < 0 and st_dir[i] < 0) else 0)
                            if cand_side != 0:
                                smc_ok = (cand_side == 1 and closes[i] > e20[i]) or (cand_side == -1 and closes[i] < e20[i])
                                flow_ok = (cand_side == 1 and closes[i] > opens[i]) or (cand_side == -1 and closes[i] < opens[i])
                                pts = compute_weighted_confluence_points(
                                    side=1 if cand_side == 1 else -1,
                                    htf_bias=htf_bias,
                                    macro_score=mac,
                                    at_key_level=c_sig.at_key_level,
                                    smc_aligned=smc_ok,
                                    candle_sig=c_sig,
                                    rvol=rvol,
                                    flow_aligned=flow_ok,
                                    meta_prob_win=0.60,
                                )
                                req_pts = confluence_threshold if cand_side == 1 else confluence_threshold + 6.0
                                if pts >= req_pts and (cand_side == 1 or mac <= -0.05):
                                    chosen_side = cand_side
                                    sl_dist = 2.0 * sl_scale * cur_atr
                                    tp1_r, tp2_r = 1.4, 2.8
                                    tp1_p, tp2_p = 0.25, 0.35
                                    pattern_counts[c_sig.pattern] = pattern_counts.get(c_sig.pattern, 0) + 1
                    else:
                        # BTC/USDT (BTCAlphaV2 + Candlestick boost + Leverage/Margin)
                        if ker_20[i] >= 0.20:
                            tr = (0.35 if closes[i] > e20[i] else -0.35) + (0.35 if e20[i] > e50[i] else -0.35) + (0.30 if e50[i] > e200[i] else -0.30)
                            ms = float(np.tanh((macd_hist[i] - macd_hist[i - 1]) / max(cur_atr * 0.12, 1e-6)))
                            rn = float(np.clip((rsi_14[i] - 50.0) / 25.0, -1.0, 1.0))
                            cvd_n = float(np.tanh(((closes[i] - opens[i]) / max(highs[i] - lows[i], 1e-6)) * rvol))
                            sc = 38.0 * tr + 20.0 * st_dir[i] + 18.0 * cvd_n + 14.0 * mac + 10.0 * (0.5 * rn + 0.5 * ms)
                            if c_sig.pattern != "NONE":
                                sc += 8.0 * c_sig.direction
                            req = 35.0 if ker_20[i] >= 0.35 else 47.0
                            if sc >= req and st_dir[i] > 0:
                                chosen_side = 1
                            elif sc <= -req and st_dir[i] < 0:
                                chosen_side = -1
                            if chosen_side != 0:
                                sl_dist = 2.0 * sl_scale * cur_atr
                                tp1_r, tp2_r = 1.2, 2.5
                                tp1_p, tp2_p = 0.30, 0.35
                                risk_mult *= float(w_vol[i])
                                pattern_counts[c_sig.pattern] = pattern_counts.get(c_sig.pattern, 0) + 1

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
                        t_entry_px = entry_px
                        t_init_sl = sl_px
                        t_cur_sl = sl_px
                        t_bep_px = compute_true_bep(entry_px, "LONG" if chosen_side == 1 else "SHORT", cur_atr, sp_bps, fee_r)
                        t_tp1 = entry_px + dir_f * tp1_r * sl_dist
                        t_tp2 = entry_px + dir_f * tp2_r * sl_dist
                        t_tp1_pct = tp1_p
                        t_tp2_pct = tp2_p
                        t_init_u = sizing.units
                        t_rem_u = sizing.units
                        t_risk_dist = sl_dist
                        t_tp1_hit = False
                        t_tp2_hit = False
                        t_bep_armed = False
                        t_gross = 0.0
                        t_fees = entry_px * sizing.units * fee_r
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
            "net_return_pct": round((yr_end[yr] - yr_start[yr]) / max(yr_start[yr], 1e-6) * 100.0, 2),
            "profit_factor": round(min((ygw / ygl) if ygl > 1e-6 else (3.0 if ygw > 0 else 0.0), 9.99), 2),
        }

    final_idr = round(equity_usd * cfg.usd_idr_rate, 0)
    return V6BacktestMetrics(
        asset=asset.value,
        period=f"{ts_list[start_idx].strftime('%Y-%m-%d')} -> {ts_list[-1].strftime('%Y-%m-%d')}",
        recovery_enabled=enable_recovery,
        bars_evaluated=n - start_idx,
        initial_idr=cfg.initial_balance,
        final_idr=final_idr,
        net_return_pct=round((final_idr - cfg.initial_balance) / cfg.initial_balance * 100.0, 2),
        total_trades=n_trades,
        recovery_trades=rec_trades,
        recovery_wins=rec_wins,
        win_rate_pct=round(len(wins) / n_trades * 100.0, 2) if n_trades else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean(trade_rs)) if trade_rs else 0.0, 3),
        sharpe_ratio=round(sharpe, 2),
        max_drawdown_pct=round(max_dd, 2),
        circuit_breaker_halts=cb_halts,
        pattern_counts=pattern_counts,
        yearly_breakdown=yearly,
        trade_r_multiples=trade_rs,
    )


def run_v6_full_suite(
    start_date: str = "2020-01-01",
    end_date: str = "2026-12-02",
    data_lake: HistoricalDataLake | None = None,
) -> dict[str, Any]:
    lake = data_lake or get_data_lake()
    cfg = LeverageAccountConfig(
        initial_balance=10_000_000.0,
        currency="IDR",
        usd_idr_rate=16_000.0,
        xau_account_type="CENT_MICRO_1OZ",
        xau_account_leverage=200,
        btc_account_leverage=10,
        risk_per_trade_pct=1.0,
    )
    warmup_start = (pd.Timestamp(start_date, tz="UTC") - pd.Timedelta(days=60)).strftime("%Y-%m-%d")
    report: dict[str, Any] = {}

    for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
        df, src = lake.load_dataframe(asset, timeframe="1h", start_date=warmup_start, end_date=end_date)
        macro_arr = load_fred_macro_pit(df["timestamp_utc"], asset)
        start_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))

        no_rec = run_v6_simulation(df, asset, start_idx, macro_arr, account_cfg=cfg, enable_recovery=False)
        with_rec = run_v6_simulation(df, asset, start_idx, macro_arr, account_cfg=cfg, enable_recovery=True)
        stress_2x = run_v6_simulation(df, asset, start_idx, macro_arr, account_cfg=cfg, enable_recovery=True, cost_mult=2.0)
        p_lo = run_v6_simulation(df, asset, start_idx, macro_arr, account_cfg=cfg, enable_recovery=True, sl_scale=0.85, confluence_threshold=60.0)
        p_hi = run_v6_simulation(df, asset, start_idx, macro_arr, account_cfg=cfg, enable_recovery=True, sl_scale=1.15, confluence_threshold=70.0)

        cert: CertificationReport = evaluate_six_gate_certification(
            asset=asset.value,
            real_data_verified=("real_historical" in src),
            oos_trades=with_rec.total_trades,
            oos_profit_factor=with_rec.profit_factor,
            oos_expectancy_r=with_rec.expectancy_r,
            oos_max_dd_pct=with_rec.max_drawdown_pct,
            stress_2x_cost_pf=stress_2x.profit_factor,
            stress_2x_cost_return_pct=stress_2x.net_return_pct,
            param_perturbation_min_pf=min(p_lo.profit_factor, p_hi.profit_factor),
            trade_r_multiples=with_rec.trade_r_multiples,
            risk_pct_per_trade=cfg.risk_per_trade_pct,
        )
        report[asset.value] = {
            "no_recovery": no_rec,
            "with_recovery": with_rec,
            "certification": cert,
        }
    return report


def main() -> None:
    for label, s_date in [("6-YEAR AUTONOMOUS (2020-2026)", "2020-01-01"), ("2-YEAR RECENT (2025-2026)", "2025-01-01")]:
        print(f"\n==================== {label} ====================")
        res = run_v6_full_suite(start_date=s_date, end_date="2026-12-02")
        for asset_k, data in res.items():
            nr: V6BacktestMetrics = data["no_recovery"]
            wr: V6BacktestMetrics = data["with_recovery"]
            c: CertificationReport = data["certification"]
            print(f"[{asset_k}]")
            print(f"  NO RECOVERY  : Rp{nr.initial_idr:,.0f} -> Rp{nr.final_idr:,.0f} ({nr.net_return_pct:+.2f}%) | T={nr.total_trades} WR={nr.win_rate_pct}% PF={nr.profit_factor} E[R]={nr.expectancy_r:+.3f}R MaxDD={nr.max_drawdown_pct}%")
            print(f"  WITH RECOVERY: Rp{wr.initial_idr:,.0f} -> Rp{wr.final_idr:,.0f} ({wr.net_return_pct:+.2f}%) | T={wr.total_trades} (Rec={wr.recovery_trades}, RecWins={wr.recovery_wins}) WR={wr.win_rate_pct}% PF={wr.profit_factor} E[R]={wr.expectancy_r:+.3f}R MaxDD={wr.max_drawdown_pct}% CB_Halts={wr.circuit_breaker_halts}")
            print(f"  Patterns: {wr.pattern_counts}")
            print(f"  Yearly  : {wr.yearly_breakdown}")
            print(f"  6-GATE CERT: {c.live_ready_verdict} | 2xCostPF={c.stress_2x_cost_pf} | PerturbMinPF={c.param_perturbation_min_pf} | MC95_DD={c.mc_95th_max_dd_pct}% | Gates={c.gate_results}")


if __name__ == "__main__":
    main()
