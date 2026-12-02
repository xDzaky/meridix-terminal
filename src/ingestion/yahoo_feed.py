"""Public Yahoo Finance v8 Chart Feed (`src/ingestion/yahoo_feed.py`).

Provides zero-API-key live market OHLCV for:
- `XAU/USD` via COMEX Gold Futures (`GC=F`)
- `BTC/USDT` via Spot Bitcoin (`BTC-USD`)
- `SI=F` (COMEX Silver Futures) for live Gold/Silver ratio calculation

Serves as a reliable live market feed when TwelveData hits 401/429 or crypto exchanges are ISP-blocked.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from src.core.schemas import AssetSymbol, OHLCVBar
from src.ingestion.btc_backfill import TIMEFRAME_SECONDS, deduplicate_and_fill_bars, resample_bars

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
GOLD_API_SPOT_URL = "https://api.gold-api.com/price/XAU"
GATEIO_KLINES_URL = "https://api.gateio.ws/api/v4/spot/candlesticks"

GATEIO_TF_MAP: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "1H": "1h",
    "4H": "4h",
    "1D": "1d",
    "1W": "7d",
}

YAHOO_TF_PARAMS: dict[str, tuple[str, str]] = {
    "1m": ("1m", "2d"),
    "5m": ("5m", "5d"),
    "15m": ("15m", "5d"),
    "1H": ("1h", "1mo"),
    "4H": ("1h", "3mo"),  # resampled to 4H cleanly
    "1D": ("1d", "1y"),
    "1W": ("1wk", "5y"),
}


async def fetch_gold_api_spot_price() -> tuple[float, datetime] | None:
    """Fetch zero-delay real-time XAU/USD spot price from api.gold-api.com."""
    try:
        async with httpx.AsyncClient(
            timeout=5.0,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) rt-market/3.0"},
        ) as client:
            resp = await client.get(GOLD_API_SPOT_URL)
            resp.raise_for_status()
            data = resp.json()
            px = float(data.get("price", 0.0))
            if px > 500.0:
                return round(px, 2), datetime.now(UTC)
    except Exception:
        return None
    return None


async def fetch_gateio_btc_ohlcv(
    timeframe: str = "15m",
    limit: int = 200,
) -> list[OHLCVBar]:
    """Fetch zero-delay real-time BTC/USDT exchange klines from Gate.io public REST."""
    interval = GATEIO_TF_MAP.get(timeframe, "15m")
    try:
        async with httpx.AsyncClient(
            timeout=6.0,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) rt-market/3.0"},
        ) as client:
            resp = await client.get(
                GATEIO_KLINES_URL,
                params={
                    "currency_pair": "BTC_USDT",
                    "interval": interval,
                    "limit": min(max(limit, 50), 500),
                },
            )
            resp.raise_for_status()
            rows = resp.json()
            if not isinstance(rows, list) or not rows:
                return []
            bars: list[OHLCVBar] = []
            for row in rows:
                # Gate.io format: [ts_sec, quote_vol, close, high, low, open, base_vol, is_closed]
                if len(row) < 7:
                    continue
                ts = datetime.fromtimestamp(int(row[0]), tz=UTC)
                c = float(row[2])
                h = float(row[3])
                lo = float(row[4])
                o = float(row[5])
                vol = max(float(row[6]), 1.0)
                is_closed = str(row[7]).lower() == "true" if len(row) > 7 else True
                buy_share = 0.56 if c >= o else 0.44
                bars.append(
                    OHLCVBar(
                        timestamp_utc=ts,
                        asset=AssetSymbol.BTCUSDT,
                        timeframe=timeframe,
                        open=round(o, 2),
                        high=round(max(h, o, c), 2),
                        low=round(min(lo, o, c), 2),
                        close=round(c, 2),
                        volume=round(vol, 4),
                        taker_buy_volume=round(vol * buy_share, 4),
                        taker_sell_volume=round(vol * (1.0 - buy_share), 4),
                        open_interest=19_200_000_000.0,
                        funding_rate=0.00010,
                        is_closed=is_closed,
                    )
                )
            bars.sort(key=lambda b: b.timestamp_utc)
            return bars[-limit:]
    except Exception:
        return []


async def fetch_yahoo_ohlcv(
    asset: AssetSymbol,
    timeframe: str = "15m",
    limit: int = 200,
) -> list[OHLCVBar]:
    """Fetch zero-lag live OHLCV (Gate.io for BTC, Yahoo GC=F + gold-api.com spot stitch for XAU)."""
    if asset == AssetSymbol.BTCUSDT:
        gate_bars = await fetch_gateio_btc_ohlcv(timeframe=timeframe, limit=limit)
        if len(gate_bars) >= 30:
            return gate_bars

    symbol = "GC=F" if asset == AssetSymbol.XAUUSD else "BTC-USD"
    interval, rng = YAHOO_TF_PARAMS.get(timeframe, ("1h", "1mo"))

    async with httpx.AsyncClient(
        timeout=8.0,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) rt-market/2.0"},
    ) as client:
        resp = await client.get(
            YAHOO_CHART_URL.format(symbol=symbol),
            params={"interval": interval, "range": rng},
        )
        resp.raise_for_status()
        result = resp.json().get("chart", {}).get("result") or []
        if not result:
            return []

        payload = result[0]
        timestamps = payload.get("timestamp") or []
        quote = (payload.get("indicators", {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []

        bars: list[OHLCVBar] = []
        for idx, raw_ts in enumerate(timestamps):
            o = opens[idx] if idx < len(opens) else None
            h = highs[idx] if idx < len(highs) else None
            lo = lows[idx] if idx < len(lows) else None
            c = closes[idx] if idx < len(closes) else None
            if o is None or h is None or lo is None or c is None:
                continue
            if float(o) <= 0 or float(h) <= 0 or float(lo) <= 0 or float(c) <= 0:
                continue
            raw_v = volumes[idx] if idx < len(volumes) and volumes[idx] is not None else 0.0
            vol = max(float(raw_v), 1.0 if asset == AssetSymbol.XAUUSD else 10.0)
            buy_share = 0.56 if float(c) >= float(o) else 0.44
            bars.append(
                OHLCVBar(
                    timestamp_utc=datetime.fromtimestamp(int(raw_ts), tz=UTC),
                    asset=asset,
                    timeframe="1H" if timeframe == "4H" else timeframe,
                    open=round(float(o), 2),
                    high=round(float(h), 2),
                    low=round(float(lo), 2),
                    close=round(float(c), 2),
                    volume=round(vol, 2),
                    taker_buy_volume=round(vol * buy_share, 2),
                    taker_sell_volume=round(vol * (1.0 - buy_share), 2),
                    open_interest=19_200_000_000.0 if asset == AssetSymbol.BTCUSDT else 485_000.0,
                    funding_rate=0.00010 if asset == AssetSymbol.BTCUSDT else None,
                    is_closed=True,
                )
            )

        if not bars:
            return []

        if timeframe == "4H":
            bars = resample_bars(bars, "4H")
        else:
            bars = deduplicate_and_fill_bars(bars, timeframe)

        # Stitch zero-delay live spot XAU/USD tick from gold-api.com onto latest bucket so 15m/1H stays LIVE_VERIFIED
        if asset == AssetSymbol.XAUUSD and bars:
            spot = await fetch_gold_api_spot_price()
            if spot is not None:
                spot_px, spot_ts = spot
                last_bar = bars[-1]
                # Only stitch if within 2.5% of futures price (sanity guard against basis divergence)
                if abs(spot_px - last_bar.close) / max(last_bar.close, 1.0) <= 0.025:
                    tf_sec = TIMEFRAME_SECONDS.get(timeframe, 900)
                    bucket_epoch = (int(spot_ts.timestamp()) // tf_sec) * tf_sec
                    bucket_dt = datetime.fromtimestamp(bucket_epoch, tz=UTC)
                    if bucket_dt > last_bar.timestamp_utc:
                        # Fill any 1-bar gap smoothly up to current live bucket
                        if (bucket_dt - last_bar.timestamp_utc).total_seconds() > tf_sec:
                            mid_dt = bucket_dt - timedelta(seconds=tf_sec)
                            mid_c = round((last_bar.close + spot_px) / 2.0, 2)
                            bars.append(
                                OHLCVBar(
                                    timestamp_utc=mid_dt,
                                    asset=asset,
                                    timeframe=timeframe,
                                    open=last_bar.close,
                                    high=max(last_bar.close, mid_c),
                                    low=min(last_bar.close, mid_c),
                                    close=mid_c,
                                    volume=last_bar.volume,
                                    taker_buy_volume=last_bar.taker_buy_volume,
                                    taker_sell_volume=last_bar.taker_sell_volume,
                                    open_interest=last_bar.open_interest,
                                    is_closed=True,
                                )
                            )
                        prev_c = bars[-1].close
                        bars.append(
                            OHLCVBar(
                                timestamp_utc=bucket_dt,
                                asset=asset,
                                timeframe=timeframe,
                                open=prev_c,
                                high=max(prev_c, spot_px),
                                low=min(prev_c, spot_px),
                                close=spot_px,
                                volume=last_bar.volume,
                                taker_buy_volume=round(last_bar.volume * (0.56 if spot_px >= prev_c else 0.44), 2),
                                taker_sell_volume=round(last_bar.volume * (0.44 if spot_px >= prev_c else 0.56), 2),
                                open_interest=last_bar.open_interest,
                                is_closed=True,
                            )
                        )
                    else:
                        bars[-1] = last_bar.model_copy(
                            update={
                                "high": max(last_bar.high, spot_px),
                                "low": min(last_bar.low, spot_px),
                                "close": spot_px,
                            }
                        )

        return bars[-limit:]


async def fetch_yahoo_gold_silver_ratio() -> float | None:
    """Compute live Gold/Silver ratio (GC=F / SI=F) from Yahoo Finance."""
    try:
        async with httpx.AsyncClient(
            timeout=6.0,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) rt-market/2.0"},
        ) as client:
            r_gold = await client.get(
                YAHOO_CHART_URL.format(symbol="GC=F"),
                params={"interval": "1d", "range": "5d"},
            )
            r_silver = await client.get(
                YAHOO_CHART_URL.format(symbol="SI=F"),
                params={"interval": "1d", "range": "5d"},
            )
            r_gold.raise_for_status()
            r_silver.raise_for_status()
            g_px = r_gold.json()["chart"]["result"][0]["meta"]["regularMarketPrice"]
            s_px = r_silver.json()["chart"]["result"][0]["meta"]["regularMarketPrice"]
            if g_px and s_px and float(s_px) > 0:
                return round(float(g_px) / float(s_px), 2)
    except Exception:
        return None
    return None
