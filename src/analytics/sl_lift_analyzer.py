"""Closed-Loop SL Clustering & Statistical Feature Blame Attribution (`src/analytics/sl_lift_analyzer.py`).

Implements PRD v9 Section 4.2:
    SL_Lift(f) = P(SL | f) / P(SL_baseline)

Flags any feature condition `f` with `SL_Lift(f) >= 1.6` and `N >= 15` historical trades
as a `High-Risk Toxic Signature` for walk-forward validation before live filter promotion.
"""

from __future__ import annotations

from collections import defaultdict

from pydantic import BaseModel

from src.analytics.evidence_dossier import TradeEvidenceDossier


class ToxicSignature(BaseModel):
    feature_key: str
    feature_value: str
    sample_size: int
    sl_count: int
    conditional_sl_rate_pct: float
    baseline_sl_rate_pct: float
    sl_lift_ratio: float
    recommended_action: str


class SLLiftReport(BaseModel):
    total_trades: int
    total_sl: int
    baseline_sl_rate_pct: float
    bucket_distribution: dict[str, int]
    toxic_signatures: list[ToxicSignature]
    top_protective_signatures: list[ToxicSignature]


def analyze_sl_lift(
    dossiers: list[TradeEvidenceDossier],
    min_samples: int = 15,
    toxic_lift_threshold: float = 1.6,
) -> SLLiftReport:
    """Compute SL Lift Ratio across session, zone, ADX, candlestick, and MTF feature buckets."""
    closed = [d for d in dossiers if d.autopsy is not None]
    n = len(closed)
    if n == 0:
        return SLLiftReport(
            total_trades=0,
            total_sl=0,
            baseline_sl_rate_pct=0.0,
            bucket_distribution={},
            toxic_signatures=[],
            top_protective_signatures=[],
        )

    sl_flags = [1 if (d.autopsy is not None and d.autopsy.exit_reason == "SL" and d.autopsy.realized_r < -0.05) else 0 for d in closed]
    total_sl = sum(sl_flags)
    base_rate = total_sl / n

    bucket_dist: dict[str, int] = defaultdict(int)
    feature_stats: dict[tuple[str, str], list[int]] = defaultdict(list)

    for d, is_sl in zip(closed, sl_flags, strict=True):
        assert d.autopsy is not None
        bucket_dist[d.autopsy.failure_bucket] += 1
        ev = d.entry_evidence
        pairs = [
            ("session_utc", ev.session_utc),
            ("premium_discount_zone", ev.premium_discount_zone),
            ("adx_bucket", ev.adx_bucket),
            ("candlestick_trigger", ev.candlestick_trigger),
            ("side", d.side),
            ("mtf_1d", ev.mtf_alignment.get("1D", "NEUTRAL")),
            ("mtf_4h", ev.mtf_alignment.get("4H", "NEUTRAL")),
            ("zone_x_side", f"{ev.premium_discount_zone}_{d.side}"),
            ("session_x_adx", f"{ev.session_utc}_{ev.adx_bucket}"),
        ]
        for k, v in pairs:
            feature_stats[(k, v)].append(is_sl)

    toxic: list[ToxicSignature] = []
    protective: list[ToxicSignature] = []

    if base_rate > 1e-6:
        for (fk, fv), arr in feature_stats.items():
            cnt = len(arr)
            if cnt < min_samples:
                continue
            sl_c = sum(arr)
            cond_rate = sl_c / cnt
            lift = cond_rate / base_rate
            sig = ToxicSignature(
                feature_key=fk,
                feature_value=fv,
                sample_size=cnt,
                sl_count=sl_c,
                conditional_sl_rate_pct=round(cond_rate * 100.0, 2),
                baseline_sl_rate_pct=round(base_rate * 100.0, 2),
                sl_lift_ratio=round(lift, 3),
                recommended_action=(
                    f"Gate/block `{fk} == {fv}` (SL Lift {lift:.2f}x on N={cnt}) after OOS WFA check."
                    if lift >= toxic_lift_threshold
                    else f"High-conviction protective factor `{fk} == {fv}` (SL Lift {lift:.2f}x on N={cnt})."
                ),
            )
            if lift >= toxic_lift_threshold:
                toxic.append(sig)
            elif lift <= 0.72:
                protective.append(sig)

    toxic.sort(key=lambda s: s.sl_lift_ratio, reverse=True)
    protective.sort(key=lambda s: s.sl_lift_ratio)

    return SLLiftReport(
        total_trades=n,
        total_sl=total_sl,
        baseline_sl_rate_pct=round(base_rate * 100.0, 2),
        bucket_distribution=dict(bucket_dist),
        toxic_signatures=toxic[:10],
        top_protective_signatures=protective[:8],
    )
