"""TradingView Radar Idea Parser & MERIDIX Quantitative Re-Analysis Gate (`src/terminal/tradingview_radar_analyzer.py`).

Purpose:
- Inspects live Radar items originating from TradingView (`tradingview.com/chart/...` or `TradingView*` RSS sources).
- Extracts structured directional bias (BUY/SELL) and optional numeric setup levels (trigger/entry, invalidation/SL, targets/TP)
  from sanitized headline + RSS summary text (zero external LLM API keys, strictly prompt-injection safe).
- Re-analyzes every TradingView setup against MERIDIX's own deterministic 9-factor + V23/AMT quantitative engine.
- ONLY approves entry (`CONFIRMED_FOR_ENTRY`) when:
  1. Kill-Switch, Volatility Shock, Dead-Vol Compression, and AMT Wall-Veto are all clear.
  2. TradingView invalidation level has NOT already been breached by live price.
  3. MERIDIX's own quantitative `net_score` aligns with the TradingView bias AND >= 3 independent MERIDIX pillars confirm.
  4. Final risk sizing still passes 100% through `compute_smart_capital_allocation()` (identical Paper Demo & Real Money).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

TV_SYMBOL_ALIASES: dict[str, str] = {
    "XAUUSD": "PAXG",
    "XAU": "PAXG",
    "GOLD": "PAXG",
    "PAXG": "PAXG",
    "PAXGUSD": "PAXG",
    "PAXGUSDT": "PAXG",
    "BTCUSD": "BTC",
    "BTCUSDT": "BTC",
    "BTC": "BTC",
    "BITCOIN": "BTC",
    "ETHUSD": "ETH",
    "ETHUSDT": "ETH",
    "ETH": "ETH",
    "ETHEREUM": "ETH",
    "SOLUSD": "SOL",
    "SOLUSDT": "SOL",
    "SOL": "SOL",
    "SOLANA": "SOL",
    "LINKUSD": "LINK",
    "LINKUSDT": "LINK",
    "LINK": "LINK",
    "CHAINLINK": "LINK",
    "DOGEUSD": "DOGE",
    "DOGEUSDT": "DOGE",
    "DOGE": "DOGE",
    "SUIUSD": "SUI",
    "SUIUSDT": "SUI",
    "SUI": "SUI",
    "XRPUSD": "XRP",
    "XRPUSDT": "XRP",
    "XRP": "XRP",
    "BNBUSD": "BNB",
    "BNBUSDT": "BNB",
    "BNB": "BNB",
    "AVAXUSD": "AVAX",
    "AVAXUSDT": "AVAX",
    "AVAX": "AVAX",
    "HYPEUSD": "HYPE",
    "HYPEUSDT": "HYPE",
    "HYPE": "HYPE",
    "HYPERLIQUID": "HYPE",
}

_BULL_PATTERNS: tuple[tuple[str, float], ...] = (
    (r"\bbullish\s+bias\b", 2.5),
    (r"\bbulls?\s+target\b", 2.5),
    (r"\bbullish\b", 2.0),
    (r"\blong\s+(?:setup|entry|idea|position|opportunity|continuation)\b", 2.5),
    (r"\bbuy\s+(?:zone|setup|dip|entry|signal)\b", 2.0),
    (r"\bupside\s+target\b", 2.0),
    (r"\bbounce\b", 1.2),
    (r"\bbreakout\s+(?:up|higher|above)\b", 2.0),
    (r"\baccumulation\b", 1.2),
    (r"\buptrend\b", 1.5),
    (r"\binvalid(?:ation)?\s+below\b", 2.0),
    (r"\bhigher\s+highs?\b", 1.2),
)

_BEAR_PATTERNS: tuple[tuple[str, float], ...] = (
    (r"\bbearish\s+bias\b", 2.5),
    (r"\bbears?\s+target\b", 2.5),
    (r"\bbearish\b", 2.0),
    (r"\bshort\s+(?:setup|entry|idea|position|opportunity|continuation)\b", 2.5),
    (r"\bsell\s+(?:zone|setup|rally|entry|signal)\b", 2.0),
    (r"\bdownside\s+target\b", 2.0),
    (r"\bbreakdown\b", 2.0),
    (r"\bdistribution\b", 1.2),
    (r"\bdowntrend\b", 1.5),
    (r"\binvalid(?:ation)?\s+above\b", 2.0),
    (r"\brejection\s+from\b", 1.5),
    (r"\blower\s+lows?\b", 1.2),
)

_NUM_RE = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"


def _parse_float(token: str) -> float | None:
    try:
        val = float(token.replace(",", ""))
        return val if val > 0 else None
    except ValueError:
        return None


def is_tradingview_item(item: dict[str, Any]) -> bool:
    """Return True if the sanitized radar cluster originates from TradingView."""
    if item.get("injection_quarantined"):
        return False
    src = str(item.get("primary_source") or item.get("source") or "").lower()
    url = str(item.get("url") or "").lower()
    return ("tradingview" in src) or ("tradingview.com/" in url)


def resolve_tv_symbol(headline: str, excerpt: str = "", url: str = "", affected_symbols: list[str] | None = None) -> str | None:
    """Resolve TradingView idea ticker/title/URL to a MERIDIX tradeable symbol."""
    # 1. URL path often has /chart/XAUUSD/... or /chart/BTCUSD/...
    m_url = re.search(r"tradingview\.com/chart/([A-Za-z0-9_]+)/", url, flags=re.IGNORECASE)
    if m_url:
        raw_sym = m_url.group(1).upper().replace("PERP", "").replace(".P", "")
        if raw_sym in TV_SYMBOL_ALIASES:
            return TV_SYMBOL_ALIASES[raw_sym]

    # 2. Explicit EXCHANGE:SYMBOL notation (e.g. OANDA:XAUUSD, BINANCE:BTCUSDT)
    blob = f"{headline} {excerpt}"
    for m_ex in re.finditer(r"\b[A-Z0-9_]{2,12}:([A-Z0-9]{3,12})\b", blob.upper()):
        tok = m_ex.group(1).replace("PERP", "")
        if tok in TV_SYMBOL_ALIASES:
            return TV_SYMBOL_ALIASES[tok]

    # 3. Keyword match in headline + excerpt
    upper_padded = f" {re.sub(r'[^A-Z0-9]+', ' ', blob.upper())} "
    for kw, mapped in TV_SYMBOL_ALIASES.items():
        if f" {kw} " in upper_padded:
            return mapped

    # 4. Fallback to cluster affected_symbols
    if affected_symbols:
        for sym in affected_symbols:
            s_up = str(sym).upper()
            if s_up in TV_SYMBOL_ALIASES.values():
                return s_up
    return None


def _extract_prices_near(text: str, pattern: str, mark_price: float | None = None) -> list[float]:
    out: list[float] = []
    for m in re.finditer(pattern, text, flags=re.IGNORECASE):
        seg = m.group(0)
        for nm in re.finditer(_NUM_RE, seg):
            v = _parse_float(nm.group(1))
            if v is None:
                continue
            # Filter out obvious calendar years if mark_price is far away
            if mark_price and mark_price > 0:
                if abs(v - mark_price) / mark_price > 0.25:
                    continue
            elif 1990 <= v <= 2035 and "." not in nm.group(1) and "," not in nm.group(1):
                continue
            if v not in out:
                out.append(v)
    return out


def extract_tradingview_setup(item: dict[str, Any], *, mark_price: float | None = None) -> dict[str, Any]:
    """Extract directional bias and numeric setup levels from a TradingView Radar item."""
    headline = str(item.get("headline") or item.get("title") or "")
    excerpt = str(item.get("excerpt") or item.get("summary") or "")
    url = str(item.get("url") or "")
    affected = list(item.get("affected_symbols") or [])
    text = f"{headline}. {excerpt}".strip()

    symbol = resolve_tv_symbol(headline, excerpt, url, affected)

    bull_score = 0.0
    bear_score = 0.0
    for pat, w in _BULL_PATTERNS:
        if re.search(pat, text, flags=re.IGNORECASE):
            bull_score += w
    for pat, w in _BEAR_PATTERNS:
        if re.search(pat, text, flags=re.IGNORECASE):
            bear_score += w

    # Extract conditional two-way breakout levels (e.g. "Buy Above 3,826, Sell Below 3,786")
    buy_above_lvls = _extract_prices_near(
        text,
        rf"(?:buy|long)\s+(?:above|over|>)\s*{_NUM_RE}",
        mark_price=mark_price,
    )
    sell_below_lvls = _extract_prices_near(
        text,
        rf"(?:sell|short)\s+(?:below|under|<)\s*{_NUM_RE}",
        mark_price=mark_price,
    )
    buy_above = buy_above_lvls[0] if buy_above_lvls else None
    sell_below = sell_below_lvls[0] if sell_below_lvls else None

    if buy_above is not None or sell_below is not None:
        if mark_price and mark_price > 0:
            if buy_above is not None and mark_price >= buy_above:
                bias = "BUY"
            elif sell_below is not None and mark_price <= sell_below:
                bias = "SELL"
            else:
                bias = "BREAKOUT_WAIT"
        elif bull_score >= 1.5 and bull_score >= bear_score + 1.0:
            bias = "BUY"
        elif bear_score >= 1.5 and bear_score >= bull_score + 1.0:
            bias = "SELL"
        else:
            bias = "BREAKOUT_WAIT"
    elif bull_score >= 1.5 and bull_score >= bear_score + 1.0:
        bias = "BUY"
    elif bear_score >= 1.5 and bear_score >= bull_score + 1.0:
        bias = "SELL"
    else:
        bias = "NEUTRAL"

    # Extract explicit price levels around setup keywords
    triggers = _extract_prices_near(
        text,
        rf"(?:trigger\d*|entry|poi|sweep\s+to|pullback\s+to|retest(?:\s+of)?|near)\s*[:=@]?\s*{_NUM_RE}(?:\s*[/\-]\s*{_NUM_RE})?",
        mark_price=mark_price,
    )
    invalids = _extract_prices_near(
        text,
        rf"(?:invalid(?:ation)?(?:\s+(?:below|above))?|stop\s*loss|\bsl\b)\s*[:=@]?\s*{_NUM_RE}",
        mark_price=mark_price,
    )
    targets = _extract_prices_near(
        text,
        rf"(?:(?:bulls?|bears?)\s+target|targets?|\btp\d?\b|upside\s+to|downside\s+to)\s*[:=@]?\s*{_NUM_RE}(?:\s*(?:then|and|/|->|-)\s*{_NUM_RE})?",
        mark_price=mark_price,
    )

    tv_entry = triggers[0] if triggers else (buy_above if bias == "BUY" else (sell_below if bias == "SELL" else None))
    tv_sl = invalids[0] if invalids else None
    tv_tp = targets[-1] if targets else None

    # Validate directional geometry if mark_price is known
    ref_px = tv_entry or mark_price
    if ref_px and ref_px > 0 and bias in {"BUY", "SELL"}:
        if tv_sl is not None:
            if (bias == "BUY" and tv_sl >= ref_px) or (bias == "SELL" and tv_sl <= ref_px):
                tv_sl = None
        if tv_tp is not None:
            if (bias == "BUY" and tv_tp <= ref_px) or (bias == "SELL" and tv_tp >= ref_px):
                tv_tp = None

    rr_ratio = None
    if ref_px and tv_sl and tv_tp:
        risk = abs(ref_px - tv_sl)
        reward = abs(tv_tp - ref_px)
        if risk > 0:
            rr_ratio = round(reward / risk, 2)

    return {
        "cluster_id": str(item.get("cluster_id") or ""),
        "symbol": symbol,
        "bias": bias,
        "bull_keyword_score": round(bull_score, 2),
        "bear_keyword_score": round(bear_score, 2),
        "entry_triggers": triggers[:3],
        "buy_above": buy_above,
        "sell_below": sell_below,
        "tv_entry": tv_entry,
        "tv_stop_loss": tv_sl,
        "tv_take_profit": tv_tp,
        "tv_targets": targets[:3],
        "tv_rr_ratio": rr_ratio,
        "has_explicit_levels": bool(tv_sl or tv_tp or tv_entry or buy_above or sell_below),
        "headline": headline,
        "url": url,
        "published_at_utc": str(item.get("published_at_utc") or ""),
    }


def _idea_age_hours(published_at_utc: str) -> float | None:
    if not published_at_utc:
        return None
    try:
        dt = datetime.fromisoformat(published_at_utc.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, (datetime.now(UTC) - dt).total_seconds() / 3600.0)
    except Exception:
        return None


def reanalyze_tradingview_setup_with_meridix(
    *,
    tv_setup: dict[str, Any],
    brief: dict[str, Any],
    mark_price: float,
    kill_switch_active: bool = False,
    max_idea_age_hours: float = 24.0,
) -> dict[str, Any]:
    """Re-analyze a TradingView setup using MERIDIX's own live quantitative brief.

    Never blindly copies a TradingView idea: requires MERIDIX risk clearance, price validity,
    directional `net_score` alignment, and >= 3 independent confirming MERIDIX pillars.
    """
    symbol = str(tv_setup.get("symbol") or "").upper()
    side = str(tv_setup.get("bias") or "NEUTRAL").upper()

    def _reject(code: str, reason: str, confirming: list[str] | None = None, conflicting: list[str] | None = None) -> dict[str, Any]:
        return {
            "confirmed": False,
            "status": code,
            "symbol": symbol or None,
            "side": side,
            "reason": reason,
            "confirming_factors": confirming or [],
            "conflicting_factors": conflicting or [],
            "confluence_count": len(confirming or []),
            "tv_setup": tv_setup,
        }

    if not symbol or mark_price <= 0:
        return _reject("REJECTED_UNMAPPED_ASSET", "Symbol TradingView tidak cocok dengan instrumen aktif MERIDIX.")
    if side not in {"BUY", "SELL"}:
        return _reject("REJECTED_NO_CLEAR_BIAS", "Ide TradingView tidak memiliki arah BUY/SELL yang tegas.")
    if kill_switch_active:
        return _reject("REJECTED_KILL_SWITCH", "Kill-Switch aktif; seluruh entry otomatis dihentikan.")

    age_h = _idea_age_hours(str(tv_setup.get("published_at_utc") or ""))
    if age_h is not None and age_h > max_idea_age_hours:
        return _reject("REJECTED_STALE_IDEA", f"Ide TradingView terlalu lama ({age_h:.1f}j > {max_idea_age_hours:.0f}j).")

    # Respect ALL MERIDIX hard risk & volatility gates
    verdict = str(brief.get("verdict") or "")
    blocked_verdicts = {
        "RISK_HALTED_KILL_SWITCH",
        "RISK_GATED_VOLATILITY",
        "WAIT_DEAD_VOL_COMPRESSION",
        "WAIT_AMT_WALL_VETO",
    }
    if verdict in blocked_verdicts:
        return _reject("REJECTED_MERIDIX_RISK_GATE", f"Ditolak oleh gerbang risiko MERIDIX ({verdict}): {brief.get('risk_ruling', '')}")

    # Enforce HTF V22 Hard Gate Alignment: never allow counter-trend TV-Radar entries against 1D/4H structure
    if brief.get("v22_ready"):
        htf_ok = (side == "BUY" and bool(brief.get("v22_hard_gate_long"))) or (
            side == "SELL" and bool(brief.get("v22_hard_gate_short"))
        )
        if not htf_ok:
            return _reject(
                "REJECTED_HTF_V22_CONFLICT",
                f"Ide TradingView {side} berlawanan dengan HTF V22 Hard Gate (1D/4H tidak searah).",
            )

    # Validate explicit TradingView invalidation & trigger proximity against live mark price
    tv_sl = tv_setup.get("tv_stop_loss")
    tv_entry = tv_setup.get("tv_entry")
    tv_tp = tv_setup.get("tv_take_profit")

    if tv_sl is not None:
        if (side == "BUY" and mark_price <= float(tv_sl)) or (side == "SELL" and mark_price >= float(tv_sl)):
            return _reject("REJECTED_INVALIDATED_BY_PRICE", f"Harga live (${mark_price:,.4f}) sudah menembus invalidation TradingView (${float(tv_sl):,.4f}).")

    if tv_entry is not None:
        entry_gap_pct = abs(mark_price - float(tv_entry)) / mark_price * 100.0
        if entry_gap_pct > 3.5:
            return _reject(
                "WATCHING_PRICE_AWAY_FROM_TRIGGER",
                f"Harga live (${mark_price:,.4f}) berjarak {entry_gap_pct:.2f}% dari trigger TradingView (${float(tv_entry):,.4f}) — batas maks 3.5%.",
            )

    # Independent MERIDIX pillar confluence audit
    want_bias = "BULL" if side == "BUY" else "BEAR"
    opp_bias = "BEAR" if side == "BUY" else "BULL"
    factor_matrix = list(brief.get("factor_matrix") or [])

    confirming: list[str] = []
    conflicting: list[str] = []
    net_score = 0.0
    amt_aligned = False
    smc_aligned = False

    for f in factor_matrix:
        f_name = str(f.get("factor") or "")
        f_bias = str(f.get("bias") or "NEUTRAL").upper()
        f_score = float(f.get("score") or 0.0)
        net_score += f_score
        if f_bias == want_bias:
            confirming.append(f"{f_name} ({f_score:+.1f})")
            if "AMT" in f_name.upper():
                amt_aligned = True
            if "SMC" in f_name.upper() or "V22" in f_name.upper():
                smc_aligned = True
        elif f_bias == opp_bias:
            conflicting.append(f"{f_name} ({f_score:+.1f})")

    # Check MERIDIX net score alignment (strict >= 25.0 to match 9-factor conviction bar)
    signed_net = net_score if side == "BUY" else -net_score
    if signed_net < 25.0:
        return _reject(
            "WATCHING_PENDING_CONFIRMATION",
            f"Skor kuantitatif MERIDIX belum cukup kuat searah ide {side} TradingView (net_score={net_score:+.1f}, butuh {'≥ +25.0' if side == 'BUY' else '≤ -25.0'}).",
            confirming=confirming,
            conflicting=conflicting,
        )

    min_pillars = 3 if brief.get("v22_ready") else 4
    if len(confirming) < min_pillars:
        return _reject(
            "WATCHING_PENDING_CONFIRMATION",
            f"Konfluensi MERIDIX belum cukup ({len(confirming)}/{min_pillars} pilar searah: {', '.join(confirming) or 'none'}).",
            confirming=confirming,
            conflicting=conflicting,
        )

    # Require structural confirmation from either SMC/V22 or AMT (never enter purely on funding/news)
    if not (smc_aligned or amt_aligned):
        return _reject(
            "WATCHING_NO_STRUCTURAL_CONFIRM",
            "Belum ada konfirmasi struktur SMC/V22 atau AMT Value Area yang searah dengan ide TradingView.",
            confirming=confirming,
            conflicting=conflicting,
        )

    # Compute final risk-bounded SL / TP (V23/v2.6 structural bounds: 1.2% <= SL <= 5.5%)
    plan = brief.get("trade_plan") or {}
    meridix_sl = float(plan.get("stop_loss") or 0.0)
    if meridix_sl <= 0:
        sl_pct = 0.025
        meridix_sl = mark_price * (1.0 - sl_pct if side == "BUY" else 1.0 + sl_pct)

    final_sl = meridix_sl
    sl_source = "MERIDIX_ATR_STRUCTURAL"
    if tv_sl is not None:
        tv_sl_dist = abs(mark_price - float(tv_sl)) / mark_price
        if 0.012 <= tv_sl_dist <= 0.055:
            final_sl = float(tv_sl)
            sl_source = "TRADINGVIEW_INVALIDATION"

    sl_dist = abs(mark_price - final_sl)
    if sl_dist <= 0:
        return _reject("REJECTED_INVALID_SL", "Jarak SL tidak valid.")

    # Enforce minimum 2.25R TP2 (or TV TP if >= 1.8R and reasonable)
    default_tp2 = mark_price + sl_dist * 2.25 if side == "BUY" else mark_price - sl_dist * 2.25
    final_tp = default_tp2
    if tv_tp is not None:
        tv_rr = abs(float(tv_tp) - mark_price) / sl_dist
        if tv_rr >= 1.8:
            final_tp = float(tv_tp)

    rr_final = round(abs(final_tp - mark_price) / sl_dist, 2)
    if rr_final < 1.5:
        return _reject("REJECTED_LOW_RR", f"Risk-Reward akhir terlalu kecil ({rr_final:.2f}R < 1.50R).", confirming, conflicting)

    # Conservative conviction tier for Smart Capital Engine
    v22_hard_aligned = (
        (side == "BUY" and verdict == "ACTIONABLE_LONG")
        or (side == "SELL" and verdict == "ACTIONABLE_SHORT")
    )
    conviction_tier = "HIGH" if (v22_hard_aligned or (len(confirming) >= 4 and smc_aligned and amt_aligned)) else "CONFIRMED"

    bep_trig = mark_price + sl_dist * 0.28 if side == "BUY" else mark_price - sl_dist * 0.28
    mid_lock_trig = mark_price + sl_dist * 1.50 if side == "BUY" else mark_price - sl_dist * 1.50

    return {
        "confirmed": True,
        "status": "CONFIRMED_FOR_ENTRY",
        "symbol": symbol,
        "side": side,
        "entry_price": round(mark_price, 6),
        "stop_loss": round(final_sl, 6),
        "sl_source": sl_source,
        "bep_trigger_028r": round(bep_trig, 6),
        "mid_lock_trigger_150r": round(mid_lock_trig, 6),
        "take_profit": round(final_tp, 6),
        "rr_ratio": rr_final,
        "conviction_tier": conviction_tier,
        "meridix_net_score": round(net_score, 1),
        "confluence_count": len(confirming),
        "confirming_factors": confirming,
        "conflicting_factors": conflicting,
        "reason": f"TradingView {side} terkonfirmasi oleh {len(confirming)} pilar MERIDIX (net {net_score:+.1f}, RR {rr_final:.2f}R, SL={sl_source}).",
        "tv_setup": tv_setup,
    }
