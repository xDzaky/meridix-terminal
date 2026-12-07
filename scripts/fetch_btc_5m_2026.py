"""Fill missing Nov 2026 daily zips + Dec 5-6 2026 live 5m bars into data/parquet/btc_usdt_5m_2026.csv.gz."""

from __future__ import annotations

import concurrent.futures
import io
import json
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

OUT_PATH = Path("data/parquet/btc_usdt_5m_2026.csv.gz")


def _parse_binance_csv(raw_bytes: bytes) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for line in raw_bytes.decode("utf-8", errors="ignore").splitlines():
        parts = line.split(",")
        if len(parts) < 6:
            continue
        try:
            ts_raw = int(parts[0])
            ts_ms = ts_raw // 1000 if ts_raw > 10**14 else ts_raw
            dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC)
            rows.append(
                {
                    "timestamp_utc": dt.isoformat(),
                    "open": float(parts[1]),
                    "high": float(parts[2]),
                    "low": float(parts[3]),
                    "close": float(parts[4]),
                    "volume": float(parts[5]),
                    "source": "binance_vision_5m",
                }
            )
        except Exception:
            continue
    return rows


def _download_day(ymd: str) -> tuple[str, list[dict[str, object]]]:
    url = f"https://data.binance.vision/data/spot/daily/klines/BTCUSDT/5m/BTCUSDT-5m-{ymd}.zip"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return ymd, _parse_binance_csv(zf.read(zf.namelist()[0]))
    except Exception:
        return ymd, []


def _fetch_hyperliquid_recent() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    start_ms = int(datetime(2026, 12, 4, 20, 0, tzinfo=UTC).timestamp() * 1000)
    end_ms = int(datetime.now(tz=UTC).timestamp() * 1000)
    body = json.dumps({
        "type": "candleSnapshot",
        "req": {"coin": "BTC", "interval": "5m", "startTime": start_ms, "endTime": end_ms},
    }).encode("utf-8")
    try:
        req = urllib.request.Request(
            "https://api.hyperliquid.xyz/info",
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for k in data:
            dt = datetime.fromtimestamp(int(k["t"]) / 1000.0, tz=UTC)
            rows.append(
                {
                    "timestamp_utc": dt.isoformat(),
                    "open": float(k["o"]),
                    "high": float(k["h"]),
                    "low": float(k["l"]),
                    "close": float(k["c"]),
                    "volume": float(k["v"]),
                    "source": "hyperliquid_5m",
                }
            )
    except Exception as e:
        print(f"Hyperliquid recent fallback note: {e}")
    return rows


def main() -> None:
    existing = pd.read_csv(OUT_PATH)
    days = [f"2026-11-{d:02d}" for d in range(1, 31)] + ["2026-12-05", "2026-12-06"]
    added: list[dict[str, object]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for ymd, rows in pool.map(_download_day, days):
            if rows:
                added.extend(rows)
                print(f"OK daily {ymd}: {len(rows)} bars")
            else:
                print(f"MISS daily {ymd}")

    rest_rows = _fetch_hyperliquid_recent()
    print(f"Hyperliquid Dec 4-6: {len(rest_rows)} bars")
    added.extend(rest_rows)

    df = pd.concat([existing, pd.DataFrame(added)], ignore_index=True)
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True, format="ISO8601")
    df = df.sort_values("timestamp_utc").drop_duplicates(subset=["timestamp_utc"], keep="first").reset_index(drop=True)
    df.to_csv(OUT_PATH, index=False, compression="gzip")

    # Verify zero gaps in 2026
    df_2026 = df[df["timestamp_utc"] >= "2026-01-01"]
    diffs = df_2026["timestamp_utc"].diff().dropna()
    max_gap = diffs.max()
    print(
        f"SAVED {OUT_PATH}: total={len(df)} bars | 2026={len(df_2026)} bars | "
        f"{df['timestamp_utc'].iloc[0]} -> {df['timestamp_utc'].iloc[-1]} | max_gap_2026={max_gap}"
    )


if __name__ == "__main__":
    main()
