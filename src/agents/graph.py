"""Multi-Agent Bull/Bear Debate & Qualitative Synthesis Orchestrator (`src/agents/graph.py`).

Implements PRD Section 7.4 Multi-Agent Synthesis Protocol:
- Agents NEVER calculate indicators manually; they receive verified JSON payloads.
- Triggered ONLY when |S_total| >= 35 or regime shift (SuperTrend flip / volatility > 2 sigma).
- Output adheres strictly to `AgentSynthesis` with `confidence_adjustment` bounded to [-10, +10].
- Can adjust composite score by at most +-10 points, and NEVER bypasses `BLACKOUT_MODE` or `HTF Hard Gate`.
"""

from __future__ import annotations

from typing import Any

import httpx
import numpy as np
import orjson

from src.agents.prompts import QUANT_DEBATE_JUDGE_PROMPT
from src.core.schemas import (
    AgentSynthesis,
    AssetSymbol,
    CompositeSignal,
    ScoredNewsItem,
)
from src.quant.signal_scorer import TechnicalDiagnostics, classify_signal_direction


class MultiAgentSynthesizer:
    """TradingAgents-style Macro + Flow + Bull/Bear Judge orchestrator."""

    GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str = "", model: str = "gemini-2.5-pro") -> None:
        self._api_key = api_key
        self._model = model

    def should_trigger(self, signal: CompositeSignal, diag: TechnicalDiagnostics) -> bool:
        """PRD Section 7.4 trigger condition."""
        return bool(
            abs(signal.composite_score) >= 35.0
            or diag.supertrend_flipped
            or diag.volatility_spike_2sigma
        )

    async def synthesize_and_apply(
        self,
        *,
        signal: CompositeSignal,
        diag: TechnicalDiagnostics,
        macro_context: dict[str, Any],
        top_headlines: list[ScoredNewsItem],
        force_manual: bool = False,
    ) -> CompositeSignal:
        if not force_manual and not self.should_trigger(signal, diag):
            return signal

        verified_bundle = {
            "asset": signal.asset.value,
            "timeframe": signal.timeframe,
            "composite_score": signal.composite_score,
            "htf_bias": signal.htf_bias,
            "session": signal.session_tag,
            "feed_health": signal.feed_health.value,
            "factors": signal.factors.model_dump(),
            "smc": signal.smc.model_dump() if signal.smc else None,
            "supertrend_level": round(diag.supertrend_level, 2),
            "supertrend_flipped": diag.supertrend_flipped,
            "volatility_spike_2sigma": diag.volatility_spike_2sigma,
            "macro_context": macro_context,
            "top_headlines": [
                {
                    "source": h.source,
                    "headline": h.headline,
                    "sentiment_score": h.sentiment_score,
                }
                for h in top_headlines[:10]
            ],
        }

        synthesis = await self._call_llm_or_deterministic_debate(
            signal=signal, diag=diag, verified_bundle=verified_bundle
        )

        # Clamp adjustment strictly to [-10, +10] and re-evaluate WITHOUT bypassing hard gates!
        clamped_adj = float(np.clip(synthesis.confidence_adjustment, -10.0, 10.0))
        synthesis = synthesis.model_copy(update={"confidence_adjustment": round(clamped_adj, 2)})

        adjusted_score = round(
            float(np.clip(signal.composite_score + synthesis.confidence_adjustment, -100.0, 100.0)),
            2,
        )
        gated_direction = classify_signal_direction(
            composite_score=adjusted_score,
            b_htf=signal.htf_bias,
            blackout_active=signal.blackout_active or (not signal.execution_allowed),
        )

        return signal.model_copy(
            update={
                "composite_score": adjusted_score,
                "direction": gated_direction,
                "agent_synthesis": synthesis,
            }
        )

    async def _call_llm_or_deterministic_debate(
        self,
        *,
        signal: CompositeSignal,
        diag: TechnicalDiagnostics,
        verified_bundle: dict[str, Any],
    ) -> AgentSynthesis:
        if self._api_key:
            url = self.GEMINI_ENDPOINT.format(model=self._model)
            body = {
                "systemInstruction": {"parts": [{"text": QUANT_DEBATE_JUDGE_PROMPT}]},
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": orjson.dumps(verified_bundle).decode("utf-8")}],
                    }
                ],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                },
            }
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(url, params={"key": self._api_key}, json=body)
                    resp.raise_for_status()
                    candidates = resp.json().get("candidates", [])
                    if candidates:
                        raw_txt = candidates[0]["content"]["parts"][0]["text"]
                        parsed = orjson.loads(raw_txt)
                        return AgentSynthesis.model_validate(parsed)
            except Exception:
                pass

        return self._deterministic_multi_agent_debate(
            signal=signal, diag=diag, verified_bundle=verified_bundle
        )

    def _deterministic_multi_agent_debate(
        self,
        *,
        signal: CompositeSignal,
        diag: TechnicalDiagnostics,
        verified_bundle: dict[str, Any],
    ) -> AgentSynthesis:
        f = signal.factors
        mc = verified_bundle.get("macro_context", {})
        bull_points: list[str] = []
        bear_points: list[str] = []

        if signal.asset == AssetSymbol.XAUUSD:
            ry = mc.get("real_yield_10y", 1.85)
            dxy = mc.get("dxy_broad_index", 122.0)
            cot_pct = mc.get("cftc_gold_percentile_52w", 0.65)
            if f.trend_score >= 0:
                bull_points.append(
                    f"HTF EMA alignment ({signal.htf_bias:+.2f}) & 4H SuperTrend ({diag.supertrend_level:.2f}) confirm structural bullion uptrend."
                )
            else:
                bear_points.append(
                    f"Higher-timeframe trend bias ({signal.htf_bias:+.2f}) remains defensive below key moving averages."
                )

            if f.fundamental_score >= 0:
                bull_points.append(
                    f"Macro tailwind: 10Y TIPS real yield at {ry:.2f}% with Broad USD at {dxy:.1f} supports non-yielding gold allocation."
                )
            else:
                bear_points.append(
                    f"Macro headwind: firm real yield ({ry:.2f}%) and USD resilience ({dxy:.1f}) cap upside valuation."
                )

            if f.orderflow_score >= 0:
                bull_points.append(
                    f"Session VWAP & OBV flow ({f.orderflow_score:+.2f}) show institutional absorption during {signal.session_tag}."
                )
            else:
                bear_points.append(
                    f"Intraday order flow ({f.orderflow_score:+.2f}) trades beneath session VWAP value area."
                )

            bear_points.append(
                f"CFTC Managed Money 52w percentile at {cot_pct * 100:.0f}% warrants stop discipline if {diag.supertrend_level:.2f} fails."
            )
            if len(bull_points) < 2:
                bull_points.append(
                    f"Kronos 12-bar K-line model ({f.kronos_score:+.2f}) & FinBERT news flow ({f.news_score:+.2f}) stabilize near-term skew."
                )

            regime_summary = (
                f"Bullion trades in {signal.session_tag} with 10Y Real Yield at {ry:.2f}% and "
                f"52w COT positioning at {cot_pct * 100:.0f}th percentile."
            )
        else:
            etf_flow = mc.get("btc_etf_5d_netflow_musd", 500.0)
            mvrv = mc.get("btc_mvrv_zscore", 2.1)
            fr_z = mc.get("btc_funding_zscore_30d", 0.2)
            if f.trend_score >= 0:
                bull_points.append(
                    f"Multi-timeframe BTC trend ({f.trend_score:+.2f}) holds above 4H SuperTrend support at ${diag.supertrend_level:,.2f}."
                )
            else:
                bear_points.append(
                    f"BTC HTF structure ({signal.htf_bias:+.2f}) & 4H SuperTrend (${diag.supertrend_level:,.2f}) signal distribution pressure."
                )

            if f.fundamental_score >= 0:
                bull_points.append(
                    f"Spot BTC ETF 5d netflows (${etf_flow:,.0f}M) & MVRV Z-score ({mvrv:.2f}) reflect healthy institutional accumulation."
                )
            else:
                bear_points.append(
                    f"On-chain/ETF flow score ({f.fundamental_score:+.2f}, MVRV {mvrv:.2f}) shows slowing marginal demand."
                )

            if f.orderflow_score >= 0:
                bull_points.append(
                    f"Taker CVD & OI regime ({f.orderflow_score:+.2f}) confirm spot-led buying with uncrowded funding (z={fr_z:+.2f})."
                )
            else:
                bear_points.append(
                    f"Derivatives flow ({f.orderflow_score:+.2f}, funding z={fr_z:+.2f}) warns of perp leverage imbalance."
                )

            bear_points.append(
                f"High-beta crypto wick volatility requires strict invalidation at ${diag.supertrend_level:,.2f}."
            )
            if len(bull_points) < 2:
                bull_points.append(
                    f"Kronos K-line forecast ({f.kronos_score:+.2f}) & crypto news sentiment ({f.news_score:+.2f}) cushion downside."
                )

            regime_summary = (
                f"BTC derivatives show 30d funding Z-score {fr_z:+.2f} alongside ${etf_flow:,.0f}M "
                f"5-day ETF netflow and MVRV Z-score {mvrv:.2f}."
            )

        # Qualitative alignment check: boost slightly when trend, flow, and fundamental agree; penalize divergence
        core_signs = [np.sign(f.trend_score), np.sign(f.fundamental_score), np.sign(f.orderflow_score)]
        if all(s > 0 for s in core_signs):
            conf_adj = 3.5
        elif all(s < 0 for s in core_signs):
            conf_adj = -3.5
        elif np.sign(f.trend_score) != np.sign(f.orderflow_score) and f.orderflow_score != 0:
            # Qualitative divergence between HTF trend and intraday orderflow -> dampen conviction toward 0
            conf_adj = -4.0 if signal.composite_score > 0 else 4.0
        else:
            conf_adj = 0.0

        if diag.volatility_spike_2sigma:
            bear_points.append("Bollinger bandwidth > 2-sigma volatility expansion detected; reduce chase risk.")

        invalidation = (
            signal.risk_plan.stop_loss
            if signal.risk_plan is not None
            else round(diag.supertrend_level, 2)
        )

        return AgentSynthesis(
            bull_thesis=bull_points[:4],
            bear_thesis=bear_points[:4],
            key_invalidation_level=invalidation,
            macro_regime_summary=regime_summary,
            confidence_adjustment=conf_adj,
        )
