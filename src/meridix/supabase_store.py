"""MERIDIX Supabase Free-Plan-Safe PostgREST Adapter.

Designed specifically for Supabase Free Plan guardrails:
- 500 MB DB limit: strictly whitelists low-frequency MERIDIX control-plane tables
  (OHLCV bars & ticks stay in local Parquet/SQLite cache).
- 5 GB/month egress limit: in-memory TTL read cache (default 30s) absorbs dashboard polling.
- Burst/Fair-use rate limits: sliding-window rate limiter (default 40 req/min) +
  429/5xx circuit breaker with graceful fallback to local SQLite WAL.
- New Supabase API Key model: uses `sb_secret_...` on backend ONLY via `apikey` +
  `Authorization` headers; never exposes secret key in API responses or logs.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)

ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "profiles",
        "subscriptions",
        "revenue_ledger",
        "user_wallet_connections",
        "user_bot_configs",
        "master_signals",
        "user_positions",
        "platform_controls",
    }
)

FREE_PLAN_LIMITS: dict[str, Any] = {
    "database_mb": 500,
    "egress_gb_per_month": 5,
    "auth_mau": 50_000,
    "auth_email_per_hour": 2,
    "inactivity_pause_days": 7,
    "recommended_strategy": (
        "Keep OHLCV/ticks in local Parquet/SQLite; mirror only low-frequency "
        "MERIDIX state (wallets, bot configs, kill-switch, executed trades) "
        "with 30s read cache and <=40 req/min throttle."
    ),
}


class SupabaseFreePlanClient:
    """Rate-limited, TTL-cached PostgREST client for Supabase Free Plan."""

    def __init__(
        self,
        url: str | None = None,
        publishable_key: str | None = None,
        secret_key: str | None = None,
        read_cache_ttl_sec: float | None = None,
        max_req_per_min: int | None = None,
        timeout_sec: float = 6.0,
    ) -> None:
        raw_url = (url if url is not None else os.getenv("SUPABASE_URL", "")).strip().rstrip("/")
        if raw_url.endswith("/rest/v1"):
            raw_url = raw_url[: -len("/rest/v1")].rstrip("/")
        self.url = raw_url
        self.publishable_key = (
            publishable_key if publishable_key is not None else os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
        ).strip()
        self.secret_key = (
            secret_key if secret_key is not None else os.getenv("SUPABASE_SECRET_KEY", "")
        ).strip()
        self.read_cache_ttl_sec = float(
            read_cache_ttl_sec
            if read_cache_ttl_sec is not None
            else os.getenv("SUPABASE_READ_CACHE_TTL_SEC", "30")
        )
        self.max_req_per_min = max(
            1,
            int(
                max_req_per_min
                if max_req_per_min is not None
                else os.getenv("SUPABASE_MAX_REQ_PER_MIN", "40")
            ),
        )
        self.timeout_sec = timeout_sec

        self._lock = threading.Lock()
        self._req_timestamps: deque[float] = deque()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._circuit_open_until: float = 0.0
        self._cache_hits: int = 0
        self._total_requests: int = 0
        self._throttled_count: int = 0
        self._last_error: str | None = None

    @property
    def is_ready(self) -> bool:
        """True only when both Project URL and Secret Key are configured."""
        return bool(self.url.startswith("https://") and self.secret_key)

    def _headers(self, prefer: str | None = None) -> dict[str, str]:
        hdrs = {
            "apikey": self.secret_key,
            "Authorization": f"Bearer {self.secret_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if prefer:
            hdrs["Prefer"] = prefer
        return hdrs

    def _prune_window(self, now: float) -> None:
        cutoff = now - 60.0
        while self._req_timestamps and self._req_timestamps[0] < cutoff:
            self._req_timestamps.popleft()

    def _acquire_budget(self) -> bool:
        now = time.monotonic()
        with self._lock:
            if now < self._circuit_open_until:
                self._throttled_count += 1
                return False
            self._prune_window(now)
            if len(self._req_timestamps) >= self.max_req_per_min:
                self._throttled_count += 1
                return False
            self._req_timestamps.append(now)
            self._total_requests += 1
            return True

    def _trip_circuit(self, seconds: float, reason: str) -> None:
        with self._lock:
            self._circuit_open_until = max(self._circuit_open_until, time.monotonic() + seconds)
            self._last_error = reason

    def _validate_table(self, table: str) -> None:
        if table not in ALLOWED_TABLES:
            raise ValueError(
                f"Table '{table}' is not allowed on Supabase Free Plan mirror. "
                f"Allowed: {sorted(ALLOWED_TABLES)}"
            )

    def select_cached(
        self,
        table: str,
        params: dict[str, str] | None = None,
        *,
        bypass_cache: bool = False,
    ) -> list[dict[str, Any]] | None:
        """Cached PostgREST SELECT; returns None on fallback/unconfigured/rate-limit."""
        self._validate_table(table)
        if not self.is_ready:
            return None

        cache_key = f"{table}:{sorted((params or {}).items())}"
        now = time.monotonic()
        if not bypass_cache:
            with self._lock:
                entry = self._cache.get(cache_key)
                if entry is not None and entry[0] > now:
                    self._cache_hits += 1
                    return entry[1]

        if not self._acquire_budget():
            return None

        endpoint = f"{self.url}/rest/v1/{table}"
        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                resp = client.get(endpoint, params=params or {}, headers=self._headers())
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", "60"))
                self._trip_circuit(min(max(retry_after, 15.0), 300.0), "HTTP 429 rate limited")
                return None
            if resp.status_code == 404:
                self._trip_circuit(
                    60.0,
                    f"Table '{table}' not found — run infra/supabase/migrations/001_meridix_rls.sql in Supabase SQL Editor",
                )
                return None
            if resp.status_code >= 500:
                self._trip_circuit(45.0, f"HTTP {resp.status_code} server error")
                return None
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                with self._lock:
                    self._cache[cache_key] = (time.monotonic() + self.read_cache_ttl_sec, data)
                    self._last_error = None
                return data
            return None
        except Exception as exc:
            self._trip_circuit(30.0, f"{type(exc).__name__}: {exc}")
            return None

    def upsert(
        self,
        table: str,
        row: dict[str, Any],
        *,
        on_conflict: str | None = None,
    ) -> bool:
        """Rate-limited PostgREST UPSERT for low-frequency MERIDIX state."""
        self._validate_table(table)
        if not self.is_ready:
            return False
        if not self._acquire_budget():
            return False

        endpoint = f"{self.url}/rest/v1/{table}"
        params = {"on_conflict": on_conflict} if on_conflict else {}
        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                resp = client.post(
                    endpoint,
                    params=params,
                    json=row,
                    headers=self._headers(prefer="resolution=merge-duplicates,return=minimal"),
                )
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", "60"))
                self._trip_circuit(min(max(retry_after, 15.0), 300.0), "HTTP 429 rate limited")
                return False
            if resp.status_code == 404:
                self._trip_circuit(
                    60.0,
                    f"Table '{table}' not found — run infra/supabase/migrations/001_meridix_rls.sql in Supabase SQL Editor",
                )
                return False
            if resp.status_code >= 500:
                self._trip_circuit(45.0, f"HTTP {resp.status_code} server error")
                return False
            resp.raise_for_status()
            # Invalidate cached reads for this table
            with self._lock:
                for k in [key for key in self._cache if key.startswith(f"{table}:")]:
                    self._cache.pop(k, None)
                self._last_error = None
            return True
        except Exception as exc:
            self._trip_circuit(30.0, f"{type(exc).__name__}: {exc}")
            return False

    def get_status(self) -> dict[str, Any]:
        """Return safe status telemetry (NEVER leaks secret_key)."""
        now = time.monotonic()
        with self._lock:
            self._prune_window(now)
            req_in_min = len(self._req_timestamps)
            circuit_open = now < self._circuit_open_until
            circuit_remaining = max(0.0, self._circuit_open_until - now)
            cache_hits = self._cache_hits
            total_reqs = self._total_requests
            throttled = self._throttled_count
            last_err = self._last_error

        if self.is_ready:
            mode = "CLOUD_SYNC_ACTIVE" if not circuit_open else "CIRCUIT_OPEN_LOCAL_FALLBACK"
        elif self.secret_key or self.publishable_key:
            mode = "KEYS_CONFIGURED_WAITING_SUPABASE_URL"
        else:
            mode = "LOCAL_SQLITE_ONLY"

        return {
            "mode": mode,
            "ready": self.is_ready,
            "url_configured": bool(self.url.startswith("https://")),
            "publishable_key_configured": bool(self.publishable_key),
            "secret_key_configured": bool(self.secret_key),
            "read_cache_ttl_sec": self.read_cache_ttl_sec,
            "rate_limit": {
                "requests_last_60s": req_in_min,
                "max_requests_per_min": self.max_req_per_min,
                "total_requests": total_reqs,
                "cache_hits": cache_hits,
                "throttled_count": throttled,
                "circuit_open": circuit_open,
                "circuit_retry_in_sec": round(circuit_remaining, 1),
            },
            "last_error": last_err,
            "free_plan_limits": FREE_PLAN_LIMITS,
        }


_SINGLETON_LOCK = threading.Lock()
_SINGLETON_CLIENT: SupabaseFreePlanClient | None = None


def get_supabase_client() -> SupabaseFreePlanClient:
    """Return process-wide rate-limited Supabase client singleton."""
    global _SINGLETON_CLIENT
    with _SINGLETON_LOCK:
        if _SINGLETON_CLIENT is None:
            _SINGLETON_CLIENT = SupabaseFreePlanClient()
        return _SINGLETON_CLIENT
