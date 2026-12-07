"""Five Mandatory Safety Guards for Hyperliquid Perpetual Futures (BTC & PAXG).

Implements Section 4 of the MERIDIX Blueprint:
4.1 Basis Offset Sync (XAU/USD Spot -> PAXG-PERP, max 1.5% basis deviation)
4.2 Isolated Margin & Auto update_leverage (is_cross=False, <=5x BTC / <=10x PAXG, >=70% free margin)
4.3 Hyperliquid Metadata Precision Fetcher (szDecimals, 5 sig-figs price, floored size)
4.4 Hourly Funding Rate Guard & Funding-Adjusted True BEP
4.5 Weekend Liquidity & Spread Guard (PAXG blocked Fri 20:45 UTC - Sun 22:15 UTC or spread > 0.15%)
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

HYPERLIQUID_INFO_MAINNET = "https://api.hyperliquid.xyz/info"
HYPERLIQUID_INFO_TESTNET = "https://api.hyperliquid-testnet.xyz/info"

DEFAULT_SZ_DECIMALS: dict[str, int] = {
    "BTC": 5,
    "PAXG": 3,
    "ETH": 4,
    "LINK": 1,
    "DOGE": 0,
    "SOL": 2,
    "HYPE": 2,
    "BNB": 3,
    "XRP": 0,
    "SUI": 1,
    "AVAX": 2,
}

MAX_EFFECTIVE_LEVERAGE: dict[str, int] = {
    "BTC": 5,
    "PAXG": 10,
    "ETH": 5,
    "LINK": 5,
    "DOGE": 5,
    "SOL": 5,
    "HYPE": 5,
    "BNB": 5,
    "XRP": 5,
    "SUI": 5,
    "AVAX": 5,
}

# SEC-06: Verified 11-asset whitelist (4 Core Tier-1 + 7 Dynamic Super-Trend); blocks unverified/micro coins
CORE_TRADING_ASSETS: frozenset[str] = frozenset({"BTC", "PAXG", "LINK", "DOGE"})
DYNAMIC_SUPER_TREND_ASSETS: frozenset[str] = frozenset({"ETH", "SOL", "HYPE", "BNB", "XRP", "SUI", "AVAX"})
ALLOWED_TRADING_ASSETS: frozenset[str] = CORE_TRADING_ASSETS | DYNAMIC_SUPER_TREND_ASSETS
MAX_ORDERS_PER_USER_PER_DAY: int = 12


def resolve_hl_symbol(asset: str) -> str:
    """Map MERIDIX canonical asset symbols to Hyperliquid Perpetual symbols."""
    up = asset.upper().strip()
    if "XAU" in up or "PAXG" in up:
        return "PAXG"
    if "BTC" in up:
        return "BTC"
    if "ETH" in up:
        return "ETH"
    return up.split("/")[0].split("-")[0].replace("USDT", "").replace("USDC", "").replace("USD", "")


def enforce_asset_whitelist(asset: str) -> tuple[bool, str, str]:
    """SEC-06: Allow only verified 11 liquid perpetuals; block unverified/illiquid micro-coins."""
    hl_sym = resolve_hl_symbol(asset)
    if hl_sym not in ALLOWED_TRADING_ASSETS:
        return False, "BLOCKED_ASSET_WHITELIST", hl_sym
    return True, "OK", hl_sym


def check_user_daily_abuse_guard(
    *,
    orders_today: int,
    daily_drawdown_pct: float = 0.0,
    max_orders_per_day: int = MAX_ORDERS_PER_USER_PER_DAY,
    max_daily_drawdown_pct: float = 4.0,
) -> tuple[bool, str]:
    """SEC-06: Cap daily orders per user and pause bot if daily drawdown exceeds threshold."""
    if orders_today >= max_orders_per_day:
        return False, f"BLOCKED_DAILY_ORDER_LIMIT ({orders_today}/{max_orders_per_day})"
    if daily_drawdown_pct >= max_daily_drawdown_pct:
        return False, f"BLOCKED_DAILY_DRAWDOWN_CIRCUIT_BREAKER ({daily_drawdown_pct:.2f}% >= {max_daily_drawdown_pct:.2f}%)"
    return True, "OK"


def build_idempotent_cloid(signal_id: str, user_id: str, leg: str = "entry") -> str:
    """Deterministic 32-hex Client Order ID preventing duplicate entries on network retry."""
    raw = f"{signal_id}:{user_id}:{leg}".encode()
    return "0x" + hashlib.sha256(raw).hexdigest()[:32]


# ---------------------------------------------------------------------------
# 4.1 Basis Offset Sync (XAU/USD Spot -> PAXG-PERP)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BasisSyncResult:
    allowed: bool
    reason: str
    basis_pct: float
    paxg_entry: float
    paxg_sl: float
    paxg_tp1: float | None
    paxg_tp2: float | None


def sync_xau_to_paxg_basis(
    *,
    side: str,
    xau_entry: float,
    xau_sl: float,
    paxg_live_price: float,
    xau_tp1: float | None = None,
    xau_tp2: float | None = None,
    max_basis_pct: float = 0.015,
) -> BasisSyncResult:
    """Project proportional XAU/USD SL/TP distances onto live PAXG-PERP price."""
    if xau_entry <= 0 or paxg_live_price <= 0:
        return BasisSyncResult(False, "INVALID_PRICE", 1.0, paxg_live_price, xau_sl, xau_tp1, xau_tp2)

    basis_pct = abs(paxg_live_price - xau_entry) / xau_entry
    if basis_pct > max_basis_pct:
        return BasisSyncResult(
            allowed=False,
            reason=f"PAXG_BASIS_TOO_WIDE ({basis_pct * 100:.2f}% > {max_basis_pct * 100:.2f}%)",
            basis_pct=basis_pct,
            paxg_entry=paxg_live_price,
            paxg_sl=xau_sl,
            paxg_tp1=xau_tp1,
            paxg_tp2=xau_tp2,
        )

    sign = 1.0 if side.upper() == "LONG" else -1.0
    d_sl = abs(xau_entry - xau_sl) / xau_entry
    paxg_sl = paxg_live_price * (1.0 - sign * d_sl)

    paxg_tp1: float | None = None
    if xau_tp1 is not None:
        d_tp1 = abs(xau_tp1 - xau_entry) / xau_entry
        paxg_tp1 = paxg_live_price * (1.0 + sign * d_tp1)

    paxg_tp2: float | None = None
    if xau_tp2 is not None:
        d_tp2 = abs(xau_tp2 - xau_entry) / xau_entry
        paxg_tp2 = paxg_live_price * (1.0 + sign * d_tp2)

    return BasisSyncResult(
        allowed=True,
        reason="OK",
        basis_pct=basis_pct,
        paxg_entry=paxg_live_price,
        paxg_sl=paxg_sl,
        paxg_tp1=paxg_tp1,
        paxg_tp2=paxg_tp2,
    )


# ---------------------------------------------------------------------------
# 4.2 Isolated Margin & Auto update_leverage + Free Margin Guard
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MarginLeverageGuardResult:
    allowed: bool
    reason: str
    effective_leverage: int
    is_cross: bool
    free_margin_ratio: float


def enforce_isolated_margin_and_leverage(
    *,
    hl_symbol: str,
    requested_leverage: int,
    account_equity_usd: float,
    free_margin_usd: float,
    min_free_margin_ratio: float = 0.70,
) -> MarginLeverageGuardResult:
    """Enforce Isolated Margin (is_cross=False), per-asset leverage cap, and >=70% free margin."""
    cap = MAX_EFFECTIVE_LEVERAGE.get(hl_symbol.upper(), 5)
    eff_lev = max(1, min(int(requested_leverage), cap))
    ratio = (free_margin_usd / account_equity_usd) if account_equity_usd > 0 else 0.0
    if account_equity_usd < 25.0:
        return MarginLeverageGuardResult(False, "INSUFFICIENT_EQUITY_LT_25USD", eff_lev, False, ratio)
    if ratio < min_free_margin_ratio:
        return MarginLeverageGuardResult(
            False,
            f"FREE_MARGIN_GUARD ({ratio * 100:.1f}% < {min_free_margin_ratio * 100:.0f}%)",
            eff_lev,
            False,
            ratio,
        )
    return MarginLeverageGuardResult(True, "OK", eff_lev, False, ratio)


# ---------------------------------------------------------------------------
# 4.3 Hyperliquid Metadata Precision Fetcher (szDecimals & 5 Sig-Figs)
# ---------------------------------------------------------------------------
def format_hl_price(price: float, sz_decimals: int) -> float:
    """Hyperliquid Perps rule: max 5 significant figures & max (6 - sz_decimals) decimals."""
    if price > 100_000:
        return float(round(price))
    return round(float(f"{price:.5g}"), max(0, 6 - sz_decimals))


def format_hl_size(size: float, sz_decimals: int) -> float:
    """Always floor quantity to szDecimals so order size never exceeds risk cap."""
    if size <= 0:
        return 0.0
    factor = 10**sz_decimals
    return math.floor(size * factor) / factor


class HyperliquidMetaCache:
    """Caches Hyperliquid `szDecimals` metadata for 6 hours with safe offline defaults."""

    def __init__(self, *, testnet: bool = True, ttl_sec: float = 6 * 3600) -> None:
        self.url = HYPERLIQUID_INFO_TESTNET if testnet else HYPERLIQUID_INFO_MAINNET
        self.ttl_sec = ttl_sec
        self._decimals: dict[str, int] = dict(DEFAULT_SZ_DECIMALS)
        self._fetched_at: float = 0.0

    def refresh(self, *, force: bool = False) -> dict[str, int]:
        now = time.monotonic()
        if not force and self._fetched_at > 0 and (now - self._fetched_at) < self.ttl_sec:
            return dict(self._decimals)
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.post(self.url, json={"type": "meta"})
                resp.raise_for_status()
                data = resp.json()
            universe = data.get("universe", [])
            for item in universe:
                name = str(item.get("name", "")).upper()
                if name and "szDecimals" in item:
                    self._decimals[name] = int(item["szDecimals"])
            self._fetched_at = now
        except Exception:
            # Keep safe defaults if network is unavailable during local offline tests
            pass
        return dict(self._decimals)

    def get_sz_decimals(self, hl_symbol: str, *, allow_network: bool = False) -> int:
        if allow_network and (time.monotonic() - self._fetched_at) >= self.ttl_sec:
            self.refresh()
        return self._decimals.get(hl_symbol.upper(), DEFAULT_SZ_DECIMALS.get(hl_symbol.upper(), 4))


# ---------------------------------------------------------------------------
# 4.4 Hourly Funding Rate Guard & Funding-Adjusted True BEP
# ---------------------------------------------------------------------------
def compute_funding_adjusted_bep(
    *,
    side: str,
    entry_price: float,
    roundtrip_fee_usd: float,
    accumulated_funding_usd: float,
    qty_remaining: float,
    spread_est: float,
    atr_14: float,
) -> float:
    """True BEP including roundtrip fees, accumulated hourly funding, spread, and 0.10*ATR buffer."""
    sign = 1.0 if side.upper() == "LONG" else -1.0
    qty = max(qty_remaining, 1e-9)
    cost_per_unit = (roundtrip_fee_usd + accumulated_funding_usd) / qty
    return entry_price + sign * (cost_per_unit + spread_est + 0.10 * atr_14)


def should_tighten_trailing_for_funding(
    *,
    side: str,
    recent_hourly_funding_rates: list[float],
    in_profit: bool,
    threshold_per_hour: float = 0.0005,
    consecutive_hours: int = 3,
) -> bool:
    """Return True if adverse hourly funding > 0.05%/hr persists for 3 consecutive hours in profit."""
    if not in_profit or len(recent_hourly_funding_rates) < consecutive_hours:
        return False
    tail = recent_hourly_funding_rates[-consecutive_hours:]
    is_long = side.upper() == "LONG"
    # Positive funding hurts LONGS; negative funding hurts SHORTS
    if is_long:
        return all(r > threshold_per_hour for r in tail)
    return all(r < -threshold_per_hour for r in tail)


# ---------------------------------------------------------------------------
# 4.5 Weekend Liquidity & Spread Guard (PAXG-PERP only; BTC remains 24/7)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LiquidityGuardResult:
    allowed: bool
    reason: str


def check_paxg_weekend_and_spread_guard(
    *,
    hl_symbol: str,
    now_utc: datetime | None = None,
    l2_spread_pct: float = 0.0,
    max_spread_pct: float = 0.0015,
) -> LiquidityGuardResult:
    """Block NEW PAXG entries Fri 20:45 UTC -> Sun 22:15 UTC or when L2 spread > 0.15%."""
    if hl_symbol.upper() != "PAXG":
        return LiquidityGuardResult(True, "BTC_24_7_ACTIVE")

    if l2_spread_pct > max_spread_pct:
        return LiquidityGuardResult(
            False,
            f"PAXG_SPREAD_TOO_WIDE ({l2_spread_pct * 100:.3f}% > {max_spread_pct * 100:.2f}%)",
        )

    dt = (now_utc or datetime.now(UTC)).astimezone(UTC)
    wd = dt.weekday()  # Mon=0 .. Fri=4, Sat=5, Sun=6
    hm = dt.hour * 60 + dt.minute

    is_weekend_window = (
        (wd == 4 and hm >= 20 * 60 + 45)  # Friday >= 20:45 UTC
        or (wd == 5)                      # All Saturday
        or (wd == 6 and hm < 22 * 60 + 15)  # Sunday < 22:15 UTC
    )
    if is_weekend_window:
        return LiquidityGuardResult(False, "PAXG_WEEKEND_LIQUIDITY_BLACKOUT")

    return LiquidityGuardResult(True, "OK")
