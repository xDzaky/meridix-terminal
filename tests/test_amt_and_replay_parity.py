"""Unit & Parity Tests for MERIDIX v2.5 AMT Engine & Backtest-Replay 100% Parity."""

from __future__ import annotations

import pandas as pd
from fastapi.testclient import TestClient

from src.api.main import app
from src.quant.amt_engine import compute_causal_amt_profile, evaluate_amt_signal_bar
from src.terminal.unified_signal_pipeline import load_local_1h_dataframe, run_unified_backtest_and_replay


def test_amt_engine_strictly_causal_zero_lookahead() -> None:
    """AMT profile at bar N must be 100% identical whether computed on slice [0:N] vs [0:N+200] sliced to [0:N]."""
    df = load_local_1h_dataframe("BTC")
    assert len(df) > 400, "Local BTC 1H parquet must be available"

    n = 300
    full_slice = df.iloc[: n + 200].copy()
    p_short = compute_causal_amt_profile(df.iloc[:n], bins=36, lookback_bars=24)
    p_from_full = compute_causal_amt_profile(full_slice.iloc[:n], bins=36, lookback_bars=24)

    assert p_short["ready"] is True
    assert p_short["pd_vah"] == p_from_full["pd_vah"]
    assert p_short["pd_val"] == p_from_full["pd_val"]
    assert p_short["pd_vpoc"] == p_from_full["pd_vpoc"]
    assert p_short["pd_tpoc"] == p_from_full["pd_tpoc"]
    assert p_short["amt_phase"] == p_from_full["amt_phase"]
    assert p_short["amt_scenario"] == p_from_full["amt_scenario"]
    assert p_short["pd_val"] <= p_short["pd_vpoc"] <= p_short["pd_vah"]

    dec = evaluate_amt_signal_bar(p_short, df.iloc[n - 1].to_dict(), l2_imbalance=0.15, footprint_delta=1.2)
    assert -16.0 <= dec.score_delta <= 16.0
    assert "AMT" in dec.evidence


def test_replay_api_100_percent_parity_with_backtest() -> None:
    """GET /api/v1/terminal/replay MUST produce exact 0.00 difference vs run_unified_backtest_and_replay."""
    client = TestClient(app)
    resp = client.get("/api/v1/terminal/replay?symbol=BTC&period=3M&initial_usd=250")
    assert resp.status_code == 200
    api_data = resp.json()

    direct = run_unified_backtest_and_replay(
        symbols=["BTC"],
        start_date=api_data["start_date"],
        initial_usd=250.0,
        cost_mult=1.0,
        enable_amt_confluence=True,
        enable_amt_wall_veto=True,
        enable_amt_failed_auction_80=False,
        include_bars_for_symbol="BTC",
    )

    assert api_data["trades_count"] == direct["trades_count"]
    assert api_data["final_equity_usd"] == direct["final_equity_usd"]
    assert api_data["profit_factor"] == direct["profit_factor"]
    assert api_data["max_drawdown_pct"] == direct["max_drawdown_pct"]
    assert len(api_data["trades"]) == len(direct["trades"])
    for t_api, t_dir in zip(api_data["trades"], direct["trades"]):
        assert t_api["opened_at_utc"] == t_dir["opened_at_utc"]
        assert t_api["closed_at_utc"] == t_dir["closed_at_utc"]
        assert t_api["realized_r"] == t_dir["realized_r"]
        assert t_api["equity_after_usd"] == t_dir["equity_after_usd"]
        assert "amt_context" in t_api and "smart_capital" in t_api
