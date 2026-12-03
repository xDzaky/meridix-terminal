"""FastAPI REST & WebSocket Server (`src/api/main.py`).

Implements all endpoints in PRD Section 7.3 plus real-time chart overlays,
news feed, backtest tearsheet, and static dashboard serving.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.api.engine_service import SignalIntelligenceService
from src.backtest.multiyear_engine import MultiYearBacktestEngine
from src.core.config import PROJECT_ROOT, get_settings
from src.core.redis_bus import SIGNALS_LIVE_STREAM
from src.core.schemas import (
    AssetSymbol,
    BacktestSummary,
    ChartOverlayBar,
    CompositeSignal,
    MacroOnChainContext,
    MultiYearBacktestRequest,
    MultiYearBacktestResponse,
    ScoredNewsItem,
)
from src.data_lake.loader_duckdb import get_data_lake

DASHBOARD_DIST_DIR = PROJECT_ROOT / "dashboard" / "dist"
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class EvaluateRequest(BaseModel):
    timeframe: str = Field(default="1H", pattern=r"^(15m|1H|4H|1D)$")
    account_equity_usd: float = Field(default=100_000.0, ge=100.0, le=100_000_000.0)
    risk_pct: float = Field(default=0.75, ge=0.50, le=1.00)
    force_blackout: bool = False


class AgentAnalyzeRequest(BaseModel):
    asset: AssetSymbol = AssetSymbol.XAUUSD


class BlackoutCalendarResponse(BaseModel):
    blackout_active: bool
    blackout_reason: str | None
    events: list[dict[str, Any]]


def create_app(service_override: SignalIntelligenceService | None = None) -> FastAPI:
    settings = get_settings()
    engine = service_override or SignalIntelligenceService(settings=settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await engine.startup()
        yield
        await engine.shutdown()

    app = FastAPI(
        title="XAU & BTC Real-Time Market Signal Intelligence API",
        version="1.0.0",
        description="Multi-factor confluence engine for Spot Gold (XAU/USD) & Bitcoin (BTC/USDT).",
        lifespan=lifespan,
    )
    app.state.engine = engine

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-RateLimit-Limit"] = "120"
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_req: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected server error occurred.",
                }
            },
        )

    @app.get("/health")
    @app.get("/api/v1/health")
    async def healthcheck() -> dict[str, Any]:
        db_ok = await engine.store.healthcheck()
        redis_ok = await engine.bus.ping()
        return {
            "status": "healthy" if (db_ok and redis_ok) else "degraded",
            "execution_mode": settings.execution_mode,
            "bus_backend": engine.bus.backend_mode,
            "db_backend": engine.store.backend_mode,
        }

    @app.get("/api/v1/signals/latest", response_model=CompositeSignal)
    async def get_latest_signal(
        asset: AssetSymbol = Query(default=AssetSymbol.XAUUSD, description="XAU/USD or BTC/USDT"),
    ) -> CompositeSignal:
        sig = await engine.store.get_latest_signal(asset)
        if sig is None:
            signals = await engine.evaluate_all_assets(timeframe="1H")
            sig = signals.get(asset)
        if sig is None:
            raise HTTPException(status_code=404, detail=f"No signal available for {asset.value}")
        return sig

    @app.get("/api/v1/signals", response_model=dict[str, CompositeSignal])
    async def get_all_latest_signals() -> dict[str, CompositeSignal]:
        out: dict[str, CompositeSignal] = {}
        for sym in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            sig = await engine.store.get_latest_signal(sym)
            if sig is None:
                refreshed = await engine.evaluate_all_assets(timeframe="1H")
                return {k.value: v for k, v in refreshed.items()}
            out[sym.value] = sig
        return out

    @app.get("/api/v1/signals/history", response_model=list[CompositeSignal])
    async def get_signal_history(
        asset: AssetSymbol | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[CompositeSignal]:
        return await engine.store.get_signal_history(asset=asset, limit=limit)

    @app.post("/api/v1/signals/evaluate", response_model=dict[str, CompositeSignal])
    async def evaluate_signals_endpoint(body: EvaluateRequest) -> dict[str, CompositeSignal]:
        signals = await engine.evaluate_all_assets(
            timeframe=body.timeframe,
            account_equity_usd=body.account_equity_usd,
            risk_pct=body.risk_pct,
            force_blackout=body.force_blackout,
        )
        return {k.value: v for k, v in signals.items()}

    @app.post("/api/v1/agents/analyze", response_model=CompositeSignal)
    async def run_agent_deep_analysis(body: AgentAnalyzeRequest) -> CompositeSignal:
        return await engine.run_on_demand_agent_analysis(asset=body.asset)

    @app.get("/api/v1/context/macro-onchain", response_model=MacroOnChainContext)
    async def get_macro_onchain_context() -> MacroOnChainContext:
        return await engine.get_macro_onchain_context()

    @app.get("/api/v1/calendar/blackouts", response_model=BlackoutCalendarResponse)
    async def get_calendar_blackouts() -> BlackoutCalendarResponse:
        active, reason, events = engine.get_calendar_blackouts()
        return BlackoutCalendarResponse(
            blackout_active=active,
            blackout_reason=reason,
            events=[ev.model_dump(mode="json") for ev in events],
        )

    @app.get("/api/v1/market/bars", response_model=list[ChartOverlayBar])
    async def get_market_bars(
        asset: AssetSymbol = Query(default=AssetSymbol.XAUUSD),
        timeframe: str = Query(default="1H", pattern=r"^(15m|1H|4H|1D|1W)$"),
        limit: int = Query(default=120, ge=30, le=260),
    ) -> list[ChartOverlayBar]:
        return await engine.get_chart_bars_with_overlays(asset=asset, timeframe=timeframe, limit=limit)

    @app.get("/api/v1/news/recent", response_model=list[ScoredNewsItem])
    async def get_recent_news(
        asset: AssetSymbol = Query(default=AssetSymbol.XAUUSD),
        limit: int = Query(default=8, ge=1, le=30),
    ) -> list[ScoredNewsItem]:
        return await engine.get_recent_news(asset=asset, limit=limit)

    @app.get("/api/v1/backtest/summary", response_model=dict[str, BacktestSummary])
    async def get_backtest_summary(
        timeframe: str = Query(default="1H", pattern=r"^(1H|4H)$"),
    ) -> dict[str, BacktestSummary]:
        xau_bt = await engine.get_backtest_summary(AssetSymbol.XAUUSD, timeframe=timeframe)
        btc_bt = await engine.get_backtest_summary(AssetSymbol.BTCUSDT, timeframe=timeframe)
        return {
            AssetSymbol.XAUUSD.value: xau_bt,
            AssetSymbol.BTCUSDT.value: btc_bt,
        }

    @app.post("/api/v1/backtest/run", response_model=MultiYearBacktestResponse)
    async def run_multiyear_backtest(body: MultiYearBacktestRequest) -> MultiYearBacktestResponse:
        bt_engine = MultiYearBacktestEngine()
        return await asyncio.to_thread(bt_engine.run, body)

    @app.post("/api/v1/backtest/v9")
    async def run_v9_sniper_backtest(
        asset: str = "XAU/USD",
        strategy_mode: str = "BALANCED_V8",
        start_date: str = "2025-01-01",
        end_date: str = "2026-12-02",
    ) -> dict[str, Any]:
        from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe, run_v9_simulation
        from src.quant.quant_alpha_v4 import load_fred_macro_pit

        sym = AssetSymbol.BTCUSDT if "BTC" in asset.upper() else AssetSymbol.XAUUSD
        mode = "SNIPER_A_PLUS" if strategy_mode.upper() == "SNIPER_A_PLUS" else "BALANCED_V8"

        def _exec() -> dict[str, Any]:
            import numpy as np
            import pandas as pd

            df, src, pure_1h = _load_pure_real_1h_dataframe(sym, start_date, end_date)
            macro = load_fred_macro_pit(df["timestamp_utc"], sym)
            s_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))
            m = run_v9_simulation(
                df, sym, s_idx, macro, strategy_mode=mode, data_source=src, pure_real_1h=pure_1h
            )
            return {
                "asset": m.asset,
                "strategy_mode": m.strategy_mode,
                "period": m.period,
                "data_source": m.data_source,
                "pure_real_1h": m.pure_real_1h,
                "initial_idr": m.initial_idr,
                "final_idr": m.final_idr,
                "net_return_pct": m.net_return_pct,
                "total_trades": m.total_trades,
                "win_rate_pct": m.win_rate_pct,
                "non_sl_rate_pct": m.non_sl_rate_pct,
                "full_sl_rate_pct": m.full_sl_rate_pct,
                "sl_avoided_by_filters": m.sl_avoided_by_filters,
                "profit_factor": m.profit_factor,
                "expectancy_r": m.expectancy_r,
                "sharpe_ratio": m.sharpe_ratio,
                "max_drawdown_pct": m.max_drawdown_pct,
                "yearly_breakdown": m.yearly_breakdown,
                "sl_lift_report": m.sl_lift_report.model_dump(mode="json") if m.sl_lift_report else None,
                "evidence_dossiers": [d.model_dump(mode="json") for d in m.evidence_dossiers[-60:]],
                "methodology": {
                    "method_name": f"V9/V15 Sniper & Confluence Engine ({mode})",
                    "indicators_used": [
                        "EMA 50/200 & 5/9 EMA",
                        "SuperTrend (10,3) + 20 EMA",
                        "Session VWAP",
                        "ICT Order Block / FVG / Breaker",
                        "Bollinger Bands (20,2) & CCI (20)",
                        "Avoid-to-Trade-News Cool-Down Filter",
                        "Support/Resistance Break & Retest",
                    ],
                    "rules_summary": "Zero-lookahead HTF trend alignment, ATR risk ladder, Early-BEP shield, and FRED/News blackout protection.",
                },
            }

        return await asyncio.to_thread(_exec)

    @app.get("/api/v1/chart/history")
    async def get_chart_history(
        asset: str = Query(default="XAU/USD"),
        timeframe: str = Query(default="1H"),
        limit: int = Query(default=600, ge=50, le=5000),
    ) -> dict[str, Any]:
        """Serve real historical OHLCV bars for TradingView lightweight-charts pan/scroll."""
        sym = AssetSymbol.BTCUSDT if "BTC" in asset.upper() else AssetSymbol.XAUUSD

        def _load_hist() -> dict[str, Any]:
            import pandas as pd

            from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe
            from src.quant.indicators import ema
            from src.quant.indicators_v15 import rolling_vwap

            df, src, pure_real = _load_pure_real_1h_dataframe(sym, "2025-01-01", "2026-12-31")
            work = df.copy()
            work["timestamp_utc"] = pd.to_datetime(work["timestamp_utc"], utc=True)
            tf_upper = timeframe.upper()
            if tf_upper == "4H":
                work = (
                    work.set_index("timestamp_utc")
                    .resample("4h", label="right", closed="right")
                    .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                    .dropna(subset=["open", "close"])
                    .reset_index()
                )
            elif tf_upper == "1D":
                work = (
                    work.set_index("timestamp_utc")
                    .resample("1d", label="right", closed="right")
                    .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                    .dropna(subset=["open", "close"])
                    .reset_index()
                )

            tail = work.tail(limit).reset_index(drop=True)
            closes = tail["close"].to_numpy(dtype=float)
            highs = tail["high"].to_numpy(dtype=float)
            lows = tail["low"].to_numpy(dtype=float)
            vols = tail["volume"].to_numpy(dtype=float) if "volume" in tail.columns else closes * 0.0 + 1.0
            e50 = ema(closes, 50)
            e200 = ema(closes, 200)
            vw, _ = rolling_vwap(highs, lows, closes, vols, window=24)

            bars = []
            for idx, row in tail.iterrows():
                ts_val = row["timestamp_utc"]
                unix_sec = int(ts_val.timestamp()) if hasattr(ts_val, "timestamp") else 0
                bars.append(
                    {
                        "time": unix_sec,
                        "timestamp_utc": ts_val.isoformat(),
                        "open": round(float(row["open"]), 2),
                        "high": round(float(row["high"]), 2),
                        "low": round(float(row["low"]), 2),
                        "close": round(float(row["close"]), 2),
                        "volume": round(float(row.get("volume", 0.0)), 4),
                        "ema_50": round(float(e50[idx]), 2),
                        "ema_200": round(float(e200[idx]), 2),
                        "vwap": round(float(vw[idx]), 2),
                    }
                )
            return {
                "asset": sym.value,
                "timeframe": tf_upper,
                "source": src,
                "pure_real": pure_real,
                "total_bars": len(bars),
                "bars": bars,
            }

        return await asyncio.to_thread(_load_hist)

    @app.get("/api/v1/knowledge-archive")
    async def get_knowledge_archive(limit: int = Query(default=25, ge=5, le=100)) -> dict[str, Any]:
        """Return archived news, market analyses, technical playbooks, and SL self-learning weights."""
        from src.analytics.knowledge_archive import KnowledgeArchive

        def _load() -> dict[str, Any]:
            return KnowledgeArchive().get_summary(limit=limit)

        return await asyncio.to_thread(_load)

    @app.get("/api/v1/backtest/v15")
    async def run_v15_backtest_endpoint(
        profile: str = Query(default="HYPER_5X"),
        start_date: str = Query(default="2026-01-01"),
        end_date: str = Query(default="2026-11-30"),
    ) -> dict[str, Any]:
        """Run V14/V15 Multi-Horizon backtest with explicit methodology & risk tier."""
        from src.portfolio.v14_multi_horizon import run_v14_jan_nov_2026

        prof = profile if profile in {"SAFE_CERTIFIED", "MAX_ALPHA_LONGTERM", "HYPER_5X"} else "HYPER_5X"

        def _exec_v15() -> dict[str, Any]:
            rep = run_v14_jan_nov_2026(
                start_date=start_date,
                end_date=end_date,
                profile=prof,  # type: ignore[arg-type]
                export_report=False,
            )
            return {
                "period": rep.period,
                "profile": rep.profile,
                "initial_idr": rep.initial_idr,
                "final_idr": rep.final_idr,
                "net_return_pct": rep.net_return_pct,
                "total_trades": rep.total_trades,
                "short_term_trades": rep.short_term_trades,
                "long_term_trades": rep.long_term_trades,
                "win_or_bep_rate_pct": rep.win_or_bep_rate_pct,
                "full_sl_rate_pct": rep.full_sl_rate_pct,
                "profit_factor": rep.profit_factor,
                "expectancy_r": rep.expectancy_r,
                "sharpe_ratio": rep.sharpe_ratio,
                "max_drawdown_pct": rep.max_drawdown_pct,
                "mc_95th_max_dd_pct": rep.certification.mc_95th_max_dd_pct,
                "live_ready_verdict": rep.certification.live_ready_verdict,
                "horizon_breakdown": rep.horizon_breakdown,
                "monthly_breakdown": rep.monthly_breakdown,
                "methodology": rep.methodology,
            }

        return await asyncio.to_thread(_exec_v15)

    @app.get("/api/v1/public-intel")
    async def get_public_institutional_intel() -> dict[str, Any]:
        from src.ingestion.public_collectors import (
            fetch_btc_positioning_snapshot,
            fetch_deribit_btc_options_snapshot,
            fetch_mempool_onchain_snapshot,
            fetch_xau_intermarket_snapshot,
        )

        def _fetch() -> dict[str, Any]:
            return {
                "btc_positioning": fetch_btc_positioning_snapshot().model_dump(mode="json"),
                "deribit_options": fetch_deribit_btc_options_snapshot().model_dump(mode="json"),
                "mempool_onchain": fetch_mempool_onchain_snapshot().model_dump(mode="json"),
                "xau_intermarket": fetch_xau_intermarket_snapshot().model_dump(mode="json"),
            }

        return await asyncio.to_thread(_fetch)

    @app.get("/api/v1/mentor-intel")
    async def get_v12_mentor_intel() -> dict[str, Any]:
        from src.ingestion.large_orderbook_walls import fetch_live_large_orderbook_walls
        from src.quant.intermarket_v12 import fetch_intermarket_v12_snapshot

        def _fetch_v12() -> dict[str, Any]:
            return {
                "large_orderbook_walls": fetch_live_large_orderbook_walls().model_dump(mode="json"),
                "intermarket_v12": fetch_intermarket_v12_snapshot().model_dump(mode="json"),
            }

        return await asyncio.to_thread(_fetch_v12)

    @app.get("/api/v1/data-lake/status")
    async def get_data_lake_status() -> dict[str, Any]:
        lake = get_data_lake()
        return {
            "engine": lake.engine_name,
            "datasets": lake.available_datasets(),
        }

    @app.get("/api/v1/autopilot/status")
    async def get_autopilot_status() -> dict[str, Any]:
        status_file = PROJECT_ROOT / "data" / "autopilot_status.json"
        if not status_file.is_file():
            return {"running": False, "message": "No autopilot heartbeat found yet."}
        import orjson

        return {"running": True, "status": orjson.loads(status_file.read_bytes())}

    @app.websocket("/ws/signals")
    async def websocket_signals(ws: WebSocket) -> None:
        await ws.accept()
        sub_queue = engine.bus.subscribe()
        try:
            # Push initial snapshot immediately upon WebSocket connect
            for sym in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
                sig = await engine.store.get_latest_signal(sym)
                if sig is not None:
                    await ws.send_json({"type": "signal_snapshot", "data": sig.model_dump(mode="json")})

            while True:
                recv_task = asyncio.create_task(ws.receive_text())
                bus_task = asyncio.create_task(sub_queue.get())
                done, pending = await asyncio.wait(
                    {recv_task, bus_task},
                    timeout=25.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()

                if not done:
                    await ws.send_json({"type": "heartbeat"})
                    continue

                if bus_task in done:
                    stream_name, payload = bus_task.result()
                    if stream_name == SIGNALS_LIVE_STREAM:
                        await ws.send_json({"type": "signal_live", "data": payload})

                if recv_task in done:
                    client_msg = recv_task.result().strip().lower()
                    if client_msg == "ping":
                        await ws.send_json({"type": "pong"})
                    elif client_msg == "refresh":
                        refreshed = await engine.evaluate_all_assets(timeframe="1H")
                        for sig in refreshed.values():
                            await ws.send_json({"type": "signal_live", "data": sig.model_dump(mode="json")})
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            engine.bus.unsubscribe(sub_queue)

    if DASHBOARD_DIST_DIR.is_dir():
        assets_dir = DASHBOARD_DIST_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="dashboard-assets")

        @app.get("/", include_in_schema=False)
        async def serve_dashboard_index() -> FileResponse:
            return FileResponse(str(DASHBOARD_DIST_DIR / "index.html"))

    return app


app = create_app()
