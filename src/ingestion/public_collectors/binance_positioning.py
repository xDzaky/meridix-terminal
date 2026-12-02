"""Free Public BTC Futures Positioning & Taker Ratio Collector (`binance_positioning.py`).

Primary: Binance USDS-M Futures Public Data API (no API key required):
- `/futures/data/topLongShortPositionRatio` (Smart Money Top-Trader Positioning)
- `/futures/data/globalLongShortAccountRatio` (Retail Global Account Positioning)
- `/futures/data/takerlongshortRatio` (Native Taker Buy/Sell CVD Ratio)
- `/futures/data/openInterestHist` (Open Interest in USD)

Fallback (when ISP blocks `fapi.binance.com`): Gate.io USDT Perpetual Public `contract_stats`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

import httpx
from pydantic import BaseModel


class PositioningSnapshot(BaseModel):
    timestamp_utc: datetime
    source: str
    symbol: str = "BTCUSDT"
    top_trader_ls_ratio: float = 1.0
    global_retail_ls_ratio: float = 1.0
    taker_buy_sell_ratio: float = 1.0
    open_interest_usd: float = 0.0
    smart_vs_retail_divergence: float = 0.0  # > 0 bullish smart money vs retail; < 0 bearish
    positioning_bias: Literal["BULLISH", "BEARISH", "NEUTRAL"] = "NEUTRAL"
    confluence_bonus_pts: float = 0.0  # -15.0 to +15.0


def compute_positioning_signal(
    top_ls: float,
    global_ls: float,
    taker_ratio: float,
    oi_usd: float,
    source: str,
) -> PositioningSnapshot:
    """Compute Smart Money vs. Retail Divergence and directional bonus points."""
    # Positive when Top Traders are more long than Retail (smart money accumulating while retail shorts)
    divergence = round(top_ls - global_ls, 4)
    bonus = 0.0
    if top_ls >= 1.15 and global_ls <= 1.05 and taker_ratio >= 1.05:
        bonus = 15.0
    elif top_ls <= 0.88 and global_ls >= 1.05 and taker_ratio <= 0.95:
        bonus = -15.0
    else:
        bonus = max(-12.0, min(12.0, (divergence * 12.0) + ((taker_ratio - 1.0) * 35.0)))

    bias: Literal["BULLISH", "BEARISH", "NEUTRAL"] = (
        "BULLISH" if bonus >= 5.0 else ("BEARISH" if bonus <= -5.0 else "NEUTRAL")
    )
    return PositioningSnapshot(
        timestamp_utc=datetime.now(UTC),
        source=source,
        top_trader_ls_ratio=round(top_ls, 4),
        global_retail_ls_ratio=round(global_ls, 4),
        taker_buy_sell_ratio=round(taker_ratio, 4),
        open_interest_usd=round(oi_usd, 2),
        smart_vs_retail_divergence=divergence,
        positioning_bias=bias,
        confluence_bonus_pts=round(bonus, 2),
    )


def fetch_btc_positioning_snapshot(period: str = "1h", timeout: float = 6.0) -> PositioningSnapshot:
    """Fetch live BTC positioning snapshot from Binance Public Futures or Gate.io fallback."""
    # 1. Try Binance USDS-M Public Data API
    base = "https://fapi.binance.com/futures/data"
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "rt-market/9.0"}) as client:
            r_top = client.get(f"{base}/topLongShortPositionRatio", params={"symbol": "BTCUSDT", "period": period, "limit": 1})
            r_glb = client.get(f"{base}/globalLongShortAccountRatio", params={"symbol": "BTCUSDT", "period": period, "limit": 1})
            r_tkr = client.get(f"{base}/takerlongshortRatio", params={"symbol": "BTCUSDT", "period": period, "limit": 1})
            r_oi = client.get(f"{base}/openInterestHist", params={"symbol": "BTCUSDT", "period": period, "limit": 1})
            if r_top.status_code == 200 and r_glb.status_code == 200 and r_tkr.status_code == 200:
                top_ls = float(r_top.json()[-1]["longShortRatio"])
                glb_ls = float(r_glb.json()[-1]["longShortRatio"])
                tkr = float(r_tkr.json()[-1]["buySellRatio"])
                oi_val = float(r_oi.json()[-1]["sumOpenInterestValue"]) if r_oi.status_code == 200 else 0.0
                return compute_positioning_signal(top_ls, glb_ls, tkr, oi_val, source="binance_fapi_public")
    except Exception:
        pass

    # 2. Fallback: Gate.io USDT Perpetual Public contract_stats (ISP-friendly)
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "rt-market/9.0"}) as client:
            r_gate = client.get(
                "https://api.gateio.ws/api/v4/futures/usdt/contract_stats",
                params={"contract": "BTC_USDT", "interval": "1h", "limit": 1},
            )
            if r_gate.status_code == 200 and r_gate.json():
                row = r_gate.json()[-1]
                top_ls = float(row.get("top_lsr_size", 1.0) or 1.0)
                glb_ls = float(row.get("lsr_account", 1.0) or 1.0)
                tkr = float(row.get("lsr_taker", 1.0) or 1.0)
                oi_val = float(row.get("open_interest_usd", 0.0) or 0.0)
                return compute_positioning_signal(top_ls, glb_ls, tkr, oi_val, source="gateio_public_stats")
    except Exception:
        pass

    return PositioningSnapshot(timestamp_utc=datetime.now(UTC), source="offline_neutral")
