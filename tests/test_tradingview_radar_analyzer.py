"""Unit tests for TradingView Radar Idea Parser & MERIDIX Re-Analysis Gate."""

from __future__ import annotations

from datetime import UTC, datetime

from src.terminal.tradingview_radar_analyzer import (
    extract_tradingview_setup,
    is_tradingview_item,
    reanalyze_tradingview_setup_with_meridix,
)


def _fresh_utc() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _sample_xau_tv_item() -> dict:
    return {
        "cluster_id": "tvxau001abcdef",
        "headline": "GOLD - The hunt for liquidity before the Fed decision for OANDA:XAUUSD",
        "excerpt": (
            "OANDA:XAUUSD is consolidating near 3,784, trading right at the 3,772 trigger just hours before "
            "the Fed decision, with a bullish bias still intact. Liquidity sweep to 3,772/3,755 before bounce. "
            "Bulls target 3,791 then 3,823. Invalid below 3,738."
        ),
        "primary_source": "TradingView Commodities",
        "url": "https://www.tradingview.com/chart/XAUUSD/nK6KQb5k-GOLD-The-hunt-for-liquidity-before-the-Fed-decision/",
        "published_at_utc": _fresh_utc(),
        "affected_symbols": ["PAXG"],
        "injection_quarantined": False,
    }


def _bullish_meridix_brief(mark_price: float = 3784.0, verdict: str = "WAIT_HTF_V22_HARD_GATE", v22_ready: bool = True, htf_long: bool = True) -> dict:
    return {
        "verdict": verdict,
        "risk_ruling": "Standing by",
        "v22_ready": v22_ready,
        "v22_hard_gate_long": htf_long,
        "v22_hard_gate_short": False,
        "trade_plan": {
            "side": "BUY",
            "stop_loss": round(mark_price * 0.982, 4),
            "take_profit_225r": round(mark_price * 1.0405, 4),
        },
        "factor_matrix": [
            {"factor": "SMC / ICT & V22 Cycle-Alpha", "agent": "AGT-04", "bias": "BULL", "score": 14.0},
            {"factor": "AMT Value Area & TPO", "agent": "AGT-04", "bias": "BULL", "score": 8.5},
            {"factor": "L2 Bookmap Liquidity Walls", "agent": "AGT-04", "bias": "BULL", "score": 5.0},
            {"factor": "Macro, News & Funding", "agent": "AGT-01/02", "bias": "NEUTRAL", "score": 0.0},
        ],
    }


def test_extract_xau_tradingview_setup_and_confirm() -> None:
    item = _sample_xau_tv_item()
    assert is_tradingview_item(item) is True

    setup = extract_tradingview_setup(item, mark_price=3784.0)
    assert setup["symbol"] == "PAXG"
    assert setup["bias"] == "BUY"
    assert setup["tv_stop_loss"] == 3738.0
    assert setup["tv_take_profit"] == 3823.0
    assert setup["has_explicit_levels"] is True

    res = reanalyze_tradingview_setup_with_meridix(
        tv_setup=setup,
        brief=_bullish_meridix_brief(mark_price=3784.0),
        mark_price=3784.0,
    )
    assert res["confirmed"] is True
    assert res["status"] == "CONFIRMED_FOR_ENTRY"
    assert res["symbol"] == "PAXG"
    assert res["side"] == "BUY"
    # 3738 is 1.216% below 3784 -> within V23 structural bounds [1.2%, 5.5%]
    assert res["stop_loss"] == 3738.0
    assert res["sl_source"] == "TRADINGVIEW_INVALIDATION"
    assert res["confluence_count"] == 3


def test_reject_when_price_breaches_tv_invalidation() -> None:
    item = _sample_xau_tv_item()
    setup = extract_tradingview_setup(item, mark_price=3784.0)

    res = reanalyze_tradingview_setup_with_meridix(
        tv_setup=setup,
        brief=_bullish_meridix_brief(mark_price=3730.0),
        mark_price=3730.0,
    )
    assert res["confirmed"] is False
    assert res["status"] == "REJECTED_INVALIDATED_BY_PRICE"


def test_reject_when_meridix_risk_gate_blocks() -> None:
    item = _sample_xau_tv_item()
    setup = extract_tradingview_setup(item, mark_price=3784.0)

    for blocked in ("RISK_GATED_VOLATILITY", "WAIT_DEAD_VOL_COMPRESSION", "WAIT_AMT_WALL_VETO"):
        res = reanalyze_tradingview_setup_with_meridix(
            tv_setup=setup,
            brief=_bullish_meridix_brief(mark_price=3784.0, verdict=blocked),
            mark_price=3784.0,
        )
        assert res["confirmed"] is False
        assert res["status"] == "REJECTED_MERIDIX_RISK_GATE"


def test_reject_when_meridix_pillars_conflict_with_tv_idea() -> None:
    item = _sample_xau_tv_item()
    setup = extract_tradingview_setup(item, mark_price=3784.0)

    bearish_brief = {
        "verdict": "WAIT_HTF_V22_HARD_GATE",
        "trade_plan": {"side": "SELL", "stop_loss": 3860.0, "take_profit_225r": 3610.0},
        "factor_matrix": [
            {"factor": "SMC / ICT & V22 Cycle-Alpha", "agent": "AGT-04", "bias": "BEAR", "score": -14.0},
            {"factor": "AMT Value Area & TPO", "agent": "AGT-04", "bias": "BEAR", "score": -7.0},
            {"factor": "L2 Bookmap Liquidity Walls", "agent": "AGT-04", "bias": "BULL", "score": 3.0},
        ],
    }
    res = reanalyze_tradingview_setup_with_meridix(
        tv_setup=setup,
        brief=bearish_brief,
        mark_price=3784.0,
    )
    assert res["confirmed"] is False
    assert res["status"] == "WATCHING_PENDING_CONFIRMATION"


def test_quarantined_prompt_injection_is_ignored() -> None:
    item = _sample_xau_tv_item()
    item["injection_quarantined"] = True
    assert is_tradingview_item(item) is False


def test_bearish_btc_tv_idea_confirmed() -> None:
    item = {
        "cluster_id": "tvbtc999",
        "headline": "BTCUSDT Bearish Breakdown Setup below key resistance",
        "excerpt": "BINANCE:BTCUSDT bearish bias intact. Short setup near 67,500. Bears target 63,000. Invalid above 69,000.",
        "primary_source": "TradingView Ideas",
        "url": "https://www.tradingview.com/chart/BTCUSDT/xyz-btc-bearish/",
        "published_at_utc": _fresh_utc(),
        "affected_symbols": ["BTC"],
        "injection_quarantined": False,
    }
    setup = extract_tradingview_setup(item, mark_price=67400.0)
    assert setup["symbol"] == "BTC"
    assert setup["bias"] == "SELL"
    assert setup["tv_stop_loss"] == 69000.0
    assert setup["tv_take_profit"] == 63000.0

    brief = {
        "verdict": "WAIT_HTF_V22_HARD_GATE",
        "trade_plan": {"side": "SELL", "stop_loss": 69100.0, "take_profit_225r": 63575.0},
        "factor_matrix": [
            {"factor": "SMC / ICT & V22 Cycle-Alpha", "agent": "AGT-04", "bias": "BEAR", "score": -14.0},
            {"factor": "AMT Value Area & TPO", "agent": "AGT-04", "bias": "BEAR", "score": -9.0},
            {"factor": "Footprint CVD & Absorption", "agent": "AGT-04", "bias": "BEAR", "score": -6.0},
            {"factor": "5-Venue Options Gamma", "agent": "AGT-03", "bias": "BEAR", "score": -6.0},
        ],
    }
    res = reanalyze_tradingview_setup_with_meridix(tv_setup=setup, brief=brief, mark_price=67400.0)
    assert res["confirmed"] is True
    assert res["side"] == "SELL"
    assert res["conviction_tier"] == "HIGH"
    assert res["stop_loss"] == 69000.0
    assert res["take_profit"] == 63000.0


def test_reject_counter_trend_tv_idea_when_v22_htf_conflicts() -> None:
    item = _sample_xau_tv_item()
    setup = extract_tradingview_setup(item, mark_price=3784.0)
    res = reanalyze_tradingview_setup_with_meridix(
        tv_setup=setup,
        brief=_bullish_meridix_brief(mark_price=3784.0, v22_ready=True, htf_long=False),
        mark_price=3784.0,
    )
    assert res["confirmed"] is False
    assert res["status"] == "REJECTED_HTF_V22_CONFLICT"


def test_two_way_conditional_breakout_buy_above_sell_below() -> None:
    item = {
        "cluster_id": "096a406aa9bca9b2",
        "headline": "Gold Before FOMC: Buy Above 3,826, Sell Below 3,786",
        "excerpt": (
            "Gold has just pushed out of its three-day range to about 3,808, so here's my plan "
            "whichever way it lands: buy above 3,826, sell below 3,786."
        ),
        "primary_source": "TradingView Commodities",
        "url": "https://www.tradingview.com/chart/XAUUSD/TA4hXr90-Gold-Before-FOMC-Buy-Above-3-826-Sell-Below-3-786/",
        "published_at_utc": _fresh_utc(),
        "affected_symbols": ["PAXG"],
        "injection_quarantined": False,
    }

    # Price in the middle (3,789.90) -> BREAKOUT_WAIT, does not prematurely enter
    wait_setup = extract_tradingview_setup(item, mark_price=3789.90)
    assert wait_setup["symbol"] == "PAXG"
    assert wait_setup["buy_above"] == 3826.0
    assert wait_setup["sell_below"] == 3786.0
    assert wait_setup["bias"] == "BREAKOUT_WAIT"
    wait_res = reanalyze_tradingview_setup_with_meridix(
        tv_setup=wait_setup,
        brief=_bullish_meridix_brief(mark_price=3789.90),
        mark_price=3789.90,
    )
    assert wait_res["confirmed"] is False

    # Price breaks above 3,826 -> BUY bias + confirmed by bullish MERIDIX brief
    buy_setup = extract_tradingview_setup(item, mark_price=3828.0)
    assert buy_setup["bias"] == "BUY"
    assert buy_setup["tv_entry"] == 3826.0
    buy_res = reanalyze_tradingview_setup_with_meridix(
        tv_setup=buy_setup,
        brief=_bullish_meridix_brief(mark_price=3828.0),
        mark_price=3828.0,
    )
    assert buy_res["confirmed"] is True
    assert buy_res["side"] == "BUY"
