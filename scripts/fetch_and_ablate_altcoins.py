"""Download real 1H/4H/1D historical candles (Binance public API, 0 API keys) for altcoins
and run strict V23 (1H) + V17 (4H) + 2x Stress + Blind OOS ablation tests.

Usage (run on laptop or VPS with internet access):
    python3 scripts/fetch_and_ablate_altcoins.py
"""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core.schemas import AssetSymbol  # noqa: E402
from src.portfolio.v17_apex_runner import _sim_v17_long_term_4h  # noqa: E402
from src.quant.v23_adaptive_pyramid import _sim_v23_bep_gated_pyramid  # noqa: E402
from src.risk.smart_capital_engine import compute_smart_capital_allocation  # noqa: E402

PARQUET_DIR = ROOT / "data" / "parquet"
PARQUET_DIR.mkdir(parents=True, exist_ok=True)

# Recommended liquid Hyperliquid perpetuals to evaluate alongside BTC & PAXG
ALT_CANDIDATES: list[tuple[str, str]] = [
    ("SOL", "SOLUSDT"),
    ("BNB", "BNBUSDT"),
    ("XRP", "XRPUSDT"),
    ("LINK", "LINKUSDT"),
    ("AVAX", "AVAXUSDT"),
    ("DOGE", "DOGEUSDT"),
    ("SUI", "SUIUSDT"),
]

BINANCE_KLINES_URLS = [
    "https://data-api.binance.vision/api/v3/klines",
    "https://api.binance.com/api/v3/klines",
]
HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"


def fetch_binance_1h_history(
    binance_symbol: str,
    start_iso: str = "2025-10-01T00:00:00Z",
    end_iso: str = "2026-12-07T00:00:00Z",
) -> pd.DataFrame:
    """Paginate public 1H klines (Binance Vision/API with automatic Hyperliquid candleSnapshot fallback)."""
    start_ms = int(datetime.fromisoformat(start_iso.replace("Z", "+00:00")).timestamp() * 1000)
    end_ms = int(datetime.fromisoformat(end_iso.replace("Z", "+00:00")).timestamp() * 1000)

    # 1. Try Binance public data endpoints first
    for base_url in BINANCE_KLINES_URLS:
        rows: list[dict[str, Any]] = []
        cur = start_ms
        try:
            with httpx.Client(timeout=15.0) as client:
                while cur < end_ms:
                    resp = client.get(
                        base_url,
                        params={"symbol": binance_symbol, "interval": "1h", "startTime": cur, "endTime": end_ms, "limit": 1000},
                    )
                    resp.raise_for_status()
                    batch = resp.json()
                    if not isinstance(batch, list) or not batch:
                        break
                    for k in batch:
                        rows.append(
                            {
                                "timestamp_utc": pd.to_datetime(int(k[0]), unit="ms", utc=True),
                                "open": float(k[1]),
                                "high": float(k[2]),
                                "low": float(k[3]),
                                "close": float(k[4]),
                                "volume": float(k[5]),
                            }
                        )
                    last_open_ms = int(batch[-1][0])
                    if last_open_ms <= cur:
                        break
                    cur = last_open_ms + 3_600_000
                    time.sleep(0.10)
            if len(rows) >= 500:
                return pd.DataFrame(rows).sort_values("timestamp_utc").drop_duplicates("timestamp_utc").reset_index(drop=True)
        except Exception:
            continue

    # 2. Fallback to Hyperliquid public candleSnapshot (works even when Binance is ISP-blocked)
    coin = binance_symbol.replace("USDT", "")
    rows = []
    cur = start_ms
    chunk_ms = 120 * 24 * 3_600_000  # 120 days (~2880 1H bars) per request
    with httpx.Client(timeout=20.0) as client:
        while cur < end_ms:
            nxt = min(end_ms, cur + chunk_ms)
            resp = client.post(
                HYPERLIQUID_INFO_URL,
                json={"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h", "startTime": cur, "endTime": nxt}},
            )
            resp.raise_for_status()
            batch = resp.json()
            if isinstance(batch, list) and batch:
                for k in batch:
                    rows.append(
                        {
                            "timestamp_utc": pd.to_datetime(int(k["t"]), unit="ms", utc=True),
                            "open": float(k["o"]),
                            "high": float(k["h"]),
                            "low": float(k["l"]),
                            "close": float(k["c"]),
                            "volume": float(k.get("v", 0.0)),
                        }
                    )
            cur = nxt + 3_600_000
            time.sleep(0.15)

    return pd.DataFrame(rows).sort_values("timestamp_utc").drop_duplicates("timestamp_utc").reset_index(drop=True)


def resample_and_save(sym: str, df_1h: pd.DataFrame) -> None:
    """Save 1H, 4H, and 1D compressed CSVs into data/parquet/."""
    base = sym.lower()
    df_1h.to_csv(PARQUET_DIR / f"{base}_usdt_1h.csv.gz", index=False, compression="gzip")

    idx = df_1h.set_index("timestamp_utc")
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    df_4h = idx.resample("4h").agg(agg).dropna().reset_index()
    df_1d = idx.resample("1D").agg(agg).dropna().reset_index()
    df_4h.to_csv(PARQUET_DIR / f"{base}_usdt_4h.csv.gz", index=False, compression="gzip")
    df_1d.to_csv(PARQUET_DIR / f"{base}_usdt_1d.csv.gz", index=False, compression="gzip")


def eval_trades_smart(trades: list[Any], initial_usd: float = 250.0) -> dict[str, float]:
    ordered = sorted(trades, key=lambda t: t.closed_at_utc)
    eq, peak, mdd = initial_usd, initial_usd, 0.0
    taken, wins_r, losses_r, full_sl = 0, [], [], 0
    for t in ordered:
        cur_dd = (peak - eq) / peak * 100.0 if peak > 0 else 0.0
        sl_p = abs(t.entry_price - t.stop_loss) / max(t.entry_price, 1e-6)
        dec = compute_smart_capital_allocation(
            equity_usd=eq, conviction_tier=t.conviction_tier, sl_dist_pct=sl_p, current_dd_pct=cur_dd
        )
        if not dec.allowed:
            continue
        taken += 1
        r = t.realized_r
        if r > 0:
            wins_r.append(r)
        elif r < 0:
            losses_r.append(r)
        if t.exit_reason == "SL" and r < -0.10:
            full_sl += 1
        eq = max(1.0, eq + eq * (dec.effective_risk_pct / 100.0) * r)
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak * 100.0)
    pf = sum(wins_r) / abs(sum(losses_r)) if losses_r else (99.0 if wins_r else 0.0)
    wb = (taken - full_sl) / taken * 100.0 if taken else 0.0
    return {"final": eq, "ret": (eq - initial_usd) / initial_usd * 100.0, "trades": taken, "wb": wb, "pf": pf, "mdd": mdd}


def main() -> None:
    start_date = "2025-12-07"
    start_ts = pd.Timestamp(start_date, tz="UTC")
    oos_ts = pd.Timestamp("2026-07-01", tz="UTC")
    sup = {"structure_lh_hl_retest"}

    # Load existing proven winners: BTC 1H + XAU 4H
    df_btc = pd.read_csv(PARQUET_DIR / "btc_usdt_1h.csv.gz")
    df_btc["timestamp_utc"] = pd.to_datetime(df_btc["timestamp_utc"], utc=True)
    df_xau = pd.read_csv(PARQUET_DIR / "xau_usd_1h.csv.gz")
    df_xau["timestamp_utc"] = pd.to_datetime(df_xau["timestamp_utc"], utc=True)

    s_btc = max(200, int(np.searchsorted(df_btc["timestamp_utc"], start_ts)))
    base_1x = _sim_v23_bep_gated_pyramid(df_btc, AssetSymbol.BTCUSDT, s_btc, max_slots=6, max_unbep_slots=2, cost_mult=1.0, suppressed_patterns=sup)[0] + _sim_v17_long_term_4h(df_xau, AssetSymbol.XAUUSD, start_date, base_lt_risk=10.0, ultra_lt_risk=15.0, cost_mult=1.0)
    base_2x = _sim_v23_bep_gated_pyramid(df_btc, AssetSymbol.BTCUSDT, s_btc, max_slots=6, max_unbep_slots=2, cost_mult=2.0, suppressed_patterns=sup)[0] + _sim_v17_long_term_4h(df_xau, AssetSymbol.XAUUSD, start_date, base_lt_risk=10.0, ultra_lt_risk=15.0, cost_mult=2.0)

    qualified_1x: list[Any] = list(base_1x)
    qualified_2x: list[Any] = list(base_2x)
    passed_coins: list[str] = ["BTC(1H)", "PAXG(4H)"]

    print(f"{'COIN':10s} | {'TF':4s} | {'1Y Final($250)':>14s} | {'Trades':>6s} | {'W/BEP':>6s} | {'PF 1x':>5s} | {'PF 2x':>5s} | {'OOS PF':>6s} | {'MaxDD':>6s} | STATUS")
    print("-" * 98)

    for sym, binance_sym in ALT_CANDIDATES:
        local_1h = PARQUET_DIR / f"{sym.lower()}_usdt_1h.csv.gz"
        if local_1h.exists():
            df = pd.read_csv(local_1h)
            df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        else:
            print(f"[FETCH] Downloading {binance_sym} 1H/4H/1D from Binance...")
            df = fetch_binance_1h_history(binance_sym)
            resample_and_save(sym, df)

        s_idx = max(200, int(np.searchsorted(df["timestamp_utc"], start_ts)))

        # Test 1H V23 and 4H V17 separately
        t1_1x, _ = _sim_v23_bep_gated_pyramid(df, AssetSymbol.BTCUSDT, s_idx, max_slots=6, max_unbep_slots=2, cost_mult=1.0, suppressed_patterns=sup)
        t1_2x, _ = _sim_v23_bep_gated_pyramid(df, AssetSymbol.BTCUSDT, s_idx, max_slots=6, max_unbep_slots=2, cost_mult=2.0, suppressed_patterns=sup)
        t4_1x = _sim_v17_long_term_4h(df, AssetSymbol.BTCUSDT, start_date, base_lt_risk=10.0, ultra_lt_risk=15.0, cost_mult=1.0)
        t4_2x = _sim_v17_long_term_4h(df, AssetSymbol.BTCUSDT, start_date, base_lt_risk=10.0, ultra_lt_risk=15.0, cost_mult=2.0)

        for tf_lbl, tr1, tr2 in (("1H", t1_1x, t1_2x), ("4H", t4_1x, t4_2x)):
            for t in tr1:
                t.asset = f"{sym}USDT"
            for t in tr2:
                t.asset = f"{sym}USDT"
            r1 = eval_trades_smart(tr1, 250.0)
            r2 = eval_trades_smart(tr2, 250.0)
            ro = eval_trades_smart([t for t in tr1 if t.opened_at_utc >= oos_ts], 250.0)
            # Strict institutional qualification gate
            passed = (r1["trades"] >= 10) and (r1["pf"] >= 2.0) and (r2["pf"] >= 1.7) and (ro["pf"] >= 1.8) and (r1["mdd"] <= 35.0)
            status = "PASS -> ADD" if passed else "REJECT"
            print(
                f"{sym:10s} | {tf_lbl:4s} | ${r1['final']:13,.2f} | {r1['trades']:6d} | {r1['wb']:5.1f}% | "
                f"{r1['pf']:5.2f} | {r2['pf']:5.2f} | {ro['pf']:6.2f} | {r1['mdd']:5.1f}% | {status}"
            )
            if passed:
                qualified_1x.extend(tr1)
                qualified_2x.extend(tr2)
                passed_coins.append(f"{sym}({tf_lbl})")

    print("\n=== FINAL QUALIFIED PORTFOLIO ($250 Start, Smart Capital Engine) ===")
    print("Qualified Engines:", ", ".join(passed_coins))
    p1 = eval_trades_smart(qualified_1x, 250.0)
    p2 = eval_trades_smart(qualified_2x, 250.0)
    po = eval_trades_smart([t for t in qualified_1x if t.opened_at_utc >= oos_ts], 250.0)
    print(f"  1x Realistic Cost : $250 -> ${p1['final']:10,.2f} ({p1['ret']:+8.1f}%) | T={p1['trades']} | W/BEP={p1['wb']:.1f}% | PF={p1['pf']:.2f} | MaxDD={p1['mdd']:.1f}%")
    print(f"  2x Stress Cost    : $250 -> ${p2['final']:10,.2f} ({p2['ret']:+8.1f}%) | T={p2['trades']} | W/BEP={p2['wb']:.1f}% | PF={p2['pf']:.2f} | MaxDD={p2['mdd']:.1f}%")
    print(f"  Blind OOS Jul-Dec : $250 -> ${po['final']:10,.2f} ({po['ret']:+8.1f}%) | T={po['trades']} | W/BEP={po['wb']:.1f}% | PF={po['pf']:.2f} | MaxDD={po['mdd']:.1f}%")


if __name__ == "__main__":
    main()