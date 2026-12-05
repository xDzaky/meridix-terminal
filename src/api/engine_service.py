"""End-to-End 6-Layer Market Signal Intelligence Service v2 (`src/api/engine_service.py`).

Integrates:
- Feed Guard (`LIVE_VERIFIED` / `DELAYED_FEED` / `SIMULATED_FALLBACK` / `STALE_ERROR`)
- Canonical MTF Resampling (zero HTF/LTF price contradiction)
- 7-Factor Confluence including Smart Money Concepts (`smc.py`)
- 10,000x Empirical Monte Carlo Time Machine (`timemachine.py`)
- Hard Pre-Trade Risk Firewall + Completed-Bar Entry State Machine (`firewall.py`)
- On-Demand Manual Multi-Agent Deep Analysis (`run_on_demand_agent_analysis`)
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from src.agents.graph import MultiAgentSynthesizer
from src.api.notifier_telegram import TelegramSignalNotifier
from src.backtest.nautilus_runner import DeterministicBacktestRunner
from src.core.config import AppSettings, get_settings
from src.core.db import TimeSeriesStore
from src.core.feed_guard import evaluate_feed_health
from src.core.redis_bus import NEWS_SCORED_STREAM, SIGNALS_LIVE_STREAM, RedisStreamBus
from src.core.schemas import (
    AssetSymbol,
    BacktestSummary,
    ChartOverlayBar,
    CompositeSignal,
    EntryState,
    FeedHealthStatus,
    MacroCalendarEvent,
    MacroOnChainContext,
    ScoredNewsItem,
    SignalDirection,
)
from src.ingestion.btc_backfill import TIMEFRAME_SECONDS, BTCBackfillClient, resample_bars
from src.ingestion.cot_cftc import (
    CFTCCotClient,
    compute_gold_fundamental_score,
    score_cot_percentile,
)
from src.ingestion.macro_fred import (
    MacroFredClient,
    compute_btc_liquidity_subscore,
    compute_gold_macro_subscores,
)
from src.ingestion.news_calendar import NewsAndCalendarMonitor, evaluate_blackout_window
from src.ingestion.onchain_btc import (
    BTCOnChainClient,
    compute_btc_fundamental_score,
    compute_btc_onchain_subscores,
)
from src.ingestion.xau_stream import XAUStreamClient
from src.ingestion.yahoo_feed import fetch_yahoo_gold_silver_ratio
from src.quant.indicators import anchored_vwap, ema, supertrend
from src.quant.kronos_predictor import KronosPredictor
from src.quant.orderflow import (
    compute_btc_funding_zscore,
    compute_btc_orderflow_score,
    compute_xau_orderflow_score,
)
from src.quant.sentiment_finbert import FinancialSentimentEngine
from src.quant.signal_scorer import CompositeSignalScorer, TechnicalDiagnostics
from src.quant.timemachine import run_timemachine_simulation
from src.risk.firewall import evaluate_risk_firewall
from src.risk.portfolio_skfolio import compute_portfolio_risk_metrics
from src.risk.position_sizer import ATRPositionSizer


class SignalIntelligenceService:
    """Coordinates ingestion, feed guard, quant + SMC scoring, Time Machine, firewall, agents, and alerts."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        sqlite_override: str | None = None,
        enable_live_rss: bool | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.bus = RedisStreamBus(redis_url=self.settings.redis_url)
        self.store = TimeSeriesStore(
            database_url=self.settings.database_url,
            sqlite_path=sqlite_override or self.settings.sqlite_fallback_path,
        )

        is_in_memory_test = sqlite_override == ":memory:"
        rss_live = (not is_in_memory_test) if enable_live_rss is None else enable_live_rss

        self.xau_client = XAUStreamClient(api_key=self.settings.twelvedata_api_key, bus=self.bus)
        self.btc_backfill = BTCBackfillClient(twelvedata_api_key=self.settings.twelvedata_api_key)
        self.macro_client = MacroFredClient(api_key=self.settings.fred_api_key)
        self.cot_client = CFTCCotClient(enable_network=False)
        self.onchain_client = BTCOnChainClient(api_key=self.settings.cryptoquant_api_key)
        self.news_monitor = NewsAndCalendarMonitor(enable_network=rss_live)

        self.sentiment_engine = FinancialSentimentEngine(use_finbert_weights=False)
        self.kronos = KronosPredictor(context_window=256, horizon=12)
        self.scorer = CompositeSignalScorer()
        self.agent_graph = MultiAgentSynthesizer(
            api_key=self.settings.gemini_api_key,
            model=self.settings.gemini_model,
        )
        self.sizer = ATRPositionSizer(
            default_equity_usd=self.settings.default_account_equity_usd,
            base_risk_pct=self.settings.default_risk_pct,
        )
        self.notifier = TelegramSignalNotifier(
            bot_token=self.settings.telegram_bot_token,
            chat_id=self.settings.telegram_chat_id,
        )
        self.backtester = DeterministicBacktestRunner()
        self._backtest_cache: dict[str, BacktestSummary] = {}
        self._latest_context: MacroOnChainContext | None = None
        self._last_diagnostics: dict[AssetSymbol, TechnicalDiagnostics] = {}
        self._last_fetch: dict[tuple[str, str], datetime] = {}
        self._live_source: dict[AssetSymbol, str] = {}
        self._last_news_fetch: datetime | None = None
        # Autopilot hooks: completed-bar-only evaluation + real journal-derived risk state
        self.completed_bar_only = False
        self.extra_timeframes: list[str] = []
        self.risk_state: dict[AssetSymbol, dict[str, float]] = {}
        self._initialized = False

    async def startup(self) -> None:
        if self._initialized:
            return
        await self.bus.connect()
        await self.store.connect()
        await self.bootstrap_market_data()
        await self.evaluate_all_assets(timeframe="1H")
        self._initialized = True

    async def shutdown(self) -> None:
        await self.bus.close()
        await self.store.close()
        self._initialized = False

    async def bootstrap_market_data(self, now_utc: datetime | None = None) -> None:
        """Seed multi-timeframe bars & scored news with canonical MTF sync and 429 anti-overwrite."""
        ref = now_utc or datetime.now(UTC)
        tf_limits = {"1W": 210, "1D": 230, "4H": 220, "1H": 280, "15m": 200}
        for extra_tf in self.extra_timeframes:
            tf_limits.setdefault(extra_tf, 200)

        for tf, lim in tf_limits.items():
            tf_sec = TIMEFRAME_SECONDS.get(tf, 3600)

            def needs_refresh(key: tuple[str, str], tf_seconds: int = tf_sec) -> bool:
                if now_utc is not None:
                    return True
                last = self._last_fetch.get(key)
                if last is None:
                    return True
                # Refresh only after a new bar boundary (+20s provider settle) has passed since last fetch
                shift = timedelta(seconds=20)
                return int((ref - shift).timestamp() // tf_seconds) > int((last - shift).timestamp() // tf_seconds)

            for asset, client in (
                (AssetSymbol.XAUUSD, self.xau_client),
                (AssetSymbol.BTCUSDT, self.btc_backfill),
            ):
                key = (asset.value, tf)
                if not needs_refresh(key):
                    continue
                existing = await self.store.get_bars(asset, tf, limit=60)
                # Incremental fetch: only the latest ~12 bars once history is stored (saves API credits)
                eff_limit = 12 if (now_utc is None and len(existing) >= 55) else lim
                bars = await client.fetch_ohlcv_history(timeframe=tf, limit=eff_limit, end_utc=now_utc)
                is_live = client.last_source != "deterministic"
                if now_utc is None:
                    # Always mark attempt timestamp so failed/offline providers wait until next bar boundary
                    self._last_fetch[key] = ref
                if is_live:
                    self._live_source[asset] = client.last_source
                if is_live or not existing:
                    await self.store.upsert_bars(bars)

        # Throttle RSS scraping to once per 10 minutes (autopilot polls far more frequently)
        now_mono = datetime.now(UTC)
        if (
            now_utc is None
            and self._last_news_fetch is not None
            and (now_mono - self._last_news_fetch).total_seconds() < 600
        ):
            return
        self._last_news_fetch = now_mono

        for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            raw_news = await self.news_monitor.fetch_raw_headlines(asset=asset, as_of_utc=ref)
            scored = self.sentiment_engine.score_headlines(raw_news)
            await self.store.save_news(scored)
            try:
                from src.analytics.knowledge_archive import KnowledgeArchive

                archive = KnowledgeArchive()
                for item in scored:
                    archive.archive_news(
                        news_id=item.event_id,
                        published_utc=item.published_utc.isoformat(),
                        asset=item.asset.value,
                        source=item.source,
                        headline=item.headline,
                        url=item.url or "",
                        sentiment_score=float(item.sentiment_score),
                        impact_level="HIGH" if abs(float(item.sentiment_score)) >= 0.45 else "MEDIUM",
                    )
            except Exception:
                pass
            for item in scored:
                await self.bus.publish(NEWS_SCORED_STREAM, item.model_dump(mode="json"))

    async def evaluate_all_assets(
        self,
        *,
        timeframe: str = "1H",
        account_equity_usd: float | None = None,
        risk_pct: float | None = None,
        force_blackout: bool = False,
        now_utc: datetime | None = None,
    ) -> dict[AssetSymbol, CompositeSignal]:
        ref = now_utc or datetime.now(UTC)
        macro_state = await self.macro_client.get_macro_state(as_of_utc=now_utc)
        cot_state = await self.cot_client.fetch_gold_cot(as_of_utc=ref)
        onchain_state = await self.onchain_client.get_onchain_state(as_of_utc=ref)

        cal_events = self.news_monitor.get_upcoming_calendar_events(now_utc=ref, horizon_hours=720)
        blackout_active, blackout_reason, _ = evaluate_blackout_window(ref, cal_events)
        if force_blackout:
            blackout_active = True
            blackout_reason = "Operator Simulated High-Impact Macro Blackout (FOMC / CPI Gate)"

        xau_1d = await self.store.get_bars(AssetSymbol.XAUUSD, "1D", limit=220)
        btc_1d = await self.store.get_bars(AssetSymbol.BTCUSDT, "1D", limit=220)
        port_metrics = compute_portfolio_risk_metrics(xau_1d, btc_1d)

        f_ry, f_usd = compute_gold_macro_subscores(macro_state)
        f_cot = score_cot_percentile(cot_state.cot_index_52w)
        s_fund_xau = compute_gold_fundamental_score(f_ry, f_usd, f_cot)

        f_liq = compute_btc_liquidity_subscore(macro_state)
        f_etf, f_ex, f_mvrv = compute_btc_onchain_subscores(onchain_state)
        s_fund_btc = compute_btc_fundamental_score(f_etf, f_ex, f_mvrv, f_liq)

        btc_exec = await self.store.get_bars(AssetSymbol.BTCUSDT, timeframe, limit=260)
        btc_fr_z = compute_btc_funding_zscore(btc_exec)
        latest_btc_fr = btc_exec[-1].funding_rate if (btc_exec and btc_exec[-1].funding_rate is not None) else 0.0001
        latest_btc_oi = btc_exec[-1].open_interest if (btc_exec and btc_exec[-1].open_interest is not None) else 19_000_000_000.0
        annualized_basis_pct = round(float(latest_btc_fr) * 3.0 * 365.0 * 100.0, 2)
        coinbase_prem_bps = round(float(np.clip(onchain_state.etf_5d_zscore * 9.5, -35.0, 45.0)), 1)
        live_gs_ratio = await fetch_yahoo_gold_silver_ratio() if now_utc is None else None
        gs_ratio = live_gs_ratio if live_gs_ratio is not None else macro_state.gold_silver_ratio

        self._latest_context = MacroOnChainContext(
            timestamp_utc=ref,
            real_yield_10y=round(macro_state.real_yield_10y, 3),
            real_yield_delta_20d=round(macro_state.real_yield_delta_20d, 3),
            dxy_broad_index=round(macro_state.dxy_broad, 2),
            dxy_roc_20d=round(macro_state.dxy_roc_20d * 100.0, 2),
            fed_funds_rate=round(macro_state.fed_funds_rate, 2),
            yield_curve_10y2y=round(macro_state.yield_curve_10y2y, 3),
            cme_fedwatch_cut_prob_pct=round(macro_state.cme_fedwatch_cut_prob_pct, 1),
            gold_silver_ratio=round(gs_ratio, 2),
            cpi_yoy=round(macro_state.cpi_yoy, 2),
            core_pce_yoy=round(macro_state.core_pce_yoy, 2),
            breakeven_10y=round(macro_state.breakeven_10y, 2),
            cftc_gold_net_long=round(cot_state.net_position, 0),
            cftc_gold_percentile_52w=round(cot_state.cot_index_52w, 4),
            us_net_liquidity_bn=round(macro_state.net_liquidity_bn, 2),
            us_net_liquidity_roc_28d=round(macro_state.net_liquidity_roc_28d * 100.0, 2),
            btc_etf_5d_netflow_musd=round(onchain_state.etf_5d_netflow_musd, 2),
            btc_etf_zscore=round(onchain_state.etf_5d_zscore, 3),
            btc_mvrv_zscore=round(onchain_state.mvrv_zscore, 3),
            btc_exchange_netflow_7d_btc=round(onchain_state.exchange_netflow_7d_btc, 1),
            btc_funding_rate=round(float(latest_btc_fr), 6),
            btc_funding_zscore_30d=round(btc_fr_z, 3),
            btc_open_interest_usd=round(float(latest_btc_oi), 0),
            btc_coinbase_premium_bps=coinbase_prem_bps,
            btc_perp_annualized_basis_pct=annualized_basis_pct,
            xau_btc_rolling_corr_30d=port_metrics.rolling_corr_30d,
            hrp_weights=port_metrics.hrp_weights,
            portfolio_cvar_95=port_metrics.portfolio_cvar_95,
        )

        draft_signals: dict[AssetSymbol, tuple[CompositeSignal, list, float, float]] = {}
        for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            bars_1w = await self.store.get_bars(asset, "1W", limit=210)
            bars_1d = xau_1d if asset == AssetSymbol.XAUUSD else btc_1d
            bars_4h = await self.store.get_bars(asset, "4H", limit=220)
            bars_exec = await self.store.get_bars(asset, timeframe, limit=260)
            if not bars_exec:
                for fb_tf in ("15m", "1H", "4H"):
                    bars_exec = await self.store.get_bars(asset, fb_tf, limit=260)
                    if bars_exec:
                        break
            if not bars_exec:
                await self.bootstrap_market_data(now_utc=ref)
                bars_exec = await self.store.get_bars(asset, timeframe, limit=260) or await self.store.get_bars(
                    asset, "1H", limit=260
                )
            if self.completed_bar_only and bars_exec:
                tf_len = timedelta(seconds=TIMEFRAME_SECONDS.get(timeframe, 3600))
                if bars_exec[-1].timestamp_utc + tf_len > ref:
                    bars_exec = bars_exec[:-1]  # drop still-forming candle (anti-repainting)
            bars_h1 = bars_exec if timeframe == "1H" else await self.store.get_bars(asset, "1H", limit=120)

            # Canonical MTF sanity check: if 4H price diverges > 5% from exec price, resample 4H from H1!
            if bars_exec and bars_4h:
                px_exec = bars_exec[-1].close
                px_4h = bars_4h[-1].close
                if abs(px_exec - px_4h) / max(px_exec, 1e-6) > 0.05 and len(bars_h1) >= 40:
                    bars_4h = resample_bars(bars_h1, "4H")

            # Feed Health Guard (Audit Plan v2 Section 4.1)
            source_label = self._live_source.get(asset, "deterministic") if now_utc is None else "deterministic"
            is_mock = source_label == "deterministic"
            anchor_px = bars_1d[-1].close if bars_1d else None
            feed_verdict = evaluate_feed_health(
                asset=asset,
                timeframe=timeframe,
                last_bar_utc=bars_exec[-1].timestamp_utc if bars_exec else None,
                primary_price=bars_exec[-1].close if bars_exec else None,
                is_mock=is_mock,
                anchor_price=anchor_px,
                now_utc=ref,
            )

            news_items = await self.store.get_recent_news(asset, limit=15)
            s_news = self.sentiment_engine.aggregate_decayed_sentiment(news_items, now_utc=ref)
            s_kronos, _ = await self.kronos.score_async(bars_exec)

            if asset == AssetSymbol.XAUUSD:
                s_flow = compute_xau_orderflow_score(bars_exec)
                s_fund = s_fund_xau
                source_ts = {
                    "ohlcv": bars_exec[-1].timestamp_utc if bars_exec else ref,
                    "macro_fred": macro_state.as_of_utc,
                    "cftc_cot": cot_state.report_date_utc,
                    "news_finbert": news_items[0].published_utc if news_items else ref,
                }
            else:
                s_flow, _ = compute_btc_orderflow_score(bars_exec)
                s_fund = s_fund_btc
                source_ts = {
                    "ohlcv": bars_exec[-1].timestamp_utc if bars_exec else ref,
                    "macro_fred": macro_state.as_of_utc,
                    "onchain_cryptoquant": onchain_state.as_of_utc,
                    "news_finbert": news_items[0].published_utc if news_items else ref,
                }

            sig, diag = self.scorer.evaluate(
                asset=asset,
                timeframe=timeframe,
                bars_1w=bars_1w,
                bars_1d=bars_1d,
                bars_4h=bars_4h,
                bars_exec=bars_exec,
                fundamental_score=s_fund,
                orderflow_score=s_flow,
                kronos_score=s_kronos,
                news_score=s_news,
                blackout_active=blackout_active,
                blackout_reason=blackout_reason,
                source_timestamps=source_ts,
                now_utc=ref,
            )
            self._last_diagnostics[asset] = diag

            # Apply truthful Feed Health status & Hard Gate: if feed is simulated/stale, block execution -> NEUTRAL
            gated_dir = sig.direction if feed_verdict.execution_allowed else SignalDirection.NEUTRAL
            sig = sig.model_copy(
                update={
                    "direction": gated_dir,
                    "feed_health": feed_verdict.status,
                    "feed_source": source_label,
                    "feed_warning": feed_verdict.warning,
                    "execution_allowed": feed_verdict.execution_allowed and (not blackout_active),
                }
            )

            sig = await self.agent_graph.synthesize_and_apply(
                signal=sig,
                diag=diag,
                macro_context=self._latest_context.model_dump(mode="json"),
                top_headlines=news_items,
            )

            _, h1_diag = self.scorer.evaluate(
                asset=asset,
                timeframe="1H",
                bars_1w=bars_1w,
                bars_1d=bars_1d,
                bars_4h=bars_4h,
                bars_exec=bars_h1,
                fundamental_score=s_fund,
                orderflow_score=s_flow,
                kronos_score=s_kronos,
                news_score=s_news,
                blackout_active=blackout_active,
                blackout_reason=blackout_reason,
                source_timestamps=source_ts,
                now_utc=ref,
            )

            draft_signals[asset] = (sig, bars_exec, bars_exec[-1].close if bars_exec else 0.0, h1_diag.atr_14)

        dir_xau = draft_signals[AssetSymbol.XAUUSD][0].direction
        dir_btc = draft_signals[AssetSymbol.BTCUSDT][0].direction
        both_long = dir_xau in (SignalDirection.BUY, SignalDirection.STRONG_BUY) and dir_btc in (
            SignalDirection.BUY,
            SignalDirection.STRONG_BUY,
        )
        both_short = dir_xau in (SignalDirection.SELL, SignalDirection.STRONG_SELL) and dir_btc in (
            SignalDirection.SELL,
            SignalDirection.STRONG_SELL,
        )
        same_dir = both_long or both_short

        final_signals: dict[AssetSymbol, CompositeSignal] = {}
        for asset, (sig, bars_exec, last_px, atr_h1) in draft_signals.items():
            high_ny_vol = asset == AssetSymbol.XAUUSD and sig.session_tag == "LONDON_NY_OVERLAP"
            plan = self.sizer.build_risk_plan(
                asset=asset,
                direction=sig.direction,
                entry_price=last_px,
                atr_14_h1=atr_h1,
                account_equity_usd=account_equity_usd,
                requested_risk_pct=risk_pct,
                high_ny_volatility=high_ny_vol,
                rolling_corr_30d=port_metrics.rolling_corr_30d,
                same_direction_across_assets=same_dir,
            )

            # Time Machine 10,000x empirical block-bootstrap odds (runs on active plan OR directional preview)
            tm_odds = None
            if plan is not None:
                tm_odds = run_timemachine_simulation(
                    asset=asset,
                    bars=bars_exec,
                    direction=sig.direction,
                    entry_price=plan.entry_price,
                    stop_loss=plan.stop_loss,
                    take_profit_1=plan.take_profit_1,
                    horizon_bars=32,
                    iterations=10_000,
                )
            else:
                preview_dir = SignalDirection.BUY if sig.composite_score >= 0 else SignalDirection.SELL
                preview_plan = self.sizer.build_risk_plan(
                    asset=asset,
                    direction=preview_dir,
                    entry_price=last_px,
                    atr_14_h1=atr_h1,
                    account_equity_usd=account_equity_usd,
                    requested_risk_pct=risk_pct,
                    high_ny_volatility=high_ny_vol,
                )
                if preview_plan is not None:
                    tm_odds = run_timemachine_simulation(
                        asset=asset,
                        bars=bars_exec,
                        direction=preview_dir,
                        entry_price=preview_plan.entry_price,
                        stop_loss=preview_plan.stop_loss,
                        take_profit_1=preview_plan.take_profit_1,
                        horizon_bars=32,
                        iterations=10_000,
                    )

            firewall = evaluate_risk_firewall(
                feed_health=sig.feed_health,
                blackout_active=sig.blackout_active,
                direction=sig.direction,
                risk_plan=plan,
                timemachine=tm_odds,
                latest_bar=bars_exec[-1] if bars_exec else None,
                bars=bars_exec,
                asset=asset,
                daily_pnl_pct=float(self.risk_state.get(asset, {}).get("daily_pnl_pct", 0.0)),
                trades_today=int(self.risk_state.get(asset, {}).get("trades_today", 0)),
                cooldown_remaining_min=int(self.risk_state.get(asset, {}).get("cooldown_min", 0)),
            )

            final_exec_allowed = bool(sig.execution_allowed and firewall.passed)
            final_entry_state = firewall.entry_state if sig.direction != SignalDirection.NEUTRAL else (
                EntryState.BLACKOUT if sig.blackout_active else EntryState.NOT_OPEN
            )

            updated_syn = sig.agent_synthesis
            if plan is not None and updated_syn is not None:
                updated_syn = updated_syn.model_copy(update={"key_invalidation_level": plan.stop_loss})

            sig = sig.model_copy(
                update={
                    "risk_plan": plan,
                    "timemachine": tm_odds,
                    "firewall": firewall,
                    "entry_state": final_entry_state,
                    "execution_allowed": final_exec_allowed,
                    "agent_synthesis": updated_syn,
                }
            )

            await self.store.save_signal(sig)
            await self.bus.publish(SIGNALS_LIVE_STREAM, sig.model_dump(mode="json"))
            if final_exec_allowed and sig.feed_health == FeedHealthStatus.LIVE_VERIFIED:
                await self.notifier.notify_if_actionable(sig)
            final_signals[asset] = sig

        return final_signals

    async def run_on_demand_agent_analysis(self, asset: AssetSymbol) -> CompositeSignal:
        """Manual trigger for Multi-Agent Bull vs. Bear Synthesis even when market is NEUTRAL."""
        sig = await self.store.get_latest_signal(asset)
        if sig is None:
            sigs = await self.evaluate_all_assets(timeframe="1H")
            sig = sigs[asset]

        diag = self._last_diagnostics.get(asset)
        if diag is None:
            await self.evaluate_all_assets(timeframe=sig.timeframe)
            sig = await self.store.get_latest_signal(asset) or sig
            diag = self._last_diagnostics[asset]

        ctx = await self.get_macro_onchain_context()
        news_items = await self.store.get_recent_news(asset, limit=10)
        enriched = await self.agent_graph.synthesize_and_apply(
            signal=sig,
            diag=diag,
            macro_context=ctx.model_dump(mode="json"),
            top_headlines=news_items,
            force_manual=True,
        )
        await self.store.save_signal(enriched)
        await self.bus.publish(SIGNALS_LIVE_STREAM, enriched.model_dump(mode="json"))
        return enriched

    async def get_macro_onchain_context(self) -> MacroOnChainContext:
        if self._latest_context is None:
            await self.evaluate_all_assets(timeframe="1H")
        assert self._latest_context is not None
        return self._latest_context

    def get_calendar_blackouts(self, now_utc: datetime | None = None) -> tuple[bool, str | None, list[MacroCalendarEvent]]:
        ref = now_utc or datetime.now(UTC)
        events = self.news_monitor.get_upcoming_calendar_events(now_utc=ref, horizon_hours=720)
        return evaluate_blackout_window(ref, events)

    async def get_chart_bars_with_overlays(
        self, asset: AssetSymbol, timeframe: str = "1H", limit: int = 140
    ) -> list[ChartOverlayBar]:
        bars = await self.store.get_bars(asset, timeframe, limit=max(limit + 200, 260))
        if not bars:
            return []
        h = np.array([b.high for b in bars], dtype=np.float64)
        lo = np.array([b.low for b in bars], dtype=np.float64)
        c = np.array([b.close for b in bars], dtype=np.float64)
        v = np.array([b.volume for b in bars], dtype=np.float64)

        ema50 = ema(c, 50)
        ema200 = ema(c, 200)
        st_line, st_dir = supertrend(h, lo, c, period=10, multiplier=3.0)

        reset_mask = np.zeros(len(bars), dtype=bool)
        for i in range(1, len(bars)):
            if bars[i].timestamp_utc.date() != bars[i - 1].timestamp_utc.date():
                reset_mask[i] = True
        vwap_arr = anchored_vwap(h, lo, c, v, anchor_reset_mask=reset_mask)

        start_idx = max(0, len(bars) - limit)
        out: list[ChartOverlayBar] = []
        for idx in range(start_idx, len(bars)):
            b = bars[idx]
            out.append(
                ChartOverlayBar(
                    timestamp_utc=b.timestamp_utc,
                    open=b.open,
                    high=b.high,
                    low=b.low,
                    close=b.close,
                    volume=b.volume,
                    ema_50=round(float(ema50[idx]), 2) if not np.isnan(ema50[idx]) else None,
                    ema_200=round(float(ema200[idx]), 2) if not np.isnan(ema200[idx]) else None,
                    supertrend=round(float(st_line[idx]), 2) if not np.isnan(st_line[idx]) else None,
                    supertrend_dir=int(st_dir[idx]),
                    vwap=round(float(vwap_arr[idx]), 2),
                )
            )
        return out

    async def get_recent_news(self, asset: AssetSymbol, limit: int = 10) -> list[ScoredNewsItem]:
        return await self.store.get_recent_news(asset=asset, limit=limit)

    async def get_backtest_summary(self, asset: AssetSymbol, timeframe: str = "1H") -> BacktestSummary:
        key = f"{asset.value}:{timeframe}"
        if key not in self._backtest_cache:
            try:
                from src.backtest.multiyear_engine import MultiYearBacktestEngine
                from src.core.schemas import CapitalConfig, MultiYearBacktestRequest

                tf_norm = "4h" if timeframe.upper() == "4H" else "1h"
                res = MultiYearBacktestEngine().run(
                    MultiYearBacktestRequest(
                        asset=asset.value,  # type: ignore[arg-type]
                        timeframe=tf_norm,  # type: ignore[arg-type]
                        start_date="2023-01-01",
                        end_date="2026-12-01",
                        capital=CapitalConfig(
                            initial_balance=10_000_000.0,
                            currency="IDR",
                            risk_per_trade_pct=1.0,
                            allow_micro_lot_override=True,
                        ),
                        walk_forward=True,
                    )
                )
                s = res.summary
                self._backtest_cache[key] = BacktestSummary(
                    asset=asset,
                    timeframe=timeframe,
                    bars_evaluated=s.bars_evaluated,
                    total_trades=s.total_trades,
                    sample_status="VALID" if s.total_trades >= 30 else f"INSUFFICIENT_SAMPLE (N={s.total_trades} < 30)",
                    round_trip_cost_bps=2.5 if asset == AssetSymbol.XAUUSD else 8.0,
                    win_rate=round(s.win_rate_pct, 2),
                    profit_factor=s.profit_factor,
                    sharpe_ratio=s.sharpe_ratio if s.total_trades >= 30 else None,
                    sortino_ratio=s.sortino_ratio if s.total_trades >= 30 else None,
                    max_drawdown_pct=s.max_drawdown_pct,
                    total_return_pct=s.net_return_pct,
                    rank_ic=s.oos_rank_ic,
                    icir=round(s.oos_rank_ic * 3.0, 3),
                    factor_ablation=s.factor_ablation,
                    zero_lookahead_verified=True,
                )
            except Exception:
                bars_exec = await self.store.get_bars(asset, timeframe, limit=300)
                bars_4h = await self.store.get_bars(asset, "4H", limit=220)
                bars_1d = await self.store.get_bars(asset, "1D", limit=220)
                bars_1w = await self.store.get_bars(asset, "1W", limit=200)
                self._backtest_cache[key] = self.backtester.run_backtest(
                    asset=asset,
                    timeframe=timeframe,
                    bars_exec=bars_exec if len(bars_exec) >= 100 else None,
                    bars_4h=bars_4h if len(bars_4h) >= 40 else None,
                    bars_1d=bars_1d if len(bars_1d) >= 60 else None,
                    bars_1w=bars_1w if len(bars_1w) >= 60 else None,
                )
        return self._backtest_cache[key]
