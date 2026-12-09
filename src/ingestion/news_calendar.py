"""RSS News Aggregator with Event Tagging & Realistic Economic Calendar Blackout Monitor (`src/ingestion/news_calendar.py`).

Implements Audit Plan v2 Sprint 2:
- Live RSS parsing with real `published_utc`, clickable `url`, and domain event tags (`fomc`, `cpi`, `etf_flow`, `geopolitics`, `rates`).
- Realistic non-overlapping US macro calendar schedule (NFP 1st Friday, CPI 2nd Wednesday, FOMC 3rd Wednesday, Core PCE last Friday).
- Event Blackout Hard Gate: [t_event - 30m, t_event + 15m].
"""

from __future__ import annotations

import calendar
import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
import httpx

from src.core.config import load_yaml_config
from src.core.schemas import AssetSymbol, MacroCalendarEvent


@dataclass(frozen=True)
class RawHeadline:
    event_id: str
    published_utc: datetime
    asset: AssetSymbol
    source: str
    source_weight: float
    headline: str
    url: str | None = None
    summary: str = ""
    tags: list[str] = field(default_factory=list)
    is_live_source: bool = False


TAG_KEYWORDS: dict[str, tuple[str, ...]] = {
    "fomc": ("fomc", "powell", "fed ", "federal reserve", "rate cut", "rate hike"),
    "cpi": ("cpi", "inflation", "pce", "consumer price"),
    "nfp": ("payroll", "nfp", "jobs report", "unemployment"),
    "etf_flow": ("etf", "blackrock", "ibit", "inflow", "outflow"),
    "rates": ("yield", "treasury", "dxy", "dollar"),
    "geopolitics": ("war", "tariff", "sanction", "central bank", "geopolitic"),
    "derivatives": ("funding", "open interest", "liquidation", "perpetual", "cvd"),
}


NOISE_PATTERNS: tuple[str, ...] = (
    "how-to:",
    "how to:",
    "check-in panel",
    "scaling a stop",
    "tutorial",
    "sponsored",
    "webinar",
)

ASSET_RELEVANCE_KEYWORDS: dict[AssetSymbol, tuple[str, ...]] = {
    AssetSymbol.XAUUSD: (
        "gold",
        "xau",
        "bullion",
        "comex",
        "fed",
        "fomc",
        "powell",
        "inflation",
        "cpi",
        "pce",
        "treasury",
        "yield",
        "dollar",
        "dxy",
        "central bank",
        "safe haven",
        "precious",
        "silver",
        "payroll",
        "tariff",
        "geopolit",
    ),
    AssetSymbol.BTCUSDT: (
        "bitcoin",
        "btc",
        "crypto",
        "etf",
        "blackrock",
        "ibit",
        "sec ",
        "coinbase",
        "binance",
        "halving",
        "miner",
        "on-chain",
        "blockchain",
        "stablecoin",
        "microstrategy",
        "strategy",
        "liquidity",
    ),
}

GOOGLE_NEWS_QUERIES: dict[AssetSymbol, str] = {
    AssetSymbol.XAUUSD: "https://news.google.com/rss/search?q=gold+price+XAUUSD+OR+Federal+Reserve&hl=en-US&gl=US&ceid=US:en",
    AssetSymbol.BTCUSDT: "https://news.google.com/rss/search?q=Bitcoin+BTC+ETF+crypto+market&hl=en-US&gl=US&ceid=US:en",
}

YAHOO_NEWS_URL = "https://query1.finance.yahoo.com/v1/finance/search"


XAU_ENTITY_REGEX = re.compile(
    r"\b(gold|xau|bullion|comex|fed|fomc|powell|cpi|pce|nfp|real yield|treasury|dxy|dollar|central bank|geopolitic|silver|inflation|rates?)\b",
    re.IGNORECASE,
)
BTC_ENTITY_REGEX = re.compile(
    r"\b(bitcoin|btc|crypto|etf|sec|binance|coinbase|halving|on-chain|funding rate|liquidation|microstrategy|tether|stablecoin|ethereum|blockchain)\b",
    re.IGNORECASE,
)


def is_relevant_headline(headline: str, asset: AssetSymbol) -> bool:
    """Strict PRD v7 Section 3.3 domain regex filter (drops general tech/stock/tutorial noise)."""
    low = headline.lower()
    if any(noise in low for noise in NOISE_PATTERNS):
        return False
    regex = XAU_ENTITY_REGEX if asset == AssetSymbol.XAUUSD else BTC_ENTITY_REGEX
    return bool(regex.search(headline))


def extract_event_tags(headline: str) -> list[str]:
    lowered = headline.lower()
    return [tag for tag, kws in TAG_KEYWORDS.items() if any(kw in lowered for kw in kws)]


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> datetime:
    """Return nth occurrence (1-based) of `weekday` (Mon=0..Sun=6) in given month."""
    cal = calendar.monthcalendar(year, month)
    days = [week[weekday] for week in cal if week[weekday] != 0]
    day = days[min(n - 1, len(days) - 1)]
    return datetime(year, month, day, tzinfo=UTC)


def _last_weekday_of_month(year: int, month: int, weekday: int) -> datetime:
    cal = calendar.monthcalendar(year, month)
    days = [week[weekday] for week in cal if week[weekday] != 0]
    return datetime(year, month, days[-1], tzinfo=UTC)


def evaluate_blackout_window(
    now_utc: datetime,
    events: list[MacroCalendarEvent],
    minutes_before: int = 30,
    minutes_after: int = 15,
) -> tuple[bool, str | None, list[MacroCalendarEvent]]:
    """Evaluate Event Blackout Hard Gate: Active if t_event - 30m <= now_utc <= t_event + 15m."""
    ref = now_utc.astimezone(UTC) if now_utc.tzinfo else now_utc.replace(tzinfo=UTC)
    active_reasons: list[str] = []
    enriched: list[MacroCalendarEvent] = []

    for ev in events:
        sched = (
            ev.scheduled_utc.astimezone(UTC)
            if ev.scheduled_utc.tzinfo
            else ev.scheduled_utc.replace(tzinfo=UTC)
        )
        start = sched - timedelta(minutes=minutes_before)
        end = sched + timedelta(minutes=minutes_after)
        is_high = ev.impact.upper() == "HIGH_IMPACT"
        is_active = is_high and (start <= ref <= end)
        if is_active:
            active_reasons.append(f"{ev.name} ({sched.strftime('%Y-%m-%d %H:%M UTC')})")
        enriched.append(
            ev.model_copy(
                update={
                    "scheduled_utc": sched,
                    "blackout_start_utc": start,
                    "blackout_end_utc": end,
                    "is_active_now": is_active,
                }
            )
        )

    if active_reasons:
        return (True, "Macro Blackout Active: " + ", ".join(active_reasons), enriched)
    return (False, None, enriched)


class NewsAndCalendarMonitor:
    """Scrapes live RSS feeds for XAU & BTC and generates realistic non-overlapping USD macro schedules."""

    def __init__(self, enable_network: bool = False) -> None:
        self._enable_network = enable_network
        self._cfg: dict[str, Any] = load_yaml_config("rss_feeds.yaml")

    def get_upcoming_calendar_events(
        self, now_utc: datetime | None = None, horizon_hours: int = 720
    ) -> list[MacroCalendarEvent]:
        """Generate realistic, distinct monthly US macro release dates (never stacking CPI & PCE together)."""
        ref = (
            now_utc.astimezone(UTC)
            if (now_utc and now_utc.tzinfo)
            else (now_utc or datetime.now(UTC)).replace(tzinfo=UTC)
        )

        # Build candidate schedule for current month and next month using real BLS/BEA/Fed cadence
        months_to_check = [(ref.year, ref.month)]
        next_y = ref.year + (1 if ref.month == 12 else 0)
        next_m = 1 if ref.month == 12 else ref.month + 1
        months_to_check.append((next_y, next_m))

        candidates: list[tuple[str, str, datetime]] = []
        for yr, mo in months_to_check:
            nfp_dt = _nth_weekday_of_month(yr, mo, calendar.FRIDAY, 1).replace(hour=13, minute=30)
            cpi_dt = _nth_weekday_of_month(yr, mo, calendar.WEDNESDAY, 2).replace(hour=13, minute=30)
            fomc_dt = _nth_weekday_of_month(yr, mo, calendar.WEDNESDAY, 3).replace(hour=19, minute=0)
            pce_dt = _last_weekday_of_month(yr, mo, calendar.FRIDAY).replace(hour=13, minute=30)

            candidates.extend(
                [
                    ("us-nfp", "US Non-Farm Payrolls (NFP) & Unemployment Rate", nfp_dt),
                    ("us-cpi", "US CPI & Core CPI (YoY / MoM)", cpi_dt),
                    ("fomc-rate", "FOMC Monetary Policy Statement & Press Conference", fomc_dt),
                    ("us-core-pce", "US Core PCE Price Index (MoM)", pce_dt),
                ]
            )

        cutoff = ref + timedelta(hours=max(horizon_hours, 720))
        events: list[MacroCalendarEvent] = []
        seen_ids: set[str] = set()

        for slug, title, sched in sorted(candidates, key=lambda item: item[2]):
            if sched + timedelta(minutes=15) < ref:
                continue
            if sched > cutoff:
                continue
            eid = f"{slug}-{sched.strftime('%Y%m%d%H%M')}"
            if eid in seen_ids:
                continue
            seen_ids.add(eid)
            start = sched - timedelta(minutes=30)
            end = sched + timedelta(minutes=15)
            events.append(
                MacroCalendarEvent(
                    event_id=eid,
                    name=title,
                    currency="USD",
                    impact="HIGH_IMPACT",
                    scheduled_utc=sched,
                    blackout_start_utc=start,
                    blackout_end_utc=end,
                    is_active_now=(start <= ref <= end),
                )
            )
            if len(events) >= 4:
                break

        return events

    async def fetch_raw_headlines(
        self, asset: AssetSymbol, as_of_utc: datetime | None = None
    ) -> list[RawHeadline]:
        ref = as_of_utc or datetime.now(UTC)
        feed_group = "xau" if asset == AssetSymbol.XAUUSD else "btc"
        feeds = self._cfg.get("feeds", {}).get(feed_group, [])

        if self._enable_network:
            collected: list[RawHeadline] = []
            seen_ids: set[str] = set()
            all_rss_feeds = list(feeds) + [
                {
                    "name": "Google News Gold/Macro" if asset == AssetSymbol.XAUUSD else "Google News BTC/Crypto",
                    "url": GOOGLE_NEWS_QUERIES[asset],
                    "weight": 0.95,
                }
            ]
            async with httpx.AsyncClient(
                timeout=5.0,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) rt-market/3.0"},
            ) as client:
                # 1. RSS & Google News Feeds
                for feed_meta in all_rss_feeds:
                    try:
                        resp = await client.get(feed_meta["url"])
                        resp.raise_for_status()
                        parsed = feedparser.parse(resp.text)
                        for entry in parsed.entries[:8]:
                            title = str(entry.get("title", "")).strip()
                            if not title or not is_relevant_headline(title, asset):
                                continue
                            eid = hashlib.sha1(f"{asset.value}:{title}".encode()).hexdigest()[:16]
                            if eid in seen_ids:
                                continue
                            seen_ids.add(eid)
                            pub_raw = entry.get("published") or entry.get("updated")
                            try:
                                pub_dt = parsedate_to_datetime(pub_raw).astimezone(UTC) if pub_raw else ref
                            except Exception:
                                pub_dt = ref
                            if pub_dt > ref:
                                pub_dt = ref
                            raw_summary = str(entry.get("summary") or entry.get("description") or "").strip()
                            if raw_summary:
                                raw_summary = re.sub(r"<[^>]+>", " ", raw_summary)
                                raw_summary = re.sub(r"\s+", " ", raw_summary).strip()[:600]
                            collected.append(
                                RawHeadline(
                                    event_id=eid,
                                    published_utc=pub_dt,
                                    asset=asset,
                                    source=str(feed_meta["name"]),
                                    source_weight=float(feed_meta.get("weight", 1.0)),
                                    headline=title,
                                    url=str(entry.get("link", "")) or None,
                                    summary=raw_summary,
                                    tags=extract_event_tags(title),
                                    is_live_source=True,
                                )
                            )
                    except Exception:
                        continue

                # 2. Yahoo Finance Live Ticker News API (GC=F / BTC-USD)
                try:
                    y_sym = "GC=F" if asset == AssetSymbol.XAUUSD else "BTC-USD"
                    y_resp = await client.get(YAHOO_NEWS_URL, params={"q": y_sym, "newsCount": 8})
                    if y_resp.status_code == 200:
                        for item in y_resp.json().get("news") or []:
                            title = str(item.get("title", "")).strip()
                            if not title or not is_relevant_headline(title, asset):
                                continue
                            eid = hashlib.sha1(f"{asset.value}:{title}".encode()).hexdigest()[:16]
                            if eid in seen_ids:
                                continue
                            seen_ids.add(eid)
                            raw_epoch = item.get("providerPublishTime")
                            pub_dt = (
                                datetime.fromtimestamp(int(raw_epoch), tz=UTC)
                                if raw_epoch
                                else ref
                            )
                            if pub_dt > ref:
                                pub_dt = ref
                            collected.append(
                                RawHeadline(
                                    event_id=eid,
                                    published_utc=pub_dt,
                                    asset=asset,
                                    source=str(item.get("publisher") or "Yahoo Finance"),
                                    source_weight=0.92,
                                    headline=title,
                                    url=str(item.get("link", "")) or None,
                                    tags=extract_event_tags(title),
                                    is_live_source=True,
                                )
                            )
                except Exception:
                    pass

            if collected:
                return sorted(collected, key=lambda h: h.published_utc, reverse=True)[:12]

        return self._seed_headlines(asset=asset, ref_utc=ref)

    def _seed_headlines(self, asset: AssetSymbol, ref_utc: datetime) -> list[RawHeadline]:
        if asset == AssetSymbol.XAUUSD:
            samples = [
                (
                    "Kitco Gold News (Offline Fallback)",
                    1.00,
                    25,
                    "Gold traders digest 10-year US Treasury real yields ahead of upcoming Fed commentary",
                    "https://www.kitco.com/news/",
                ),
                (
                    "FXStreet Gold & Macro (Offline Fallback)",
                    0.90,
                    85,
                    "XAU/USD tests key session VWAP liquidity zone during London-NY overlap",
                    "https://www.fxstreet.com/",
                ),
                (
                    "TradingView Commodities (Offline Fallback)",
                    0.85,
                    190,
                    "COMEX Gold futures open interest adjusts ahead of scheduled US macro releases",
                    "https://www.tradingview.com/news/",
                ),
            ]
        else:
            samples = [
                (
                    "CoinDesk (Offline Fallback)",
                    1.00,
                    20,
                    "Spot Bitcoin ETF institutional flows remain a key driver of BTC spot demand",
                    "https://www.coindesk.com/",
                ),
                (
                    "The Block (Offline Fallback)",
                    0.95,
                    75,
                    "Bitcoin exchange netflows and spot CVD divergence monitored by derivatives desks",
                    "https://www.theblock.co/",
                ),
                (
                    "Cointelegraph (Offline Fallback)",
                    0.85,
                    165,
                    "Perpetual funding rates stabilize as traders watch US dollar liquidity trends",
                    "https://cointelegraph.com/",
                ),
            ]

        floored_ref = ref_utc.replace(minute=(ref_utc.minute // 15) * 15, second=0, microsecond=0)
        out: list[RawHeadline] = []
        for source, weight, mins_ago, title, url in samples:
            pub = floored_ref - timedelta(minutes=mins_ago)
            eid = hashlib.sha1(f"{asset.value}:{title}".encode()).hexdigest()[:16]
            out.append(
                RawHeadline(
                    event_id=eid,
                    published_utc=pub,
                    asset=asset,
                    source=source,
                    source_weight=weight,
                    headline=title,
                    url=url,
                    tags=extract_event_tags(title),
                    is_live_source=False,
                )
            )
        return out
