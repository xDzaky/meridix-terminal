"""XAU/USD Real-Time Price & OHLCV Connector (`twelvedata` + Session Window Detector)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from src.core.ratelimit import TWELVEDATA_LIMITER
from src.core.redis_bus import RedisStreamBus, ohlcv_stream_key
from src.core.schemas import AssetSymbol, OHLCVBar
from src.ingestion.btc_backfill import deduplicate_and_fill_bars, generate_deterministic_ohlcv
from src.ingestion.yahoo_feed import fetch_yahoo_ohlcv

try:
    from twelvedata import TDClient  # type: ignore[import-not-found]
except (ImportError, OSError):
    TDClient = None


def classify_gold_trading_session(timestamp_utc: datetime) -> tuple[str, float]:
    """Classify institutional bullion liquidity session & return session weight multiplier.

    PRD Principle 1:
    London-New York Overlap (12:00-16:00 UTC) carries highest institutional liquidity weight.
    """
    utc_dt = timestamp_utc.astimezone(UTC) if timestamp_utc.tzinfo else timestamp_utc.replace(tzinfo=UTC)
    hour = utc_dt.hour
    if 12 <= hour < 16:
        return ("LONDON_NY_OVERLAP", 1.10)
    if 7 <= hour < 12:
        return ("LONDON_SESSION", 1.02)
    if 16 <= hour < 21:
        return ("NEW_YORK_SESSION", 1.00)
    return ("ASIA_SESSION", 0.92)


class XAUStreamClient:
    """Spot Gold (`XAU/USD`) + COMEX Proxy (`GC=F`) feed via TwelveData REST/WS or deterministic seed."""

    TWELVEDATA_TF_MAP: dict[str, str] = {
        "1m": "1min",
        "5m": "5min",
        "15m": "15min",
        "1H": "1h",
        "4H": "4h",
        "1D": "1day",
        "1W": "1week",
    }

    def __init__(self, api_key: str = "", bus: RedisStreamBus | None = None) -> None:
        self._api_key = api_key
        self._bus = bus
        self.last_source: str = "deterministic"

    async def fetch_ohlcv_history(
        self,
        timeframe: str = "1H",
        limit: int = 300,
        end_utc: datetime | None = None,
    ) -> list[OHLCVBar]:
        if self._api_key and end_utc is None:
            interval = self.TWELVEDATA_TF_MAP.get(timeframe, "1h")
            url = "https://api.twelvedata.com/time_series"
            params = {
                "symbol": "XAU/USD",
                "interval": interval,
                "outputsize": str(limit),
                "timezone": "UTC",
                "apikey": self._api_key,
            }
            try:
                if not await TWELVEDATA_LIMITER.acquire():
                    raise RuntimeError("TwelveData daily credit cap reached")
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(url, params=params)
                    resp.raise_for_status()
                    payload = resp.json()
                    values = payload.get("values") or []
                    if values:
                        bars: list[OHLCVBar] = []
                        for row in reversed(values):
                            dt_str = str(row["datetime"]).replace(" ", "T")
                            if "T" not in dt_str:
                                dt_str += "T00:00:00"
                            if not dt_str.endswith("Z") and "+" not in dt_str:
                                dt_str += "+00:00"
                            ts = datetime.fromisoformat(dt_str).astimezone(UTC)
                            vol = float(row.get("volume") or 10_000.0)
                            bars.append(
                                OHLCVBar(
                                    timestamp_utc=ts,
                                    asset=AssetSymbol.XAUUSD,
                                    timeframe=timeframe,
                                    open=float(row["open"]),
                                    high=float(row["high"]),
                                    low=float(row["low"]),
                                    close=float(row["close"]),
                                    volume=vol,
                                    taker_buy_volume=round(vol * 0.5, 2),
                                    taker_sell_volume=round(vol * 0.5, 2),
                                    is_closed=True,
                                )
                            )
                        self.last_source = "twelvedata_live"
                        return deduplicate_and_fill_bars(bars, timeframe)
            except Exception:
                pass

        if end_utc is None:
            try:
                yf_bars = await fetch_yahoo_ohlcv(
                    asset=AssetSymbol.XAUUSD, timeframe=timeframe, limit=limit
                )
                if yf_bars:
                    self.last_source = "yahoo_comex_live"
                    return yf_bars
            except Exception:
                pass

        self.last_source = "deterministic"
        return generate_deterministic_ohlcv(
            asset=AssetSymbol.XAUUSD,
            timeframe=timeframe,
            bars_count=limit,
            end_utc=end_utc,
        )

    async def publish_closed_bar(self, bar: OHLCVBar) -> str | None:
        if self._bus is None:
            return None
        return await self._bus.publish(
            ohlcv_stream_key(bar.asset.value, bar.timeframe),
            bar.model_dump(mode="json"),
        )
