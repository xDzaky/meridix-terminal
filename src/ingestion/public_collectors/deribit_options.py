"""Free Public Deribit BTC Options Collector (`deribit_options.py`).

Endpoint (no API key):
`GET https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=BTC&kind=option`

Extracts:
- Average Implied Volatility (IV / DVOL proxy)
- Put/Call Open Interest Ratio (PCR)
- High-OI Call Wall & Put Wall strikes (institutional liquidity magnets)
- Approximate Max Pain strike & IV volatility regime (`CALM`, `ELEVATED`, `PANIC`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

import httpx
import numpy as np
from pydantic import BaseModel


class DeribitOptionsSnapshot(BaseModel):
    timestamp_utc: datetime
    source: str
    currency: str = "BTC"
    active_contracts: int = 0
    avg_mark_iv_pct: float = 55.0
    put_call_oi_ratio: float = 0.70
    call_wall_strike: float | None = None
    put_wall_strike: float | None = None
    max_pain_strike: float | None = None
    iv_regime: Literal["CALM", "ELEVATED", "PANIC"] = "ELEVATED"
    sl_iv_multiplier: float = 1.0  # > 1.0 widens SL & scales down size in panic IV


def parse_deribit_option_summaries(rows: list[dict[str, Any]], source: str = "deribit_public_v2") -> DeribitOptionsSnapshot:
    """Parse Deribit option book summaries into IV, PCR, Call/Put Walls, and Max Pain."""
    if not rows:
        return DeribitOptionsSnapshot(timestamp_utc=datetime.now(UTC), source="offline_neutral")

    ivs: list[float] = []
    call_oi_by_strike: dict[float, float] = {}
    put_oi_by_strike: dict[float, float] = {}
    total_call_oi = 0.0
    total_put_oi = 0.0

    for row in rows:
        name = str(row.get("instrument_name", ""))
        parts = name.split("-")
        if len(parts) < 4:
            continue
        try:
            strike = float(parts[2])
        except ValueError:
            continue
        opt_type = parts[3].upper()
        oi = float(row.get("open_interest", 0.0) or 0.0)
        mark_iv = float(row.get("mark_iv", 0.0) or 0.0)
        if 5.0 <= mark_iv <= 250.0 and oi > 0.0:
            ivs.append(mark_iv)
        if opt_type == "C":
            total_call_oi += oi
            call_oi_by_strike[strike] = call_oi_by_strike.get(strike, 0.0) + oi
        elif opt_type == "P":
            total_put_oi += oi
            put_oi_by_strike[strike] = put_oi_by_strike.get(strike, 0.0) + oi

    avg_iv = float(np.median(ivs)) if ivs else 55.0
    pcr = (total_put_oi / total_call_oi) if total_call_oi > 1e-6 else 0.70
    call_wall = max(call_oi_by_strike.items(), key=lambda kv: kv[1])[0] if call_oi_by_strike else None
    put_wall = max(put_oi_by_strike.items(), key=lambda kv: kv[1])[0] if put_oi_by_strike else None

    # Approximate Max Pain: strike minimizing total option buyer intrinsic payout
    all_strikes = sorted(set(call_oi_by_strike.keys()) | set(put_oi_by_strike.keys()))
    max_pain = None
    if all_strikes:
        best_pain = float("inf")
        # Subsample up to 40 strikes with highest OI for O(K^2) speed
        top_strikes = sorted(
            all_strikes,
            key=lambda s: call_oi_by_strike.get(s, 0.0) + put_oi_by_strike.get(s, 0.0),
            reverse=True,
        )[:40]
        for cand in top_strikes:
            pain = sum(max(0.0, cand - k) * oi for k, oi in call_oi_by_strike.items()) + sum(
                max(0.0, k - cand) * oi for k, oi in put_oi_by_strike.items()
            )
            if pain < best_pain:
                best_pain = pain
                max_pain = cand

    iv_regime: Literal["CALM", "ELEVATED", "PANIC"] = (
        "PANIC" if avg_iv >= 75.0 else ("ELEVATED" if avg_iv >= 52.0 else "CALM")
    )
    sl_mult = 1.25 if iv_regime == "PANIC" else (1.05 if iv_regime == "ELEVATED" else 0.95)

    return DeribitOptionsSnapshot(
        timestamp_utc=datetime.now(UTC),
        source=source,
        active_contracts=len(rows),
        avg_mark_iv_pct=round(avg_iv, 2),
        put_call_oi_ratio=round(pcr, 4),
        call_wall_strike=call_wall,
        put_wall_strike=put_wall,
        max_pain_strike=max_pain,
        iv_regime=iv_regime,
        sl_iv_multiplier=sl_mult,
    )


def fetch_deribit_btc_options_snapshot(timeout: float = 8.0) -> DeribitOptionsSnapshot:
    """Fetch live BTC options book summary from Deribit Public API v2."""
    url = "https://www.deribit.com/api/v2/public/get_book_summary_by_currency"
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "rt-market/9.0"}) as client:
            resp = client.get(url, params={"currency": "BTC", "kind": "option"})
            if resp.status_code == 200:
                payload = resp.json()
                rows = payload.get("result", [])
                if isinstance(rows, list) and rows:
                    return parse_deribit_option_summaries(rows, source="deribit_public_v2")
    except Exception:
        pass
    return DeribitOptionsSnapshot(timestamp_utc=datetime.now(UTC), source="offline_neutral")
