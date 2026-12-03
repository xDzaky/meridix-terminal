"""Intermarket Macro Leader (SP500 + DXY) & Prolonged Fear Contrarian Engine (`src/quant/intermarket_v12.py`).

Implements PRD v12 Section 3.3 (100% Causal, Point-in-Time Shifted 1 Closed Daily Bar):
1. SP500 & DXY Synchronization Gate:
   - Risk-Off Sync (`SP500 < EMA20` & `SP500_5d_ROC < -2.0%` AND `DXY > EMA20` & `DXY_5d_ROC > +0.8%`):
     penalizes LONGs (`-25 pts` / blocks weak longs) and boosts SHORTs.
   - DXY Exhaustion Trigger (`DXY < EMA20` & `DXY_5d_ROC < -0.5%`):
     grants `1.25x` Green-Light multiplier to XAU/USD & BTC/USDT LONGS.
2. Prolonged Extreme Fear Contrarian Filter (Alternative.me `F&G Index`):
   - Tracks `consecutive_fear_days` (`F&G < 25`).
   - When `consecutive_fear_days >= 21`, qualifies Contrarian Bottom bias (`+15 pts` reversal boost).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
from pydantic import BaseModel

from src.data_lake.loader_duckdb import get_data_lake
from src.quant.indicators import ema


class IntermarketV12Snapshot(BaseModel):
    timestamp_utc: datetime
    sp500_close: float = 0.0
    sp500_5d_roc_pct: float = 0.0
    dxy_close: float = 0.0
    dxy_5d_roc_pct: float = 0.0
    risk_off_sync: bool = False
    dxy_exhaustion_greenlight: bool = False
    fng_value: int = 50
    consecutive_fear_days: int = 0
    contrarian_bottom_qualified: bool = False


def _load_daily_series(path: Path) -> pd.DataFrame | None:
    if not path.exists():
        return None
    df = pd.read_csv(path)
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
    return df.sort_values("timestamp_utc").drop_duplicates(subset=["timestamp_utc"]).reset_index(drop=True)


def project_intermarket_v12_to_ltf(timestamps: pd.Series) -> dict[str, np.ndarray]:
    """Strictly causal Point-in-Time projection of SP500, DXY, and F&G onto 1H/15m timestamps."""
    n = len(timestamps)
    ts_df = pd.DataFrame({"timestamp_utc": pd.to_datetime(timestamps, utc=True)})
    lake = get_data_lake()

    risk_off = np.zeros(n, dtype=bool)
    dxy_green = np.zeros(n, dtype=bool)
    fear_days = np.zeros(n, dtype=np.int32)

    sp = _load_daily_series(lake.data_dir / "sp500_1d.csv.gz")
    dx = _load_daily_series(lake.data_dir / "dxy_1d.csv.gz")
    fg = _load_daily_series(lake.data_dir / "fng_daily.csv.gz")

    if sp is not None and dx is not None and len(sp) >= 25 and len(dx) >= 25:
        sp_c = sp["close"].to_numpy(dtype=np.float64)
        sp_e20 = ema(sp_c, 20)
        sp_roc5 = (sp_c / np.maximum(np.roll(sp_c, 5), 1e-8) - 1.0) * 100.0
        sp_roc5[:5] = 0.0
        sp_f = pd.DataFrame(
            {
                "timestamp_utc": sp["timestamp_utc"],
                "sp_bear": ((sp_c < sp_e20) & (sp_roc5 < -2.0)).astype(np.int8),
            }
        )
        sp_f["sp_bear"] = sp_f["sp_bear"].shift(1).fillna(0)

        dx_c = dx["close"].to_numpy(dtype=np.float64)
        dx_e20 = ema(dx_c, 20)
        dx_roc5 = (dx_c / np.maximum(np.roll(dx_c, 5), 1e-8) - 1.0) * 100.0
        dx_roc5[:5] = 0.0
        dx_f = pd.DataFrame(
            {
                "timestamp_utc": dx["timestamp_utc"],
                "dx_bull": ((dx_c > dx_e20) & (dx_roc5 > 0.8)).astype(np.int8),
                "dx_exh": ((dx_c < dx_e20) & (dx_roc5 < -0.5)).astype(np.int8),
            }
        )
        dx_f["dx_bull"] = dx_f["dx_bull"].shift(1).fillna(0)
        dx_f["dx_exh"] = dx_f["dx_exh"].shift(1).fillna(0)

        m_sp = pd.merge_asof(ts_df, sp_f, on="timestamp_utc", direction="backward")
        m_dx = pd.merge_asof(ts_df, dx_f, on="timestamp_utc", direction="backward")
        risk_off = (m_sp["sp_bear"].fillna(0).to_numpy() == 1) & (m_dx["dx_bull"].fillna(0).to_numpy() == 1)
        dxy_green = m_dx["dx_exh"].fillna(0).to_numpy() == 1

    if fg is not None and len(fg) >= 5:
        vals = fg["fng_value"].to_numpy(dtype=np.int32)
        streak = np.zeros(len(vals), dtype=np.int32)
        run = 0
        for idx, v in enumerate(vals):
            if v < 25:
                run += 1
            else:
                run = 0
            streak[idx] = run
        fg_f = pd.DataFrame({"timestamp_utc": fg["timestamp_utc"], "fear_days": streak})
        fg_f["fear_days"] = fg_f["fear_days"].shift(1).fillna(0)
        m_fg = pd.merge_asof(ts_df, fg_f, on="timestamp_utc", direction="backward")
        fear_days = m_fg["fear_days"].fillna(0).to_numpy(dtype=np.int32)

    return {
        "sp500_dxy_risk_off": risk_off,
        "dxy_exhaustion_greenlight": dxy_green,
        "consecutive_fear_days": fear_days,
        "contrarian_bottom_qualified": fear_days >= 21,
    }


def fetch_intermarket_v12_snapshot(timeout: float = 6.0) -> IntermarketV12Snapshot:
    """Fetch live snapshot of SP500, DXY, and Alternative.me F&G consecutive fear days."""
    lake = get_data_lake()
    sp = _load_daily_series(lake.data_dir / "sp500_1d.csv.gz")
    dx = _load_daily_series(lake.data_dir / "dxy_1d.csv.gz")
    sp_c = float(sp["close"].iloc[-1]) if sp is not None and len(sp) else 0.0
    sp_roc = round((sp_c / float(sp["close"].iloc[-6]) - 1.0) * 100.0, 2) if sp is not None and len(sp) >= 6 else 0.0
    dx_c = float(dx["close"].iloc[-1]) if dx is not None and len(dx) else 0.0
    dx_roc = round((dx_c / float(dx["close"].iloc[-6]) - 1.0) * 100.0, 2) if dx is not None and len(dx) >= 6 else 0.0

    fng_val, consec = 50, 0
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "rt-market/12.0"}) as client:
            r = client.get("https://api.alternative.me/fng/", params={"limit": 60})
            if r.status_code == 200:
                rows = r.json().get("data", [])
                if rows:
                    fng_val = int(rows[0]["value"])
                    for row in rows:
                        if int(row["value"]) < 25:
                            consec += 1
                        else:
                            break
    except Exception:
        fg = _load_daily_series(lake.data_dir / "fng_daily.csv.gz")
        if fg is not None and len(fg):
            fng_val = int(fg["fng_value"].iloc[-1])
            for v in reversed(fg["fng_value"].tolist()):
                if int(v) < 25:
                    consec += 1
                else:
                    break

    return IntermarketV12Snapshot(
        timestamp_utc=datetime.now(UTC),
        sp500_close=round(sp_c, 2),
        sp500_5d_roc_pct=sp_roc,
        dxy_close=round(dx_c, 2),
        dxy_5d_roc_pct=dx_roc,
        risk_off_sync=(sp_roc < -2.0 and dx_roc > 0.8),
        dxy_exhaustion_greenlight=(dx_roc < -0.5),
        fng_value=fng_val,
        consecutive_fear_days=consec,
        contrarian_bottom_qualified=(consec >= 21),
    )
