"""Free Public Mempool.space Bitcoin On-Chain Collector (`mempool_onchain.py`).

Endpoints (no API key):
- `GET https://mempool.space/api/v1/fees/recommended`
- `GET https://mempool.space/api/v1/difficulty-adjustment`
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

import httpx
from pydantic import BaseModel


class MempoolOnChainSnapshot(BaseModel):
    timestamp_utc: datetime
    source: str
    fastest_fee_sat_vb: int = 10
    half_hour_fee_sat_vb: int = 8
    hour_fee_sat_vb: int = 6
    difficulty_change_pct: float = 0.0
    fee_pressure_regime: Literal["NORMAL", "ELEVATED", "CONGESTION_ALERT"] = "NORMAL"
    risk_throttle_mult: float = 1.0


def fetch_mempool_onchain_snapshot(timeout: float = 6.0) -> MempoolOnChainSnapshot:
    """Fetch live Bitcoin mempool fee pressure and miner difficulty adjustment."""
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "rt-market/9.0"}) as client:
            r_fee = client.get("https://mempool.space/api/v1/fees/recommended")
            r_diff = client.get("https://mempool.space/api/v1/difficulty-adjustment")
            if r_fee.status_code == 200:
                f = r_fee.json()
                fastest = int(f.get("fastestFee", 10))
                half_hr = int(f.get("halfHourFee", 8))
                hr_fee = int(f.get("hourFee", 6))
                diff_chg = float(r_diff.json().get("difficultyChange", 0.0)) if r_diff.status_code == 200 else 0.0
                regime: Literal["NORMAL", "ELEVATED", "CONGESTION_ALERT"] = (
                    "CONGESTION_ALERT" if fastest >= 80 else ("ELEVATED" if fastest >= 35 else "NORMAL")
                )
                throttle = 0.75 if regime == "CONGESTION_ALERT" else (0.90 if regime == "ELEVATED" else 1.0)
                return MempoolOnChainSnapshot(
                    timestamp_utc=datetime.now(UTC),
                    source="mempool_space_public",
                    fastest_fee_sat_vb=fastest,
                    half_hour_fee_sat_vb=half_hr,
                    hour_fee_sat_vb=hr_fee,
                    difficulty_change_pct=round(diff_chg, 2),
                    fee_pressure_regime=regime,
                    risk_throttle_mult=throttle,
                )
    except Exception:
        pass
    return MempoolOnChainSnapshot(timestamp_utc=datetime.now(UTC), source="offline_neutral")
