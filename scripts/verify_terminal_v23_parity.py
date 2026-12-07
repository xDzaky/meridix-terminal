"""Reproducible 1-Year Real-Data Backtest ($50 / $100 / $250 / $1,000 Start: 2025-12-07 -> 2026-12-02).

Verifies the unified Smart Capital-Adaptive & Conviction-Gated Risk Engine (`src/risk/smart_capital_engine.py`)
used identically across Paper Demo and Real Money (Hyperliquid Testnet/Mainnet).
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.core.schemas import AssetSymbol
from src.quant.v23_adaptive_pyramid import _sim_v23_bep_gated_pyramid
from src.portfolio.v17_apex_runner import _sim_v17_long_term_4h
from src.risk.smart_capital_engine import compute_smart_capital_allocation


def load_1h(gz_path: str) -> pd.DataFrame:
    df = pd.read_csv(gz_path)
    ts_col = "timestamp_utc" if "timestamp_utc" in df.columns else df.columns[0]
    df["timestamp_utc"] = pd.to_datetime(df[ts_col], utc=True)
    return df.sort_values("timestamp_utc").drop_duplicates("timestamp_utc").reset_index(drop=True)


def run_smart_benchmark(start_date: str = "2025-12-07", cost_mult: float = 1.0) -> None:
    df_btc = load_1h("data/parquet/btc_usdt_1h.csv.gz")
    df_xau = load_1h("data/parquet/xau_usd_1h.csv.gz")
    s_btc = max(200, int(np.searchsorted(df_btc["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))
    sup = {"structure_lh_hl_retest"}

    t_btc, _ = _sim_v23_bep_gated_pyramid(df_btc, AssetSymbol.BTCUSDT, s_btc, max_slots=6, max_unbep_slots=2, cost_mult=cost_mult, suppressed_patterns=sup)
    t_xau_4h = _sim_v17_long_term_4h(df_xau, AssetSymbol.XAUUSD, start_date, base_lt_risk=10.0, ultra_lt_risk=15.0, cost_mult=cost_mult)
    ordered = sorted(t_btc + t_xau_4h, key=lambda t: t.closed_at_utc)

    print(f"=== MERIDIX Unified Smart Capital Engine ({cost_mult:.1f}x Cost | Start={start_date}) ===")
    for cap in (50.0, 100.0, 250.0, 1000.0):
        eq, peak, mdd = cap, cap, 0.0
        taken, wins_r, losses_r, full_sl = 0, [], [], 0
        for t in ordered:
            cur_dd = (peak - eq) / peak * 100.0 if peak > 0 else 0.0
            sl_p = abs(t.entry_price - t.stop_loss) / max(t.entry_price, 1e-6)
            dec = compute_smart_capital_allocation(equity_usd=eq, conviction_tier=t.conviction_tier, sl_dist_pct=sl_p, current_dd_pct=cur_dd)
            if not dec.allowed:
                continue
            taken += 1
            r = t.realized_r
            if r > 0: wins_r.append(r)
            elif r < 0: losses_r.append(r)
            if t.exit_reason == "SL" and r < -0.10: full_sl += 1
            eq = max(1.0, eq + eq * (dec.effective_risk_pct / 100.0) * r)
            peak = max(peak, eq)
            mdd = max(mdd, (peak - eq) / peak * 100.0)
        pf = sum(wins_r) / abs(sum(losses_r)) if losses_r else 99.0
        print(f"  Start=${cap:7,.0f} -> ${eq:10,.2f} ({(eq-cap)/cap*100:+8.1f}%) | T={taken:3d} | W/BEP={(taken-full_sl)/taken*100:5.1f}% | PF={pf:4.2f} | MaxDD={mdd:5.1f}%")


if __name__ == "__main__":
    run_smart_benchmark(cost_mult=1.0)
    run_smart_benchmark(cost_mult=2.0)
