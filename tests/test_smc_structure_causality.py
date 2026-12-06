"""Sprint 4 Causality, OB Origin Parity & Anti-Chase Gate Tests for SMC/ICT Overhaul."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from src.quant.chart_annotations import _compute_causal_smc_engine


def _load_sample_bars(limit: int = 500) -> tuple[list[int], np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    csv_path = Path("data/parquet/btc_usdt_1h.csv.gz")
    if csv_path.is_file():
        df = pd.read_csv(csv_path).tail(limit).reset_index(drop=True)
        ts = pd.to_datetime(df["timestamp_utc"], utc=True, format="ISO8601")
        times = [int(t.timestamp()) for t in ts.tolist()]
        return (
            times,
            df["open"].to_numpy(dtype=np.float64),
            df["high"].to_numpy(dtype=np.float64),
            df["low"].to_numpy(dtype=np.float64),
            df["close"].to_numpy(dtype=np.float64),
            df["volume"].to_numpy(dtype=np.float64),
        )
    # Deterministic synthetic fallback if parquet not present
    rng = np.random.default_rng(42)
    base = 50000.0 + np.cumsum(rng.normal(0.0, 220.0, size=limit))
    opens = base.copy()
    closes = base + rng.normal(0.0, 180.0, size=limit)
    highs = np.maximum(opens, closes) + np.abs(rng.normal(0.0, 140.0, size=limit))
    lows = np.minimum(opens, closes) - np.abs(rng.normal(0.0, 140.0, size=limit))
    vols = rng.uniform(500.0, 5000.0, size=limit)
    times = [1760000000 + i * 3600 for i in range(limit)]
    return times, opens, highs, lows, closes, vols


def test_zero_lookahead_prefix_invariance_300_vs_500() -> None:
    """Running on bars[0:300] MUST produce 100% identical BOS/CHoCH, OB, and entries for bar 0..299 as bars[0:500]."""
    times, o, h, l_arr, c, v = _load_sample_bars(500)

    r300 = _compute_causal_smc_engine(times[:300], o[:300], h[:300], l_arr[:300], c[:300], v[:300])
    r500 = _compute_causal_smc_engine(times, o, h, l_arr, c, v)

    bos300 = [(b["confirm_idx"], b["kind"], b["price"]) for b in r300["all_bos"]]
    bos500 = [(b["confirm_idx"], b["kind"], b["price"]) for b in r500["all_bos"] if b["confirm_idx"] < 300]
    assert bos300 == bos500, "BOS/CHoCH events changed when future bars were appended (look-ahead detected!)"

    ob300 = [(ob["confirm_idx"], ob["origin_idx"], ob["direction"], ob["low"], ob["high"]) for ob in r300["all_obs"]]
    ob500 = [
        (ob["confirm_idx"], ob["origin_idx"], ob["direction"], ob["low"], ob["high"])
        for ob in r500["all_obs"]
        if ob["confirm_idx"] < 300
    ]
    assert ob300 == ob500, "Order Blocks changed when future bars were appended (look-ahead detected!)"

    pos300 = [(p["confirm_idx"], p["side"], p["entry"], p["sl"]) for p in r300["positions"]]
    pos500 = [(p["confirm_idx"], p["side"], p["entry"], p["sl"]) for p in r500["positions"] if p["confirm_idx"] < 300]
    assert pos300 == pos500, "Entry positions changed when future bars were appended (look-ahead detected!)"


def test_ob_origin_parity_zero_floating_obs() -> None:
    """Every BULL_OB must originate on an actual down-close candle; every BEAR_OB on an up-close candle."""
    times, o, h, l_arr, c, v = _load_sample_bars(500)
    res = _compute_causal_smc_engine(times, o, h, l_arr, c, v)
    time_set = set(times)

    assert len(res["all_obs"]) > 0, "Expected at least one displacement OB in 500 BTC 1H bars"
    for ob in res["all_obs"]:
        oi = int(ob["origin_idx"])
        assert ob["origin_time"] in time_set, "OB origin_time does not match any real bar timestamp!"
        assert ob["origin_time"] == times[oi]
        assert ob["t_start"] == times[oi]
        assert ob["confirm_idx"] > oi
        if ob["direction"] == "BULLISH":
            assert c[oi] < o[oi], f"BULL_OB at {oi} must come from a down-close candle (close < open)"
        else:
            assert c[oi] > o[oi], f"BEAR_OB at {oi} must come from an up-close candle (close > open)"


def test_anti_chase_blocks_short_in_discount_near_ssl() -> None:
    """Construct a deep-discount bearish breakdown right above resting SSL (< 1.2 * ATR) and verify SHORT is blocked."""
    n = 160
    times = [1760000000 + i * 3600 for i in range(n)]
    # High at 50000, drop to 43200 (deep discount, right above SSL at 43050)
    closes = np.linspace(50000.0, 43200.0, n)
    # Create an explicit swing high at bar 40 (50500) and swing low at bar 120 (43050)
    highs = closes + 180.0
    lows = closes - 180.0
    opens = closes + 60.0
    highs[40] = 51500.0
    lows[120] = 43050.0
    closes[121:] = np.linspace(43250.0, 43180.0, n - 121)
    opens[121:] = closes[121:] + 40.0
    highs[121:] = opens[121:] + 90.0
    lows[121:] = closes[121:] - 60.0
    vols = np.full(n, 1000.0)

    res = _compute_causal_smc_engine(times, opens, highs, lows, closes, vols)
    # No SHORT should fire at bars 125..159 where price (~43180) is in deep discount (< EQ ~47275) & < 1.2*ATR from SSL 43050
    bad_shorts = [p for p in res["positions"] if p["side"] == "SHORT" and p["confirm_idx"] >= 125]
    assert bad_shorts == [], f"Anti-chase gate failed! Allowed discount SHORT near SSL: {bad_shorts}"
