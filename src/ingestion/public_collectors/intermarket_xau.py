"""Free Public XAU/USD Intermarket Collector (`intermarket_xau.py`).

Computes Gold/Silver Ratio (`XAU/XAG`) and `DXY` SMT Divergence using free public
Yahoo Finance (`GC=F`, `SI=F`, `DX-Y.NYB`) + FRED PIT (`DFII10`, `DTWEXBGS`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

import httpx
from pydantic import BaseModel


class XAUIntermarketSnapshot(BaseModel):
    timestamp_utc: datetime
    source: str
    gold_price: float = 0.0
    silver_price: float = 0.0
    xau_xag_ratio: float = 82.0
    xau_xag_5d_roc_pct: float = 0.0
    dxy_level: float = 104.0
    dxy_5d_roc_pct: float = 0.0
    smt_divergence: Literal["BULLISH_GOLD_SMT", "BEARISH_GOLD_SMT", "NONE"] = "NONE"
    macro_bias_mult: float = 1.0


def _yahoo_daily_closes(symbol: str, timeout: float = 6.0) -> list[float]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    with httpx.Client(timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}) as client:
        resp = client.get(url, params={"range": "15d", "interval": "1d"})
        if resp.status_code != 200:
            return []
        res = resp.json().get("chart", {}).get("result", [])
        if not res:
            return []
        closes = res[0].get("indicators", {}).get("quote", [{}])[0].get("close", [])
        return [float(x) for x in closes if x is not None]


def fetch_xau_intermarket_snapshot(timeout: float = 6.0) -> XAUIntermarketSnapshot:
    """Fetch Gold/Silver ratio & DXY SMT divergence from free Yahoo public endpoints."""
    try:
        gc = _yahoo_daily_closes("GC=F", timeout=timeout)
        si = _yahoo_daily_closes("SI=F", timeout=timeout)
        dx = _yahoo_daily_closes("DX-Y.NYB", timeout=timeout)
        if len(gc) >= 6 and len(si) >= 6 and len(dx) >= 6:
            g_now, g_prev = gc[-1], gc[-6]
            s_now, s_prev = si[-1], si[-6]
            d_now, d_prev = dx[-1], dx[-6]
            ratio_now = g_now / max(s_now, 1e-6)
            ratio_prev = g_prev / max(s_prev, 1e-6)
            ratio_roc = (ratio_now - ratio_prev) / max(ratio_prev, 1e-6) * 100.0
            dxy_roc = (d_now - d_prev) / max(d_prev, 1e-6) * 100.0
            gold_roc = (g_now - g_prev) / max(g_prev, 1e-6) * 100.0

            # SMT Divergence: Gold rising despite DXY rising = strong institutional safe-haven demand!
            smt: Literal["BULLISH_GOLD_SMT", "BEARISH_GOLD_SMT", "NONE"] = "NONE"
            mult = 1.0
            if gold_roc > 0.5 and dxy_roc > 0.25:
                smt = "BULLISH_GOLD_SMT"
                mult = 1.20
            elif gold_roc < -0.5 and dxy_roc < -0.25:
                smt = "BEARISH_GOLD_SMT"
                mult = 0.80
            elif dxy_roc < -0.4:
                mult = 1.15
            elif dxy_roc > 0.6:
                mult = 0.85

            return XAUIntermarketSnapshot(
                timestamp_utc=datetime.now(UTC),
                source="yahoo_public_intermarket",
                gold_price=round(g_now, 2),
                silver_price=round(s_now, 2),
                xau_xag_ratio=round(ratio_now, 2),
                xau_xag_5d_roc_pct=round(ratio_roc, 2),
                dxy_level=round(d_now, 2),
                dxy_5d_roc_pct=round(dxy_roc, 2),
                smt_divergence=smt,
                macro_bias_mult=mult,
            )
    except Exception:
        pass
    return XAUIntermarketSnapshot(timestamp_utc=datetime.now(UTC), source="offline_neutral")
