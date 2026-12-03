"""Unit tests for Supabase Free-Plan-Safe PostgREST adapter."""

from __future__ import annotations

import pytest

from src.meridix.supabase_store import SupabaseFreePlanClient


def test_keys_configured_without_url_gracefully_falls_back() -> None:
    client = SupabaseFreePlanClient(
        url="",
        publishable_key="sb_publishable_demo_public",
        secret_key="sb_secret_super_private_value",
    )
    assert client.is_ready is False
    assert client.select_cached("platform_controls") is None
    assert client.upsert("platform_controls", {"key": "k", "value_json": {}}) is False

    status = client.get_status()
    assert status["mode"] == "KEYS_CONFIGURED_WAITING_SUPABASE_URL"
    assert status["publishable_key_configured"] is True
    assert status["secret_key_configured"] is True
    assert status["url_configured"] is False
    # Secret key must NEVER leak into status payload
    assert "sb_secret_super_private_value" not in str(status)


def test_table_whitelist_blocks_high_frequency_market_tables() -> None:
    client = SupabaseFreePlanClient(
        url="https://demo.supabase.co",
        publishable_key="sb_publishable_demo",
        secret_key="sb_secret_demo",
    )
    with pytest.raises(ValueError, match="not allowed"):
        client.select_cached("ohlcv_1m_ticks")
    with pytest.raises(ValueError, match="not allowed"):
        client.upsert("raw_orderbook_ticks", {"price": 100.0})


def test_rate_limit_budget_enforces_per_minute_cap() -> None:
    client = SupabaseFreePlanClient(
        url="https://demo.supabase.co",
        publishable_key="sb_publishable_demo",
        secret_key="sb_secret_demo",
        max_req_per_min=3,
    )
    assert client._acquire_budget() is True
    assert client._acquire_budget() is True
    assert client._acquire_budget() is True
    # 4th request within 60s must be throttled
    assert client._acquire_budget() is False
    status = client.get_status()
    assert status["rate_limit"]["requests_last_60s"] == 3
    assert status["rate_limit"]["throttled_count"] == 1


def test_circuit_breaker_blocks_requests_until_cooldown() -> None:
    client = SupabaseFreePlanClient(
        url="https://demo.supabase.co",
        publishable_key="sb_publishable_demo",
        secret_key="sb_secret_demo",
        max_req_per_min=40,
    )
    client._trip_circuit(60.0, "HTTP 429 rate limited")
    assert client._acquire_budget() is False
    status = client.get_status()
    assert status["mode"] == "CIRCUIT_OPEN_LOCAL_FALLBACK"
    assert status["rate_limit"]["circuit_open"] is True
    assert status["last_error"] == "HTTP 429 rate limited"
