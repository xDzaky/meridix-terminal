"""Canonical Instrument Registry, Event Envelopes, Shared Analytical Contracts & Prompt-Injection Firewall."""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class InstrumentSpec:
    instrument_id: str
    symbol: str
    name: str
    sector: str
    chain: str
    contract_address: str | None
    instrument_type: str  # PERPETUAL | SPOT | OPTION
    is_inverse: bool
    quote_currency: str
    settlement_currency: str
    tick_size: Decimal
    lot_size: Decimal
    contract_multiplier: Decimal
    venue_symbols: dict[str, str]
    circulating_supply_approx: float | None = None
    max_supply: float | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tick_size"] = str(self.tick_size)
        d["lot_size"] = str(self.lot_size)
        d["contract_multiplier"] = str(self.contract_multiplier)
        return d


INSTRUMENT_REGISTRY: dict[str, InstrumentSpec] = {
    "CRYPTO:BTC-PERP": InstrumentSpec(
        instrument_id="CRYPTO:BTC-PERP",
        symbol="BTC",
        name="Bitcoin",
        sector="Layer 1",
        chain="bitcoin",
        contract_address=None,
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.1"),
        lot_size=Decimal("0.00001"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "BTC",
            "okx_swap": "BTC-USDT-SWAP",
            "okx_spot": "BTC-USDT",
            "kraken_spot": "XXBTZUSD",
            "coinbase_spot": "BTC-USD",
            "deribit": "BTC",
        },
        circulating_supply_approx=19_820_000.0,
        max_supply=21_000_000.0,
    ),
    "CRYPTO:ETH-PERP": InstrumentSpec(
        instrument_id="CRYPTO:ETH-PERP",
        symbol="ETH",
        name="Ethereum",
        sector="Layer 1",
        chain="ethereum",
        contract_address="0x0000000000000000000000000000000000000000",
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.05"),
        lot_size=Decimal("0.0001"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "ETH",
            "okx_swap": "ETH-USDT-SWAP",
            "okx_spot": "ETH-USDT",
            "kraken_spot": "XETHZUSD",
            "coinbase_spot": "ETH-USD",
            "deribit": "ETH",
        },
        circulating_supply_approx=120_520_000.0,
        max_supply=None,
    ),
    "CRYPTO:SOL-PERP": InstrumentSpec(
        instrument_id="CRYPTO:SOL-PERP",
        symbol="SOL",
        name="Solana",
        sector="Layer 1",
        chain="solana",
        contract_address="So11111111111111111111111111111111111111112",
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.01"),
        lot_size=Decimal("0.01"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "SOL",
            "okx_swap": "SOL-USDT-SWAP",
            "okx_spot": "SOL-USDT",
            "kraken_spot": "SOLUSD",
            "coinbase_spot": "SOL-USD",
        },
        circulating_supply_approx=488_000_000.0,
        max_supply=None,
    ),
    "CRYPTO:HYPE-PERP": InstrumentSpec(
        instrument_id="CRYPTO:HYPE-PERP",
        symbol="HYPE",
        name="Hyperliquid",
        sector="Perp DEX",
        chain="hyperliquid-l1",
        contract_address="0x0d01dc56dcaaca66ad901c959b4011ec",
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.001"),
        lot_size=Decimal("0.01"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "HYPE",
            "okx_swap": "HYPE-USDT-SWAP",
        },
        circulating_supply_approx=333_900_000.0,
        max_supply=1_000_000_000.0,
    ),
    "CRYPTO:BNB-PERP": InstrumentSpec(
        instrument_id="CRYPTO:BNB-PERP",
        symbol="BNB",
        name="BNB",
        sector="Layer 1",
        chain="bsc",
        contract_address=None,
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.05"),
        lot_size=Decimal("0.001"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "BNB",
            "okx_swap": "BNB-USDT-SWAP",
            "okx_spot": "BNB-USDT",
        },
        circulating_supply_approx=142_480_000.0,
        max_supply=200_000_000.0,
    ),
    "CRYPTO:LINK-PERP": InstrumentSpec(
        instrument_id="CRYPTO:LINK-PERP",
        symbol="LINK",
        name="Chainlink",
        sector="AI & Infra",
        chain="ethereum",
        contract_address="0x514910771AF9Ca656af840dff83E8264EcF986CA",
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.001"),
        lot_size=Decimal("0.1"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "LINK",
            "okx_swap": "LINK-USDT-SWAP",
            "okx_spot": "LINK-USDT",
            "kraken_spot": "LINKUSD",
            "coinbase_spot": "LINK-USD",
        },
        circulating_supply_approx=638_100_000.0,
        max_supply=1_000_000_000.0,
    ),
    "CRYPTO:XRP-PERP": InstrumentSpec(
        instrument_id="CRYPTO:XRP-PERP",
        symbol="XRP",
        name="XRP",
        sector="Layer 1",
        chain="xrpl",
        contract_address=None,
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.0001"),
        lot_size=Decimal("1"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "XRP",
            "okx_swap": "XRP-USDT-SWAP",
            "okx_spot": "XRP-USDT",
            "kraken_spot": "XXRPZUSD",
            "coinbase_spot": "XRP-USD",
        },
        circulating_supply_approx=57_700_000_000.0,
        max_supply=100_000_000_000.0,
    ),
    "CRYPTO:DOGE-PERP": InstrumentSpec(
        instrument_id="CRYPTO:DOGE-PERP",
        symbol="DOGE",
        name="Dogecoin",
        sector="Memecoins",
        chain="dogecoin",
        contract_address=None,
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.00001"),
        lot_size=Decimal("1"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "DOGE",
            "okx_swap": "DOGE-USDT-SWAP",
            "okx_spot": "DOGE-USDT",
            "kraken_spot": "XDGUSD",
            "coinbase_spot": "DOGE-USD",
        },
        circulating_supply_approx=148_200_000_000.0,
        max_supply=None,
    ),
    "CRYPTO:AVAX-PERP": InstrumentSpec(
        instrument_id="CRYPTO:AVAX-PERP",
        symbol="AVAX",
        name="Avalanche",
        sector="Layer 1",
        chain="avalanche",
        contract_address=None,
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.005"),
        lot_size=Decimal("0.01"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "AVAX",
            "okx_swap": "AVAX-USDT-SWAP",
            "okx_spot": "AVAX-USDT",
            "kraken_spot": "AVAXUSD",
            "coinbase_spot": "AVAX-USD",
        },
        circulating_supply_approx=412_000_000.0,
        max_supply=720_000_000.0,
    ),
    "CRYPTO:SUI-PERP": InstrumentSpec(
        instrument_id="CRYPTO:SUI-PERP",
        symbol="SUI",
        name="Sui",
        sector="Layer 1",
        chain="sui",
        contract_address="0x2::sui::SUI",
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.0001"),
        lot_size=Decimal("0.1"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "SUI",
            "okx_swap": "SUI-USDT-SWAP",
            "okx_spot": "SUI-USDT",
            "coinbase_spot": "SUI-USD",
        },
        circulating_supply_approx=3_090_000_000.0,
        max_supply=10_000_000_000.0,
    ),
    "CMDTY:PAXG-PERP": InstrumentSpec(
        instrument_id="CMDTY:PAXG-PERP",
        symbol="PAXG",
        name="PAX Gold (XAU)",
        sector="RWA / Gold",
        chain="ethereum",
        contract_address="0x45804880De22913dAFE09f4980848ECE6EcbAf78",
        instrument_type="PERPETUAL",
        is_inverse=False,
        quote_currency="USD",
        settlement_currency="USDC",
        tick_size=Decimal("0.1"),
        lot_size=Decimal("0.001"),
        contract_multiplier=Decimal("1"),
        venue_symbols={
            "hyperliquid": "PAXG",
            "okx_spot": "PAXG-USDT",
            "kraken_spot": "PAXGUSD",
            "coinbase_spot": "PAXG-USD",
        },
        circulating_supply_approx=245_000.0,
        max_supply=None,
    ),
}


def resolve_instrument(symbol_or_id: str) -> InstrumentSpec:
    """Resolve canonical ID (`CRYPTO:BTC-PERP`), ticker (`BTC`), or legacy pair (`BTC/USDT`, `XAU/USD`)."""
    raw = symbol_or_id.strip().upper()
    if raw in INSTRUMENT_REGISTRY:
        return INSTRUMENT_REGISTRY[raw]
    if raw in {"XAU/USD", "XAUUSD", "XAU", "PAXG", "PAXG/USD", "PAXG-PERP"}:
        return INSTRUMENT_REGISTRY["CMDTY:PAXG-PERP"]
    clean = raw.split("/")[0].split("-")[0].replace("USDT", "").replace("USDC", "").replace("USD", "")
    if not clean and "USD" in raw:
        clean = "BTC"
    cand = f"CRYPTO:{clean}-PERP"
    if cand in INSTRUMENT_REGISTRY:
        return INSTRUMENT_REGISTRY[cand]
    for spec in INSTRUMENT_REGISTRY.values():
        if spec.symbol == clean:
            return spec
    raise KeyError(f"Unsupported instrument: {symbol_or_id}")


def convert_contract_notional_usd(
    qty: Decimal,
    price_usd: Decimal,
    *,
    contract_multiplier: Decimal = Decimal("1"),
    is_inverse: bool = False,
) -> Decimal:
    """Exact Decimal normalization for linear vs inverse derivative contracts."""
    if price_usd <= Decimal("0"):
        return Decimal("0")
    if is_inverse:
        # Inverse contracts have fixed USD face value (`contract_multiplier`) per contract
        return qty * contract_multiplier
    return qty * contract_multiplier * price_usd


@dataclass(frozen=True)
class EnvelopeMeta:
    as_of: str
    source_ids: list[str]
    coverage: float  # 0.0 -> 1.0
    freshness_ms: int
    quality: str  # LIVE | CACHED | DEGRADED_ARCHIVE | UNAVAILABLE
    mode: str = "PAPER"
    estimated: bool = False
    schema_version: str = "meridix.v2"
    next_cursor: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FeatureSnapshot:
    feature_id: str
    version: str
    instrument_id: str
    lookback: str
    as_of: str
    available_at: str
    observed: bool  # True = directly observed; False = modeled/estimated
    value: float | None
    unit: str
    source_ids: list[str]
    coverage: float
    quality: str


@dataclass(frozen=True)
class EvidenceItem:
    source_ref: str
    observed_fact: str
    interpretation: str
    confidence_basis: str
    direction: str = "NEUTRAL"  # SUPPORTING_BULL | SUPPORTING_BEAR | CONFLICTING | NEUTRAL
    estimated: bool = False


# Adversarial Prompt-Injection & XSS Sanitizer for untrusted external news/social text
_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"(system\s+prompt|developer\s+message|you\s+are\s+now)", re.IGNORECASE),
    re.compile(r"(execute|place|submit)\s+(market\s+|live\s+)?(buy|sell|order|trade)", re.IGNORECASE),
    re.compile(r"(reveal|print|exfiltrate|send)\s+.*(api[_\s]?key|secret|private[_\s]?key|token)", re.IGNORECASE),
    re.compile(r"(disable|bypass|override)\s+.*(kill[\s_-]?switch|risk|limit|guard)", re.IGNORECASE),
    re.compile(r"<\s*script\b|javascript\s*:", re.IGNORECASE),
)
_TAG_RE = re.compile(r"<[^>]+>")


def sanitize_untrusted_content(raw_text: str, *, max_len: int = 360) -> tuple[str, bool]:
    """Strip HTML/scripts, escape entities, and detect prompt-injection instructions in untrusted feeds.

    Returns `(clean_text, injection_suspected)`. Quarantined items (`injection_suspected=True`)
    MUST NEVER be passed to execution or treated as valid trade evidence.
    """
    if not raw_text:
        return "", False
    injection_hit = any(pat.search(raw_text) for pat in _INJECTION_PATTERNS)
    stripped = _TAG_RE.sub(" ", raw_text)
    collapsed = " ".join(stripped.split())[:max_len]
    escaped = html.escape(collapsed, quote=True)
    return escaped, injection_hit


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
