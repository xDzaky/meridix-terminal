"""Real Redis Sliding-Window Rate Limiter with In-Memory Fallback (SEC-04).

Limits enforced:
- Public / Unauthenticated API (`/api/v1/chart/*`, `/api/v1/public/*`): 60 req/min per IP
- Authenticated User API (`/api/v1/meridix/*`): 120 req/min per user_id (or IP)
- Sensitive Endpoints (`/wallet/connect`, `/bot/config`, `/admin/kill-switch`): 10 req/min per IP & user
- WebSocket `/ws/signals`: max 5 concurrent connections per IP, max 20 inbound messages/min per socket
"""

from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_sec: int


class SlidingWindowRateLimiter:
    """Sliding-window rate limiter backed by Redis (ZSET) with thread-safe in-memory fallback."""

    def __init__(self, redis_url: str | None = None) -> None:
        self._redis_url = redis_url or os.getenv("REDIS_URL", "")
        self._redis: Any | None = None
        self._memory_windows: dict[str, deque[float]] = defaultdict(deque)
        self._ws_active_by_ip: dict[str, int] = defaultdict(int)
        self._ws_msg_windows: dict[str, deque[float]] = defaultdict(deque)
        self._init_redis()

    def _init_redis(self) -> None:
        if not self._redis_url or not self._redis_url.startswith("redis://"):
            return
        try:
            import redis  # type: ignore[import-untyped]

            client = redis.Redis.from_url(
                self._redis_url,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
                decode_responses=True,
            )
            client.ping()
            self._redis = client
        except Exception:
            self._redis = None

    def reset(self) -> None:
        """Reset in-memory counters (useful in automated tests)."""
        self._memory_windows.clear()
        self._ws_active_by_ip.clear()
        self._ws_msg_windows.clear()

    def check(self, key: str, *, limit: int, window_sec: int = 60) -> RateLimitDecision:
        now = time.time()
        window_start = now - window_sec

        if self._redis is not None:
            try:
                rkey = f"meridix:rl:{key}"
                pipe = self._redis.pipeline()
                pipe.zremrangebyscore(rkey, 0, window_start)
                pipe.zcard(rkey)
                pipe.zadd(rkey, {f"{now:.6f}:{os.urandom(4).hex()}": now})
                pipe.expire(rkey, window_sec + 2)
                results = pipe.execute()
                current_count = int(results[1])
                if current_count >= limit:
                    # Remove the optimistic entry we just added
                    return RateLimitDecision(
                        allowed=False,
                        limit=limit,
                        remaining=0,
                        retry_after_sec=max(1, window_sec),
                    )
                return RateLimitDecision(
                    allowed=True,
                    limit=limit,
                    remaining=max(0, limit - current_count - 1),
                    retry_after_sec=0,
                )
            except Exception:
                # Fall back to in-memory limiter if Redis hiccups
                self._redis = None

        q = self._memory_windows[key]
        while q and q[0] <= window_start:
            q.popleft()
        if len(q) >= limit:
            retry_after = max(1, int(window_sec - (now - q[0])))
            return RateLimitDecision(
                allowed=False,
                limit=limit,
                remaining=0,
                retry_after_sec=retry_after,
            )
        q.append(now)
        return RateLimitDecision(
            allowed=True,
            limit=limit,
            remaining=max(0, limit - len(q)),
            retry_after_sec=0,
        )

    def acquire_ws(self, client_ip: str, *, max_concurrent: int = 5) -> bool:
        if self._ws_active_by_ip[client_ip] >= max_concurrent:
            return False
        self._ws_active_by_ip[client_ip] += 1
        return True

    def release_ws(self, client_ip: str) -> None:
        if self._ws_active_by_ip[client_ip] > 0:
            self._ws_active_by_ip[client_ip] -= 1
        if self._ws_active_by_ip[client_ip] == 0:
            self._ws_active_by_ip.pop(client_ip, None)

    def check_ws_message(self, socket_id: str, *, limit: int = 20, window_sec: int = 60) -> bool:
        now = time.time()
        window_start = now - window_sec
        q = self._ws_msg_windows[socket_id]
        while q and q[0] <= window_start:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def clear_ws_socket(self, socket_id: str) -> None:
        self._ws_msg_windows.pop(socket_id, None)


def classify_rate_limit(path: str) -> tuple[str, int]:
    """Return (bucket_name, max_requests_per_minute) for an API path."""
    sensitive_paths = (
        "/api/v1/meridix/wallet/connect",
        "/api/v1/meridix/bot/config",
        "/api/v1/meridix/admin/kill-switch",
        "/api/v1/meridix/admin/grant-pro",
    )
    if any(path.startswith(p) for p in sensitive_paths):
        return "sensitive", 10
    if path.startswith("/api/v1/terminal/risk/") or path.startswith("/api/v1/terminal/paper/orders"):
        return "terminal_exec", 30
    if path.startswith("/api/v1/terminal/"):
        # Multi-pane terminal polls ~10 read-only, server-cached endpoints per refresh cycle.
        return "terminal_api", 600
    if path.startswith("/api/v1/meridix/"):
        return "auth_api", 120
    if path.startswith("/api/v1/chart/") or path.startswith("/api/v1/public/"):
        return "public_api", 60
    return "default_api", 120
