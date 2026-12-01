"""Feed Health & Cross-Source Price Sanity Gate (`src/core/feed_guard.py`).

Implements Audit Plan v2 Section 4.1:
- IsStale = (t_now - t_last_bar) > 2 * Delta_TF
- PriceDeviation = |P_primary - P_anchor| / P_anchor
- Hard Rule: if is_mock OR IsStale OR PriceDeviation > 0.015 (1.5%),
  set feed_status to SIMULATED_FALLBACK or STALE_ERROR, force execution_allowed = False,
  and block live entry signals to NEUTRAL.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from src.core.schemas import AssetSymbol, FeedHealthStatus
from src.ingestion.btc_backfill import TIMEFRAME_SECONDS


@dataclass(frozen=True)
class FeedGuardVerdict:
    status: FeedHealthStatus
    execution_allowed: bool
    is_stale: bool
    age_seconds: float
    price_deviation_pct: float | None
    warning: str | None


def _is_gold_weekend_close(now_utc: datetime) -> bool:
    """Spot Gold (XAU/USD) closes Friday 22:00 UTC through Sunday 22:00 UTC."""
    wd = now_utc.weekday()  # Mon=0 .. Fri=4, Sat=5, Sun=6
    if wd == 5:
        return True
    if wd == 4 and now_utc.hour >= 22:
        return True
    if wd == 6 and now_utc.hour < 22:
        return True
    return False


def evaluate_feed_health(
    *,
    asset: AssetSymbol,
    timeframe: str,
    last_bar_utc: datetime | None,
    primary_price: float | None,
    is_mock: bool,
    anchor_price: float | None = None,
    now_utc: datetime | None = None,
    max_deviation_ratio: float = 0.015,
) -> FeedGuardVerdict:
    """Validate feed authenticity, freshness, and cross-source price sanity."""
    ref = now_utc.astimezone(UTC) if (now_utc and now_utc.tzinfo) else (now_utc or datetime.now(UTC)).replace(tzinfo=UTC)

    if is_mock:
        return FeedGuardVerdict(
            status=FeedHealthStatus.SIMULATED_FALLBACK,
            execution_allowed=False,
            is_stale=False,
            age_seconds=0.0,
            price_deviation_pct=None,
            warning=f"{asset.value} running on deterministic simulated fallback — live entry signals locked to NEUTRAL.",
        )

    if last_bar_utc is None or primary_price is None or primary_price <= 0.0:
        return FeedGuardVerdict(
            status=FeedHealthStatus.STALE_ERROR,
            execution_allowed=False,
            is_stale=True,
            age_seconds=float("inf"),
            price_deviation_pct=None,
            warning=f"{asset.value} missing live candle data.",
        )

    bar_ts = last_bar_utc.astimezone(UTC) if last_bar_utc.tzinfo else last_bar_utc.replace(tzinfo=UTC)
    age_sec = max((ref - bar_ts).total_seconds(), 0.0)
    tf_sec = TIMEFRAME_SECONDS.get(timeframe, 3600)

    # Allow weekend closure window for Spot Gold so Friday close isn't misflagged on Saturday
    is_gold_weekend = asset == AssetSymbol.XAUUSD and _is_gold_weekend_close(ref)
    stale_limit_sec = max(2 * tf_sec, 1800) if not is_gold_weekend else 72 * 3600
    delayed_limit_sec = int(1.25 * tf_sec) if not is_gold_weekend else 72 * 3600

    is_stale = age_sec > stale_limit_sec

    deviation_ratio: float | None = None
    if anchor_price is not None and anchor_price > 0.0:
        deviation_ratio = abs(primary_price - anchor_price) / anchor_price

    if deviation_ratio is not None and deviation_ratio > max_deviation_ratio:
        return FeedGuardVerdict(
            status=FeedHealthStatus.STALE_ERROR,
            execution_allowed=False,
            is_stale=is_stale,
            age_seconds=round(age_sec, 1),
            price_deviation_pct=round(deviation_ratio * 100.0, 3),
            warning=(
                f"{asset.value} primary price ({primary_price:.2f}) deviates "
                f"{deviation_ratio * 100.0:.2f}% from sanity anchor ({anchor_price:.2f}) > 1.5%."
            ),
        )

    if is_stale:
        return FeedGuardVerdict(
            status=FeedHealthStatus.STALE_ERROR,
            execution_allowed=False,
            is_stale=True,
            age_seconds=round(age_sec, 1),
            price_deviation_pct=round(deviation_ratio * 100.0, 3) if deviation_ratio is not None else None,
            warning=f"{asset.value} {timeframe} feed stale ({int(age_sec // 60)}m old > {stale_limit_sec // 60}m limit).",
        )

    if age_sec > delayed_limit_sec:
        return FeedGuardVerdict(
            status=FeedHealthStatus.DELAYED_FEED,
            execution_allowed=True,
            is_stale=False,
            age_seconds=round(age_sec, 1),
            price_deviation_pct=round(deviation_ratio * 100.0, 3) if deviation_ratio is not None else None,
            warning=f"{asset.value} {timeframe} feed delayed ({int(age_sec // 60)}m lag).",
        )

    return FeedGuardVerdict(
        status=FeedHealthStatus.LIVE_VERIFIED,
        execution_allowed=True,
        is_stale=False,
        age_seconds=round(age_sec, 1),
        price_deviation_pct=round(deviation_ratio * 100.0, 3) if deviation_ratio is not None else None,
        warning=None,
    )
