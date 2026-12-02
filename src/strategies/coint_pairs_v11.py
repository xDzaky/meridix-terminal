"""Engine 4 — Market-Neutral Cointegrated Pairs Trading (`src/strategies/coint_pairs_v11.py`).

Implements PRD v11 Section 3 (Engine 4) for `XAU/XAG` and `BTC/ETH`:
- Strictly causal rolling log-price OLS hedge ratio `beta_t` (window=120 1H bars).
- Spread: `S_t = ln(P_A) - beta_t * ln(P_B)`, Z-score over rolling 60 bars.
- Causal Stationarity Gate (rolling AR(1) mean-reversion coefficient phi < 0.965).
- Entry: |Z_pair| >= 2.0 (Short A / Long B when Z >= +2.0; Long A / Short B when Z <= -2.0).
- Exit: |Z_pair| <= 0.35 (mean-reversion profit) OR Hard Stop |Z_pair| >= 3.6 (cointegration break)
  OR Hard Time-Stop 48 bars.
- Full 2-leg spread + commission friction deducted from realized R.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd


@dataclass
class PairsTrade:
    trade_id: int
    engine: str
    pair_name: str
    opened_at_utc: datetime
    closed_at_utc: datetime
    side: str  # LONG_SPREAD (Long A/Short B) or SHORT_SPREAD (Short A/Long B)
    entry_z: float
    exit_z: float
    exit_reason: str
    realized_r: float
    beta_hedge: float


@dataclass
class PairsResult:
    pair_name: str
    period: str
    total_trades: int
    win_count: int
    full_sl_count: int
    win_rate_pct: float
    profit_factor: float
    expectancy_r: float
    trades: list[PairsTrade] = field(default_factory=list)


def run_coint_pairs_engine(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    pair_name: str,
    start_date: str,
    entry_z: float = 2.0,
    exit_z: float = 0.35,
    stop_z: float = 3.0,
    cost_mult: float = 1.0,
) -> PairsResult:
    """Run strictly causal market-neutral cointegrated pairs trading on aligned 1H bars."""
    a = df_a[["timestamp_utc", "open", "close"]].rename(columns={"open": "open_a", "close": "close_a"}).copy()
    b = df_b[["timestamp_utc", "open", "close"]].rename(columns={"open": "open_b", "close": "close_b"}).copy()
    a["timestamp_utc"] = pd.to_datetime(a["timestamp_utc"], utc=True).dt.floor("h")
    b["timestamp_utc"] = pd.to_datetime(b["timestamp_utc"], utc=True).dt.floor("h")
    m = pd.merge(a, b, on="timestamp_utc", how="inner").drop_duplicates(subset=["timestamp_utc"]).sort_values("timestamp_utc").reset_index(drop=True)

    n = len(m)
    if n < 180:
        return PairsResult(pair_name, "insufficient_data", 0, 0, 0, 0.0, 0.0, 0.0)

    log_a = np.log(np.maximum(m["close_a"].to_numpy(dtype=np.float64), 1e-8))
    log_b = np.log(np.maximum(m["close_b"].to_numpy(dtype=np.float64), 1e-8))
    open_a = m["open_a"].to_numpy(dtype=np.float64)
    open_b = m["open_b"].to_numpy(dtype=np.float64)
    close_a = m["close_a"].to_numpy(dtype=np.float64)
    close_b = m["close_b"].to_numpy(dtype=np.float64)
    ts_list = m["timestamp_utc"].tolist()

    # Strictly causal rolling OLS beta (window = 120 bars)
    s_a = pd.Series(log_a)
    s_b = pd.Series(log_b)
    cov_ab = s_a.rolling(120, min_periods=60).cov(s_b)
    var_b = s_b.rolling(120, min_periods=60).var()
    beta = np.clip((cov_ab / np.maximum(var_b, 1e-10)).fillna(1.0).to_numpy(dtype=np.float64), 0.25, 3.0)

    spread = log_a - beta * log_b
    sp_s = pd.Series(spread)
    mu_60 = sp_s.rolling(60, min_periods=30).mean().to_numpy(dtype=np.float64)
    sd_60 = sp_s.rolling(60, min_periods=30).std().to_numpy(dtype=np.float64)
    z_arr = (spread - mu_60) / np.maximum(sd_60, 1e-6)

    # Causal rolling AR(1) stationarity proxy (phi < 0.965 indicates mean-reverting spread)
    sp_lag = sp_s.shift(1)
    phi_arr = (
        sp_s.rolling(60, min_periods=30).corr(sp_lag).fillna(1.0).to_numpy(dtype=np.float64)
    )

    start_ts = pd.Timestamp(start_date, tz="UTC")
    start_idx = max(125, int(np.searchsorted(m["timestamp_utc"], start_ts)))

    # 2-leg round-trip friction (maker/limit)
    rt_cost_pct = (0.0008 if "XAU" in pair_name else 0.0010) * cost_mult

    in_trade = False
    t_id = 0
    t_side = 1  # +1 LONG_SPREAD (Long A, Short B); -1 SHORT_SPREAD (Short A, Long B)
    t_open_ts: datetime | None = None
    t_ent_a = 0.0
    t_ent_b = 0.0
    t_beta = 1.0
    t_sd_unit = 0.01
    t_ent_z = 0.0
    t_bars = 0
    cooldown = 0
    trades: list[PairsTrade] = []

    for i in range(start_idx, n - 1):
        ts: datetime = ts_list[i].to_pydatetime() if isinstance(ts_list[i], pd.Timestamp) else ts_list[i]
        zv = float(z_arr[i])
        if np.isnan(zv) or np.isnan(sd_60[i]) or sd_60[i] <= 1e-6:
            continue

        if in_trade:
            t_bars += 1
            exit_reason = ""
            if (t_side == 1 and zv >= -exit_z) or (t_side == -1 and zv <= exit_z):
                exit_reason = "MEAN_REVERT_TP"
            elif (t_side == 1 and zv <= -stop_z) or (t_side == -1 and zv >= stop_z):
                exit_reason = "SL"
            elif t_bars >= 48:
                exit_reason = "TIME_STOP"

            if exit_reason:
                ret_a = (close_a[i] - t_ent_a) / max(t_ent_a, 1e-8)
                ret_b = (close_b[i] - t_ent_b) / max(t_ent_b, 1e-8)
                # Dollar-neutral beta-weighted leg return
                gross_ret = float(t_side) * (ret_a - t_beta * ret_b) / (1.0 + abs(t_beta))
                net_ret = gross_ret - rt_cost_pct
                # Risk unit = (stop_z - entry_z) * spread_std / (1 + beta)
                risk_unit = max((stop_z - entry_z) * t_sd_unit / (1.0 + abs(t_beta)), 0.0025)
                r_mult = float(np.clip(net_ret / risk_unit, -1.05, 3.0))
                assert t_open_ts is not None
                trades.append(
                    PairsTrade(
                        trade_id=t_id,
                        engine="V11_COINT_PAIRS",
                        pair_name=pair_name,
                        opened_at_utc=t_open_ts,
                        closed_at_utc=ts,
                        side="LONG_SPREAD" if t_side == 1 else "SHORT_SPREAD",
                        entry_z=round(t_ent_z, 2),
                        exit_z=round(zv, 2),
                        exit_reason=exit_reason,
                        realized_r=round(r_mult, 3),
                        beta_hedge=round(t_beta, 3),
                    )
                )
                in_trade = False
                cooldown = 3

        if not in_trade:
            if cooldown > 0:
                cooldown -= 1
                continue
            # Causal stationarity gate + Z-score trigger
            if phi_arr[i] < 0.965:
                cand = 1 if zv <= -entry_z else (-1 if zv >= entry_z else 0)
                if cand != 0:
                    t_id += 1
                    in_trade = True
                    t_side = cand
                    t_open_ts = ts
                    t_ent_a = float(open_a[i + 1])
                    t_ent_b = float(open_b[i + 1])
                    t_beta = float(beta[i])
                    t_sd_unit = float(sd_60[i])
                    t_ent_z = zv
                    t_bars = 0

    n_t = len(trades)
    wins = [t.realized_r for t in trades if t.realized_r > 0]
    losses = [t.realized_r for t in trades if t.realized_r < 0]
    full_sl = sum(1 for t in trades if t.exit_reason == "SL" or t.realized_r < -0.5)
    gw, gl = sum(wins), abs(sum(losses))
    pf = (gw / gl) if gl > 1e-6 else (3.0 if gw > 0 else 0.0)

    return PairsResult(
        pair_name=pair_name,
        period=f"{ts_list[start_idx].strftime('%Y-%m-%d')} -> {ts_list[-1].strftime('%Y-%m-%d')}",
        total_trades=n_t,
        win_count=len(wins),
        full_sl_count=full_sl,
        win_rate_pct=round(len(wins) / n_t * 100.0, 2) if n_t else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean([t.realized_r for t in trades])) if n_t else 0.0, 3),
        trades=trades,
    )
