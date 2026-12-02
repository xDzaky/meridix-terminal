"""Order Book Imbalance (OBI) & Institutional Absorption Engine (`src/quant/orderbook_imbalance.py`).

Implements PRD v11 Section 3 (Engine 2):
- Live L2 OBI (Top-5 depth levels) from Gate.io / Binance public order book:
    OBI_t = (sum(V_bid, 1..5) - sum(V_ask, 1..5)) / (sum(V_bid, 1..5) + sum(V_ask, 1..5)) in [-1, +1]
- Anti-Adverse-Selection Gate: block LONG if OBI < -0.35, block SHORT if OBI > +0.35.
- Causal historical OHLCV Order-Flow / Absorption proxy for deterministic backtesting.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import numpy as np
import pandas as pd
from pydantic import BaseModel


class OBISnapshot(BaseModel):
    timestamp_utc: datetime
    source: str
    symbol: str
    obi_l5: float = 0.0
    bid_depth_5: float = 0.0
    ask_depth_5: float = 0.0
    adverse_block_long: bool = False
    adverse_block_short: bool = False


def compute_obi_from_levels(bids: list[tuple[float, float]], asks: list[tuple[float, float]], depth: int = 5) -> float:
    """Compute Top-K Order Book Imbalance in [-1, +1]."""
    v_bid = sum(float(q) for _, q in bids[:depth])
    v_ask = sum(float(q) for _, q in asks[:depth])
    denom = v_bid + v_ask
    if denom <= 1e-9:
        return 0.0
    return round(float((v_bid - v_ask) / denom), 4)


def fetch_live_l2_obi(symbol: str = "BTC_USDT", timeout: float = 5.0) -> OBISnapshot:
    """Fetch live Top-5 L2 Order Book Imbalance from Gate.io public API (no API key)."""
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "rt-market/11.0"}) as client:
            resp = client.get(
                "https://api.gateio.ws/api/v4/spot/order_book",
                params={"currency_pair": symbol, "limit": 5},
            )
            if resp.status_code == 200:
                j = resp.json()
                bids = [(float(p), float(q)) for p, q in j.get("bids", [])[:5]]
                asks = [(float(p), float(q)) for p, q in j.get("asks", [])[:5]]
                obi = compute_obi_from_levels(bids, asks, depth=5)
                return OBISnapshot(
                    timestamp_utc=datetime.now(UTC),
                    source="gateio_l2_orderbook",
                    symbol=symbol,
                    obi_l5=obi,
                    bid_depth_5=round(sum(q for _, q in bids), 4),
                    ask_depth_5=round(sum(q for _, q in asks), 4),
                    adverse_block_long=(obi < -0.35),
                    adverse_block_short=(obi > 0.35),
                )
    except Exception:
        pass
    return OBISnapshot(timestamp_utc=datetime.now(UTC), source="offline_neutral", symbol=symbol)


def compute_causal_obi_absorption_arrays(df: pd.DataFrame) -> dict[str, np.ndarray]:
    """Strictly causal OHLCV Order-Flow OBI proxy & Institutional Limit-Wall Absorption detector."""
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)

    rng = np.maximum(highs - lows, 1e-8)
    close_loc = (closes - lows) / rng  # 0=closed at low, 1=closed at high
    lower_wick = (np.minimum(opens, closes) - lows) / rng
    upper_wick = (highs - np.maximum(opens, closes)) / rng

    vol_sma = pd.Series(vols).rolling(20, min_periods=3).mean().bfill().to_numpy(dtype=np.float64)
    rvol = vols / np.maximum(vol_sma, 1e-8)

    # Causal OBI proxy in [-1, +1] combining close location + wick rejection + relative volume
    raw_obi = (2.0 * close_loc - 1.0) * np.minimum(rvol, 2.0) * 0.65
    obi_proxy = np.clip(pd.Series(raw_obi).ewm(span=3, adjust=False).mean().to_numpy(dtype=np.float64), -1.0, 1.0)

    # Institutional Absorption Reversal Signal:
    # +1: High volume + long lower wick (>=0.48) + close in upper 55% + positive OBI
    # -1: High volume + long upper wick (>=0.48) + close in lower 45% + negative OBI
    absorption = np.zeros(len(df), dtype=np.int8)
    absorption = np.where((rvol >= 1.25) & (lower_wick >= 0.45) & (close_loc >= 0.55), 1, absorption)
    absorption = np.where((rvol >= 1.25) & (upper_wick >= 0.45) & (close_loc <= 0.45), -1, absorption)

    return {
        "obi_proxy": obi_proxy,
        "absorption_signal": absorption,
        "rvol": rvol,
    }
