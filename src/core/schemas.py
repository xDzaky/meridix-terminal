"""Core Pydantic v2 Data Contracts for XAU/USD & BTC/USDT Signal Intelligence Engine."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class AssetSymbol(StrEnum):
    XAUUSD = "XAU/USD"
    BTCUSDT = "BTC/USDT"


class SignalDirection(StrEnum):
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    NEUTRAL = "NEUTRAL"
    SELL = "SELL"
    STRONG_SELL = "STRONG_SELL"


class FactorBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trend_score: float = Field(..., ge=-1.0, le=1.0)
    fundamental_score: float = Field(..., ge=-1.0, le=1.0)
    orderflow_score: float = Field(..., ge=-1.0, le=1.0)
    momentum_score: float = Field(..., ge=-1.0, le=1.0)
    kronos_score: float = Field(..., ge=-1.0, le=1.0)
    news_score: float = Field(..., ge=-1.0, le=1.0)


class RiskPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_price: float = Field(..., gt=0.0)
    stop_loss: float = Field(..., gt=0.0)
    take_profit_1: float = Field(..., gt=0.0)
    take_profit_2: float = Field(..., gt=0.0)
    trailing_stop_rule: str = "SuperTrend(10,3) on H1/H4"
    atr_14: float = Field(..., gt=0.0)
    risk_reward_ratio: float = Field(..., ge=0.0)
    suggested_risk_pct: float = Field(..., ge=0.0, le=1.0)
    suggested_position_qty: float = Field(default=0.0, ge=0.0)
    tp1_allocation_pct: float = Field(default=40.0)
    tp2_allocation_pct: float = Field(default=40.0)
    tp3_trailing_pct: float = Field(default=20.0)
    correlation_penalty_applied: bool = False


class AgentSynthesis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bull_thesis: list[str] = Field(default_factory=list)
    bear_thesis: list[str] = Field(default_factory=list)
    key_invalidation_level: float
    macro_regime_summary: str
    confidence_adjustment: float = Field(..., ge=-10.0, le=10.0)


class CompositeSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal_id: str
    timestamp_utc: datetime
    asset: AssetSymbol
    timeframe: str
    direction: SignalDirection
    composite_score: float = Field(..., ge=-100.0, le=100.0)
    htf_bias: float = Field(default=0.0, ge=-1.0, le=1.0)
    session_tag: str = Field(default="GLOBAL")
    blackout_active: bool
    blackout_reason: str | None = None
    factors: FactorBreakdown
    risk_plan: RiskPlan | None = None
    agent_synthesis: AgentSynthesis | None = None
    source_timestamps: dict[str, datetime]


class OHLCVBar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp_utc: datetime
    asset: AssetSymbol
    timeframe: str
    open: float = Field(..., gt=0.0)
    high: float = Field(..., gt=0.0)
    low: float = Field(..., gt=0.0)
    close: float = Field(..., gt=0.0)
    volume: float = Field(default=0.0, ge=0.0)
    taker_buy_volume: float = Field(default=0.0, ge=0.0)
    taker_sell_volume: float = Field(default=0.0, ge=0.0)
    open_interest: float | None = None
    funding_rate: float | None = None
    is_closed: bool = True


class ChartOverlayBar(BaseModel):
    timestamp_utc: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    ema_50: float | None = None
    ema_200: float | None = None
    supertrend: float | None = None
    supertrend_dir: int = 1
    vwap: float | None = None


class ScoredNewsItem(BaseModel):
    event_id: str
    published_utc: datetime
    asset: AssetSymbol
    source: str
    source_weight: float = Field(default=1.0, gt=0.0)
    headline: str
    url: str | None = None
    prob_positive: float = Field(..., ge=0.0, le=1.0)
    prob_negative: float = Field(..., ge=0.0, le=1.0)
    prob_neutral: float = Field(..., ge=0.0, le=1.0)
    sentiment_score: float = Field(..., ge=-1.0, le=1.0)


class MacroCalendarEvent(BaseModel):
    event_id: str
    name: str
    currency: str = "USD"
    impact: str = "HIGH_IMPACT"
    scheduled_utc: datetime
    blackout_start_utc: datetime
    blackout_end_utc: datetime
    is_active_now: bool = False


class MacroOnChainContext(BaseModel):
    timestamp_utc: datetime
    real_yield_10y: float
    real_yield_delta_20d: float
    dxy_broad_index: float
    dxy_roc_20d: float
    fed_funds_rate: float
    cpi_yoy: float
    core_pce_yoy: float
    breakeven_10y: float
    cftc_gold_net_long: float
    cftc_gold_percentile_52w: float
    us_net_liquidity_bn: float
    us_net_liquidity_roc_28d: float
    btc_etf_5d_netflow_musd: float
    btc_etf_zscore: float
    btc_mvrv_zscore: float
    btc_exchange_netflow_7d_btc: float
    btc_funding_rate: float
    btc_funding_zscore_30d: float
    btc_open_interest_usd: float
    xau_btc_rolling_corr_30d: float
    hrp_weights: dict[str, float]
    portfolio_cvar_95: float


class BacktestSummary(BaseModel):
    asset: AssetSymbol
    timeframe: str
    bars_evaluated: int
    total_trades: int
    win_rate: float
    profit_factor: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown_pct: float
    total_return_pct: float
    rank_ic: float
    icir: float
    zero_lookahead_verified: bool = True
