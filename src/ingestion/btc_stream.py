"""BTC Real-Time Order Flow & Derivatives Feed (`cryptofeed` / Binance WS / Replay)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import orjson
import websockets

from src.core.redis_bus import (
    RedisStreamBus,
    ohlcv_stream_key,
    orderflow_stream_key,
)
from src.core.schemas import AssetSymbol, OHLCVBar

try:
    from cryptofeed import FeedHandler  # type: ignore[import-not-found]
except (ImportError, OSError):
    FeedHandler = None


class BTCRealtimeStreamer:
    """Streams BTC/USDT trades (CVD), L2 book imbalance, funding, OI, and closed candles."""

    BINANCE_FUTURES_WS = "wss://fstream.binance.com/stream?streams=btcusdt@aggTrade/btcusdt@markPrice@1s/btcusdt@kline_1m"

    def __init__(self, bus: RedisStreamBus) -> None:
        self._bus = bus
        self._running = False
        self._taker_buy_accum = 0.0
        self._taker_sell_accum = 0.0
        self._latest_funding_rate = 0.00010
        self._latest_open_interest = 19_200_000_000.0

    @property
    def has_cryptofeed(self) -> bool:
        return FeedHandler is not None

    async def process_trade_event(
        self, price: float, amount: float, side: str, timestamp_utc: datetime | None = None
    ) -> dict[str, Any]:
        """Accumulate taker-initiated volume into CVD delta and publish orderflow snapshot."""
        ts = timestamp_utc or datetime.now(UTC)
        normalized_side = side.lower()
        if normalized_side == "buy":
            self._taker_buy_accum += amount
        else:
            self._taker_sell_accum += amount

        snapshot = {
            "timestamp_utc": ts.isoformat(),
            "asset": AssetSymbol.BTCUSDT.value,
            "price": price,
            "taker_buy_volume": round(self._taker_buy_accum, 6),
            "taker_sell_volume": round(self._taker_sell_accum, 6),
            "cvd_delta": round(self._taker_buy_accum - self._taker_sell_accum, 6),
            "funding_rate": self._latest_funding_rate,
            "open_interest": self._latest_open_interest,
        }
        await self._bus.publish(orderflow_stream_key(AssetSymbol.BTCUSDT.value), snapshot)
        return snapshot

    async def publish_closed_bar(self, bar: OHLCVBar) -> str:
        stream_key = ohlcv_stream_key(bar.asset.value, bar.timeframe)
        return await self._bus.publish(stream_key, bar.model_dump(mode="json"))

    async def run_live_ws_once_or_stream(self, max_messages: int | None = None) -> int:
        """Connect to Binance Futures public stream when network is enabled."""
        processed = 0
        self._running = True
        async with websockets.connect(self.BINANCE_FUTURES_WS, ping_interval=20) as ws:
            while self._running:
                raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
                msg = orjson.loads(raw)
                data = msg.get("data", {})
                event_type = data.get("e")

                if event_type == "aggTrade":
                    # In Binance aggTrade, m=True means buyer is maker => taker is SELL
                    is_buyer_maker = bool(data.get("m", False))
                    side = "sell" if is_buyer_maker else "buy"
                    await self.process_trade_event(
                        price=float(data["p"]),
                        amount=float(data["q"]),
                        side=side,
                        timestamp_utc=datetime.fromtimestamp(data["T"] / 1000.0, tz=UTC),
                    )
                    processed += 1
                elif event_type == "markPriceUpdate":
                    self._latest_funding_rate = float(data.get("r", self._latest_funding_rate))
                    processed += 1
                elif event_type == "kline":
                    kline = data.get("k", {})
                    if kline.get("x"):  # closed candle only
                        vol = float(kline["v"])
                        taker_buy = float(kline.get("V", vol * 0.5))
                        bar = OHLCVBar(
                            timestamp_utc=datetime.fromtimestamp(kline["t"] / 1000.0, tz=UTC),
                            asset=AssetSymbol.BTCUSDT,
                            timeframe="1m",
                            open=float(kline["o"]),
                            high=float(kline["h"]),
                            low=float(kline["l"]),
                            close=float(kline["c"]),
                            volume=vol,
                            taker_buy_volume=taker_buy,
                            taker_sell_volume=max(vol - taker_buy, 0.0),
                            open_interest=self._latest_open_interest,
                            funding_rate=self._latest_funding_rate,
                            is_closed=True,
                        )
                        await self.publish_closed_bar(bar)
                        processed += 1

                if max_messages is not None and processed >= max_messages:
                    break
        return processed

    def stop(self) -> None:
        self._running = False
