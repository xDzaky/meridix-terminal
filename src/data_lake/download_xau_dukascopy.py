"""Multi-Year XAU/USD Historical Downloader (`src/data_lake/download_xau_dukascopy.py`).

Primary source: Dukascopy (`dukascopy-go` CLI / Python binding) for real bid/ask
multi-year XAU/USD data (2020-2026) directly into Parquet.
Automatic fallback: Public Yahoo Finance v8 Chart API (`GC=F`, COMEX Gold Futures)
fetching real 2020-2026 daily OHLCV and up to 730 days of real 1H OHLCV.

Usage:
    python3 -m src.data_lake.download_xau_dukascopy --start 2020-01-01 --end 2026-12-01
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd

from src.core.config import PROJECT_ROOT

logger = logging.getLogger("rt_market.data_lake.xau")

PARQUET_DIR = PROJECT_ROOT / "data" / "parquet"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"


def _has_pyarrow() -> bool:
    try:
        import pyarrow  # noqa: F401

        return True
    except (ImportError, OSError):
        return False


def _save_dataframe(df: pd.DataFrame, stem_path: Path) -> Path:
    stem_path.parent.mkdir(parents=True, exist_ok=True)
    if _has_pyarrow():
        out = stem_path.with_suffix(".parquet")
        df.to_parquet(out, index=False)
        return out
    out = stem_path.with_suffix(".csv.gz")
    df.to_csv(out, index=False, compression="gzip")
    return out


async def fetch_yahoo_history_df(
    symbol: str,
    start_date: str,
    end_date: str,
    interval: str = "1d",
) -> pd.DataFrame:
    """Fetch real historical OHLCV from Yahoo Finance v8 Chart API."""
    start_dt = datetime.fromisoformat(start_date).replace(tzinfo=UTC)
    end_dt = min(
        datetime.fromisoformat(end_date).replace(tzinfo=UTC),
        datetime.now(UTC),
    )
    if interval in {"1h", "60m"}:
        # Yahoo Finance 1h history supports up to ~729 days back
        earliest_1h = datetime.now(UTC).timestamp() - 720 * 86400
        period1 = max(int(start_dt.timestamp()), int(earliest_1h))
    else:
        period1 = int(start_dt.timestamp())
    period2 = int(end_dt.timestamp())
    if period2 <= period1:
        return pd.DataFrame()

    async with httpx.AsyncClient(
        timeout=20.0,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) rt-market/3.0"},
    ) as client:
        resp = await client.get(
            YAHOO_CHART_URL.format(symbol=symbol),
            params={
                "period1": period1,
                "period2": period2,
                "interval": interval,
                "includePrePost": "false",
            },
        )
        resp.raise_for_status()
        payload_list = resp.json().get("chart", {}).get("result") or []
        if not payload_list:
            return pd.DataFrame()

        payload = payload_list[0]
        timestamps = payload.get("timestamp") or []
        quote = (payload.get("indicators", {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []

        rows: list[dict[str, object]] = []
        for idx, raw_ts in enumerate(timestamps):
            o = opens[idx] if idx < len(opens) else None
            h = highs[idx] if idx < len(highs) else None
            lo = lows[idx] if idx < len(lows) else None
            c = closes[idx] if idx < len(closes) else None
            if o is None or h is None or lo is None or c is None:
                continue
            if float(o) <= 0 or float(h) <= 0 or float(lo) <= 0 or float(c) <= 0:
                continue
            v_raw = volumes[idx] if idx < len(volumes) and volumes[idx] is not None else 0.0
            rows.append(
                {
                    "timestamp_utc": datetime.fromtimestamp(int(raw_ts), tz=UTC).isoformat(),
                    "open": round(float(o), 2),
                    "high": round(max(float(h), float(o), float(c)), 2),
                    "low": round(min(float(lo), float(o), float(c)), 2),
                    "close": round(float(c), 2),
                    "volume": round(max(float(v_raw), 1.0), 2),
                    "spread_bps": 2.5,
                    "source": f"yahoo_{symbol}",
                }
            )
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows).drop_duplicates(subset=["timestamp_utc"]).sort_values("timestamp_utc")
        return df.reset_index(drop=True)


def _try_dukascopy_go_cli(start_date: str, end_date: str, out_dir: Path) -> Path | None:
    """Invoke `dukascopy-go` CLI if installed on PATH."""
    binary = shutil.which("dukascopy-go")
    if not binary:
        return None
    out_file = out_dir / "xau_usd_1h.parquet"
    cmd = [
        binary,
        "-i",
        "xauusd",
        "-from",
        start_date,
        "-to",
        end_date,
        "-t",
        "h1",
        "-f",
        "parquet",
        "-o",
        str(out_file),
    ]
    try:
        subprocess.run(cmd, check=True, timeout=180, capture_output=True)
        if out_file.is_file() and out_file.stat().st_size > 0:
            return out_file
    except Exception as exc:
        logger.warning("dukascopy-go CLI failed, falling back to Yahoo Finance GC=F: %s", exc)
    return None


async def download_xau_history(
    start_date: str = "2020-01-01",
    end_date: str = "2026-12-01",
    out_dir: Path | None = None,
) -> dict[str, Path]:
    """Download multi-year XAU/USD (2020-2026) daily + hourly datasets into `data/parquet/`."""
    target_dir = out_dir or PARQUET_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[str, Path] = {}

    duka_path = _try_dukascopy_go_cli(start_date, end_date, target_dir)
    if duka_path is not None:
        saved["1h"] = duka_path
        logger.info("Downloaded XAU/USD 1H from dukascopy-go -> %s", duka_path)

    df_1d = await fetch_yahoo_history_df("GC=F", start_date, end_date, interval="1d")
    if not df_1d.empty:
        p_1d = _save_dataframe(df_1d, target_dir / "xau_usd_1d")
        saved["1d"] = p_1d
        logger.info("Saved XAU/USD 1D (%d bars) -> %s", len(df_1d), p_1d)

    if "1h" not in saved:
        df_1h = await fetch_yahoo_history_df("GC=F", start_date, end_date, interval="1h")
        if not df_1h.empty:
            p_1h = _save_dataframe(df_1h, target_dir / "xau_usd_1h")
            saved["1h"] = p_1h
            logger.info("Saved XAU/USD 1H (%d bars) -> %s", len(df_1h), p_1h)

    return saved


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="Download multi-year XAU/USD historical data.")
    parser.add_argument("--start", default="2020-01-01")
    parser.add_argument("--end", default="2026-12-01")
    args = parser.parse_args()
    result = asyncio.run(download_xau_history(args.start, args.end))
    for tf, path in result.items():
        print(f"XAU/USD [{tf}] -> {path}")


if __name__ == "__main__":
    main()
