"""V9 Integrity Audit, Worst-Case Intrabar Fill, Evidence Dossier & Public Collectors Tests."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd

from src.analytics.evidence_dossier import EntryEvidence, TradeEvidenceDossier, build_post_trade_autopsy
from src.analytics.sl_lift_analyzer import analyze_sl_lift
from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe, run_v9_simulation
from src.core.schemas import AssetSymbol
from src.ingestion.public_collectors.binance_positioning import compute_positioning_signal
from src.ingestion.public_collectors.deribit_options import parse_deribit_option_summaries


def test_pure_real_1h_btc_coverage_zero_interpolation() -> None:
    """BTC/USDT 2020-2026 must load directly from pure real 1H Binance Vision klines."""
    df, src, pure_1h = _load_pure_real_1h_dataframe(AssetSymbol.BTCUSDT, "2020-01-01", "2026-10-31")
    assert pure_1h is True
    assert src == "pure_real_1h_direct"
    assert len(df) >= 55_000


def test_pure_real_1h_xau_2025_2026_coverage() -> None:
    """XAU/USD 2025-2026 must load directly from pure real 1H candles."""
    df, src, pure_1h = _load_pure_real_1h_dataframe(AssetSymbol.XAUUSD, "2025-01-01", "2026-11-30")
    assert pure_1h is True
    assert src == "pure_real_1h_direct"
    assert len(df) >= 10_000


def test_evidence_dossier_and_sl_lift_toxic_signature_math() -> None:
    """SL Lift Ratio must flag feature with SL_Lift >= 1.6 on N >= 15 trades."""
    base_ev_good = EntryEvidence(
        mtf_alignment={"1D": "BULL", "4H": "BULL", "1H": "BULL"},
        smc_poi_triggered=["BULLISH_OB"],
        volume_vsa_signals=["VSA_STOPPING_VOLUME"],
        candlestick_trigger="PIN_BAR",
        intermarket_macro={"macro_pit_score": 0.4},
        derivatives_options={"spread_bps": 2.5},
        meta_label_prob_win=0.75,
        sl_rationale="Below OB",
        tp_rationale={"TP1": "1.2R"},
        session_utc="LONDON_NY_OVERLAP",
        premium_discount_zone="DISCOUNT",
        adx_bucket="STRONG_TREND",
    )
    base_ev_toxic = base_ev_good.model_copy(
        update={"session_utc": "ASIA_OFFPEAK", "premium_discount_zone": "DEEP_PREMIUM_OTE"}
    )

    dossiers: list[TradeEvidenceDossier] = []
    tid = 0
    # 40 trades in LONDON_NY_OVERLAP: only 6 SL (15% SL rate)
    for k in range(40):
        tid += 1
        is_sl = k < 6
        aut = build_post_trade_autopsy(
            exit_reason="SL" if is_sl else "TP1_TP2",
            realized_r=-1.0 if is_sl else 1.5,
            mae_r=1.0 if is_sl else 0.3,
            mfe_r=0.2 if is_sl else 2.1,
            post_sl_mfe_12bars_r=1.8 if is_sl else 0.0,
            entry_evidence=base_ev_good,
        )
        dossiers.append(
            TradeEvidenceDossier(
                trade_id=tid,
                asset="XAU/USD",
                strategy_mode="SNIPER_A_PLUS",
                opened_at_utc=datetime.now(UTC),
                closed_at_utc=datetime.now(UTC),
                side="LONG",
                entry_evidence=base_ev_good,
                autopsy=aut,
            )
        )
    # 20 trades in ASIA_OFFPEAK: 14 SL (70% SL rate vs baseline 20/60 = 33.3% -> Lift = 2.10x >= 1.6!)
    for k in range(20):
        tid += 1
        is_sl = k < 14
        aut = build_post_trade_autopsy(
            exit_reason="SL" if is_sl else "BEP",
            realized_r=-1.0 if is_sl else 0.2,
            mae_r=1.0 if is_sl else 0.4,
            mfe_r=0.1 if is_sl else 1.0,
            post_sl_mfe_12bars_r=0.2,
            entry_evidence=base_ev_toxic,
        )
        dossiers.append(
            TradeEvidenceDossier(
                trade_id=tid,
                asset="XAU/USD",
                strategy_mode="SNIPER_A_PLUS",
                opened_at_utc=datetime.now(UTC),
                closed_at_utc=datetime.now(UTC),
                side="LONG",
                entry_evidence=base_ev_toxic,
                autopsy=aut,
            )
        )

    rep = analyze_sl_lift(dossiers, min_samples=15, toxic_lift_threshold=1.6)
    assert rep.total_trades == 60
    assert rep.total_sl == 20
    assert any(s.feature_key == "session_utc" and s.feature_value == "ASIA_OFFPEAK" and s.sl_lift_ratio >= 2.0 for s in rep.toxic_signatures)
    assert any(s.feature_key == "session_utc" and s.feature_value == "LONDON_NY_OVERLAP" for s in rep.top_protective_signatures)


def test_public_collectors_parsers() -> None:
    """Positioning divergence and Deribit options parsers must produce bounded institutional metrics."""
    pos = compute_positioning_signal(top_ls=1.45, global_ls=0.92, taker_ratio=1.12, oi_usd=4_200_000_000.0, source="unit_test")
    assert pos.positioning_bias == "BULLISH"
    assert pos.confluence_bonus_pts == 15.0

    opt = parse_deribit_option_summaries(
        [
            {"instrument_name": "BTC-27DEC26-90000-P", "open_interest": 1200.0, "mark_iv": 62.0},
            {"instrument_name": "BTC-27DEC26-100000-C", "open_interest": 2400.0, "mark_iv": 58.0},
            {"instrument_name": "BTC-27DEC26-110000-C", "open_interest": 1500.0, "mark_iv": 60.0},
        ],
        source="unit_test",
    )
    assert opt.call_wall_strike == 100000.0
    assert opt.put_wall_strike == 90000.0
    assert opt.iv_regime == "ELEVATED"


def test_v9_zero_black_box_every_trade_has_evidence_dossier() -> None:
    """Every single trade executed in V9 must emit a complete TradeEvidenceDossier."""
    df, src, pure_1h = _load_pure_real_1h_dataframe(AssetSymbol.XAUUSD, "2025-01-01", "2026-11-30")
    macro = np.zeros(len(df), dtype=np.float64)
    start_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp("2025-01-01", tz="UTC"))))
    m = run_v9_simulation(
        df, AssetSymbol.XAUUSD, start_idx, macro,
        strategy_mode="BALANCED_V8", data_source=src, pure_real_1h=pure_1h,
    )
    assert m.total_trades > 20
    assert len(m.evidence_dossiers) == m.total_trades
    assert all(d.autopsy is not None for d in m.evidence_dossiers)
    assert m.sl_lift_report is not None
