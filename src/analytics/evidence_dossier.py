"""Zero-Black-Box Trade Evidence Dossier & Automated Post-Trade Autopsy (`src/analytics/evidence_dossier.py`).

Implements PRD v9 Section 4.1:
- `EntryEvidence`: MTF alignment, SMC POI triggered, Volume/VSA signals, Candlestick trigger,
  Intermarket macro, Derivatives/Options positioning, News sentiment, Meta-Label win prob,
  SL rationale, TP rationale.
- `PostTradeAutopsy`: exit_reason, realized_r, mae_r, mfe_r, post_sl_mfe_12bars_r,
  failure_bucket, root_cause_summary, recommended_filter_action.
- `TradeEvidenceDossier`: immutable audit record attached to 100% of trades (zero black-box).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class EntryEvidence(BaseModel):
    mtf_alignment: dict[str, str]
    smc_poi_triggered: list[str]
    volume_vsa_signals: list[str]
    candlestick_trigger: str
    intermarket_macro: dict[str, float]
    derivatives_options: dict[str, float]
    news_sentiment_score: float = 0.0
    meta_label_prob_win: float = Field(..., ge=0.0, le=1.0)
    sl_rationale: str
    tp_rationale: dict[str, str]
    session_utc: str = "LONDON_NY"
    premium_discount_zone: str = "EQUILIBRIUM"
    adx_bucket: str = "TRENDING"


class PostTradeAutopsy(BaseModel):
    exit_reason: Literal["SL", "BEP", "TP1_TP2", "TP3_RUNNER", "TIME_STOP"]
    realized_r: float
    mae_r: float
    mfe_r: float
    post_sl_mfe_12bars_r: float
    failure_bucket: Literal[
        "WIN_OR_BEP",
        "SL_WICK_STOPHUNT",
        "SL_PROFIT_GIVEBACK",
        "SL_ADVERSE_REGIME",
        "SL_CROWDED_DERIVATIVES",
        "SL_SPREAD_OR_NEWS",
    ]
    root_cause_summary: str
    recommended_filter_action: str


class TradeEvidenceDossier(BaseModel):
    trade_id: int
    asset: Literal["XAU/USD", "BTC/USDT"]
    strategy_mode: Literal["BALANCED_V8", "SNIPER_A_PLUS"]
    opened_at_utc: datetime
    closed_at_utc: datetime | None = None
    side: Literal["LONG", "SHORT"]
    entry_price: float = 0.0
    stop_loss: float = 0.0
    entry_evidence: EntryEvidence
    autopsy: PostTradeAutopsy | None = None


def build_post_trade_autopsy(
    exit_reason: Literal["SL", "BEP", "TP1_TP2", "TP3_RUNNER", "TIME_STOP"],
    realized_r: float,
    mae_r: float,
    mfe_r: float,
    post_sl_mfe_12bars_r: float,
    entry_evidence: EntryEvidence,
) -> PostTradeAutopsy:
    """Classify closed trade into deterministic failure bucket & data-backed recommendation."""
    if exit_reason != "SL" or realized_r >= -0.05:
        return PostTradeAutopsy(
            exit_reason=exit_reason,
            realized_r=round(realized_r, 3),
            mae_r=round(mae_r, 3),
            mfe_r=round(mfe_r, 3),
            post_sl_mfe_12bars_r=round(post_sl_mfe_12bars_r, 3),
            failure_bucket="WIN_OR_BEP",
            root_cause_summary=(
                f"Trade closed {exit_reason} at {realized_r:+.2f}R (MFE {mfe_r:+.2f}R, MAE {mae_r:.2f}R) "
                f"aligned with {', '.join(entry_evidence.smc_poi_triggered[:3]) or 'MTF_TREND'}."
            ),
            recommended_filter_action="NONE — maintain confluence profile.",
        )

    # SL Diagnosis
    funding_z = abs(entry_evidence.derivatives_options.get("funding_z", 0.0))
    spread_bps = entry_evidence.derivatives_options.get("spread_bps", 0.0)

    if post_sl_mfe_12bars_r >= 1.25:
        bucket: Literal[
            "WIN_OR_BEP",
            "SL_WICK_STOPHUNT",
            "SL_PROFIT_GIVEBACK",
            "SL_ADVERSE_REGIME",
            "SL_CROWDED_DERIVATIVES",
            "SL_SPREAD_OR_NEWS",
        ] = "SL_WICK_STOPHUNT"
        summary = (
            f"Stop-loss swept before price rallied +{post_sl_mfe_12bars_r:.2f}R within 12 bars "
            f"(MAE {mae_r:.2f}R). Liquidity stop-hunt below structural SL."
        )
        action = "Anchor SL beyond OB/SSL sweep wick + 0.35*ATR or allow Second-Chance Sweep recovery."
    elif mfe_r >= 0.75:
        bucket = "SL_PROFIT_GIVEBACK"
        summary = (
            f"Trade reached +{mfe_r:.2f}R unrealized profit before reversing into full SL ({realized_r:+.2f}R)."
        )
        action = "Arm early partial TP1 (+0.90R) + True BEP in SNIPER_A_PLUS mode to lock gains."
    elif funding_z >= 1.8:
        bucket = "SL_CROWDED_DERIVATIVES"
        summary = f"Crowded derivatives positioning (funding_z={funding_z:.2f}) triggered squeeze against entry."
        action = "Block entry when |funding_z| >= 1.8 or taker_ratio contradicts trade side."
    elif spread_bps >= 6.0:
        bucket = "SL_SPREAD_OR_NEWS"
        summary = f"Wide spread / rollover friction ({spread_bps:.1f} bps) degraded entry and SL execution."
        action = "Enforce session rollover & high-impact macro news blackout gate."
    else:
        bucket = "SL_ADVERSE_REGIME"
        summary = (
            f"Immediate adverse move (MFE {mfe_r:+.2f}R, post-SL MFE {post_sl_mfe_12bars_r:+.2f}R) "
            f"in {entry_evidence.session_utc} / {entry_evidence.premium_discount_zone}."
        )
        action = (
            f"Audit SL Lift for ({entry_evidence.session_utc}, {entry_evidence.premium_discount_zone}, "
            f"{entry_evidence.adx_bucket}); tighten HTF alignment."
        )

    return PostTradeAutopsy(
        exit_reason="SL",
        realized_r=round(realized_r, 3),
        mae_r=round(mae_r, 3),
        mfe_r=round(mfe_r, 3),
        post_sl_mfe_12bars_r=round(post_sl_mfe_12bars_r, 3),
        failure_bucket=bucket,
        root_cause_summary=summary,
        recommended_filter_action=action,
    )
