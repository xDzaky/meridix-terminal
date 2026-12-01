"""Async Redis Streams Producer & Consumer with In-Memory Stream Fallback.

Supports PRD Section 7.3 stream topics:
- stream:ohlcv:{asset}:{tf}
- stream:orderflow:{asset}
- stream:news:scored
- stream:signals:live
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Any

import orjson

try:
    import redis.asyncio as aioredis  # type: ignore[import-not-found]
except (ImportError, OSError):
    aioredis = None


def ohlcv_stream_key(asset: str, timeframe: str) -> str:
    return f"stream:ohlcv:{asset}:{timeframe}"


def orderflow_stream_key(asset: str) -> str:
    return f"stream:orderflow:{asset}"


NEWS_SCORED_STREAM = "stream:news:scored"
SIGNALS_LIVE_STREAM = "stream:signals:live"


class RedisStreamBus:
    """Unified Redis 7+ Streams bus with transparent async in-memory fallback."""

    def __init__(self, redis_url: str = "redis://localhost:6379/0", max_len: int = 2000) -> None:
        self._redis_url = redis_url
        self._max_len = max_len
        self._client: Any | None = None
        self._using_memory = False
        self._streams: dict[str, list[tuple[str, dict[str, str]]]] = defaultdict(list)
        self._subscribers: list[asyncio.Queue[tuple[str, dict[str, Any]]]] = []
        self._seq = 0

    @property
    def backend_mode(self) -> str:
        return "memory" if self._using_memory else "redis"

    async def connect(self) -> None:
        if aioredis is not None:
            try:
                client = aioredis.from_url(self._redis_url, decode_responses=True)
                await asyncio.wait_for(client.ping(), timeout=1.0)
                self._client = client
                self._using_memory = False
                return
            except Exception:
                self._client = None
        self._using_memory = True

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None

    async def ping(self) -> bool:
        if self._client is not None and not self._using_memory:
            try:
                return bool(await self._client.ping())
            except Exception:
                self._using_memory = True
        return True

    async def publish(self, stream: str, payload: dict[str, Any]) -> str:
        """Append a JSON-encoded event to a stream and notify live subscribers."""
        serialized = orjson.dumps(payload).decode("utf-8")
        fields = {"payload": serialized}

        if self._client is not None and not self._using_memory:
            try:
                entry_id = await self._client.xadd(
                    stream,
                    fields,
                    maxlen=self._max_len,
                    approximate=True,
                )
            except Exception:
                self._using_memory = True
                entry_id = self._append_memory(stream, fields)
        else:
            entry_id = self._append_memory(stream, fields)

        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            await queue.put((stream, payload))

        return str(entry_id)

    def _append_memory(self, stream: str, fields: dict[str, str]) -> str:
        self._seq += 1
        entry_id = f"{int(time.time() * 1000)}-{self._seq}"
        bucket = self._streams[stream]
        bucket.append((entry_id, fields))
        if len(bucket) > self._max_len:
            del bucket[: len(bucket) - self._max_len]
        return entry_id

    async def read_latest(self, stream: str, count: int = 20) -> list[tuple[str, dict[str, Any]]]:
        """Read up to `count` most recent messages in chronological order."""
        if self._client is not None and not self._using_memory:
            try:
                rows = await self._client.xrevrange(stream, count=count)
                parsed = [
                    (msg_id, orjson.loads(data["payload"]))
                    for msg_id, data in reversed(rows)
                    if "payload" in data
                ]
                return parsed
            except Exception:
                self._using_memory = True

        bucket = self._streams.get(stream, [])
        sliced = bucket[-count:] if count > 0 else []
        return [(msg_id, orjson.loads(data["payload"])) for msg_id, data in sliced]

    def subscribe(self, max_queue_size: int = 256) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=max_queue_size)
        self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[tuple[str, dict[str, Any]]]) -> None:
        if queue in self._subscribers:
            self._subscribers.remove(queue)
