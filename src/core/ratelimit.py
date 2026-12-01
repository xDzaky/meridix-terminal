"""Async sliding-window rate limiter shared by all TwelveData callers (free tier: 8 req/min, 800/day)."""

from __future__ import annotations

import asyncio
import time
from collections import deque


class AsyncRateLimiter:
    """Allow at most `max_calls` acquisitions per `period` seconds; also tracks a daily credit counter."""

    def __init__(self, max_calls: int = 7, period: float = 60.0, daily_cap: int = 780) -> None:
        self._max_calls = max_calls
        self._period = period
        self._daily_cap = daily_cap
        self._stamps: deque[float] = deque()
        self._lock = asyncio.Lock()
        self._day_key = time.strftime("%Y-%m-%d", time.gmtime())
        self._day_count = 0

    @property
    def daily_used(self) -> int:
        return self._day_count

    @property
    def daily_cap(self) -> int:
        return self._daily_cap

    async def acquire(self) -> bool:
        """Wait for a free slot. Returns False (without waiting) if the daily credit cap is exhausted."""
        async with self._lock:
            today = time.strftime("%Y-%m-%d", time.gmtime())
            if today != self._day_key:
                self._day_key = today
                self._day_count = 0
            if self._day_count >= self._daily_cap:
                return False
            while True:
                now = time.monotonic()
                while self._stamps and now - self._stamps[0] >= self._period:
                    self._stamps.popleft()
                if len(self._stamps) < self._max_calls:
                    self._stamps.append(now)
                    self._day_count += 1
                    return True
                await asyncio.sleep(max(self._period - (now - self._stamps[0]), 0.05))


TWELVEDATA_LIMITER = AsyncRateLimiter()
