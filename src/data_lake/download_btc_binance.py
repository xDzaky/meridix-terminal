"""Multi-Year BTC/USDT Historical Downloader (`src/data_lake/download_btc_binance.py`).

Primary source: Binance Public Data Vision (`https://data.binance.vision/`) monthly
klines archives for `BTCUSDT` (2020-2026) with zero REST rate limits.
Automatic fallback (essential when ISP blocks Binance): Public Yahoo Finance v8 Chart
API (`BTC-USD`) fetching real 2020-2026 daily OHLCV and up to 730 days of real 1H OHLCV.

Usage:
    python3 -m src.data_lake.download_btc_binance --start 2020-01-01 --end 2026-12-01
"""

from __future__ import annotations

import argparse
import asyncio
import io
import logging
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd

from src.data_lake.download_xau_dukascopy import (
    PARQUET_DIR,
    _save_dataframe,
    fetch_yahoo_history_df,
)

logger = logging.getLogger("rt_market.data_lake.btc")

BINANCE_VISION_URL = (
    "https://data.binance.vision/data/spot/monthly/klines/"
    "BTCUSDT/{interval}/BTCUSDT-{interval}-{year:04d}-{month:02d}.zip"
)


async def _try_binance_vision_sample_check() -> bool:
    """Fast 3-second connectivity check for Binance Vision (returns False if ISP-blocked)."""
    url = BINANCE_VISION_URL.format(interval="1d", year=2024, month=1)
    try:
        async with httpx.AsyncClient(timeout=3.5) as client:
            resp = await client.head(url)
            return resp.status_code == 200
    except Exception:
        return False


async def fetch_binance_vision_monthly(
    start_date: str,
    end_date: str,
    interval: str = "1h",
) -> pd.DataFrame:
    """Download monthly BTCUSDT klines from Binance Vision into a clean DataFrame."""
    start_dt = datetime.fromisoformat(start_date).replace(tzinfo=UTC)
    end_dt = min(datetime.fromisoformat(end_date).replace(tzinfo=UTC), datetime.now(UTC))

    months: list[tuple[int, int]] = []
    y, m = start_dt.year, start_dt.month
    while (y, m) <= (end_dt.year, end_dt.month):
        months.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1

    frames: list[pd.DataFrame] = []
    async with httpx.AsyncClient(timeout=15.0) as client:
        for year, month in months:
            url = BINANCE_VISION_URL.format(interval=interval, year=year, month=month)
            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    continue
                with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                    csv_name = zf.namelist()[0]
                    with zf.open(csv_name) as fp:
                        raw = pd.read_csv(
                            fp,
                            header=None,
                            usecols=[0, 1, 2, 3, 4, 5],
                            names=["open_time", "open", "high", "low", "close", "volume"],
                        )
                raw["timestamp_utc"] = pd.to_datetime(raw["open_time"], unit="ms", utc=True).map(
                    lambda ts: ts.isoformat()
                )
                raw["spread_bps"] = 8.0
                raw["source"] = "binance_vision"
                frames.append(
                    raw[["timestamp_utc", "open", "high", "low", "close", "volume", "spread_bps", "source"]]
                )
            except Exception:
                continue

    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    return df.drop_duplicates(subset=["timestamp_utc"]).sort_values("timestamp_utc").reset_index(drop=True)


async def download_btc_history(
    start_date: str = "2020-01-01",
    end_date: str = "2026-12-01",
    out_dir: Path | None = None,
) -> dict[str, Path]:
    """Download multi-year BTC/USDT (2020-2026) daily + hourly datasets into `data/parquet/`."""
    target_dir = out_dir or PARQUET_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[str, Path] = {}

    if await _try_binance_vision_sample_check():
        df_1h = await fetch_binance_vision_monthly(start_date, end_date, interval="1h")
        if not df_1h.empty:
            saved["1h"] = _save_dataframe(df_1h, target_dir / "btc_usdt_1h")
            logger.info("Saved BTC/USDT 1H from Binance Vision (%d bars)", len(df_1h))

    df_1d = await fetch_yahoo_history_df("BTC-USD", start_date, end_date, interval="1d")
    if not df_1d.empty:
        df_1d["spread_bps"] = 8.0
        p_1d = _save_dataframe(df_1d, target_dir / "btc_usdt_1d")
        saved["1d"] = p_1d
        logger.info("Saved BTC/USDT 1D (%d bars) -> %s", len(df_1d), p_1d)

    if "1h" not in saved:
        df_1h = await fetch_yahoo_history_df("BTC-USD", start_date, end_date, interval="1h")
        if not df_1h.empty:
            df_1h["spread_bps"] = 8.0
            p_1h = _save_dataframe(df_1h, target_dir / "btc_usdt_1h")
            saved["1h"] = p_1h
            logger.info("Saved BTC/USDT 1H (%d bars) -> %s", len(df_1h), p_1h)

    return saved


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="Download multi-year BTC/USDT historical data.")
    parser.add_argument("--start", default="2020-01-01")
    parser.add_argument("--end", default="2026-12-01")
    args = parser.parse_args()
    result = asyncio.run(download_btc_history(args.start, args.end))
    for tf, path in result.items():
        print(f"BTC/USDT [{tf}] -> {path}")


if __name__ == "__main__":
    main()
