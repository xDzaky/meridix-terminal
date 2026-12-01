-- Migration 001 UP: Initialize TimescaleDB schema for XAU & BTC Signal Engine
-- Forward-only safe DDL with unique composite time-series keys (zero duplicate bars)

CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;

CREATE TABLE IF NOT EXISTS ohlcv_bars (
    timestamp_utc TIMESTAMPTZ NOT NULL,
    asset VARCHAR(24) NOT NULL,
    timeframe VARCHAR(8) NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    taker_buy_volume DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    taker_sell_volume DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    open_interest DOUBLE PRECISION,
    funding_rate DOUBLE PRECISION,
    is_closed BOOLEAN NOT NULL DEFAULT TRUE,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (asset, timeframe, timestamp_utc)
);

SELECT create_hypertable('ohlcv_bars', 'timestamp_utc', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS idx_ohlcv_asset_tf_ts_desc
    ON ohlcv_bars (asset, timeframe, timestamp_utc DESC);

CREATE TABLE IF NOT EXISTS macro_series (
    timestamp_utc TIMESTAMPTZ NOT NULL,
    series_id VARCHAR(32) NOT NULL,
    vintage_date DATE NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'FRED',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (series_id, timestamp_utc, vintage_date)
);

SELECT create_hypertable('macro_series', 'timestamp_utc', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS onchain_metrics (
    timestamp_utc TIMESTAMPTZ NOT NULL,
    asset VARCHAR(24) NOT NULL,
    metric_name VARCHAR(64) NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'CryptoQuant',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (asset, metric_name, timestamp_utc)
);

SELECT create_hypertable('onchain_metrics', 'timestamp_utc', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS news_events (
    published_utc TIMESTAMPTZ NOT NULL,
    event_id VARCHAR(64) NOT NULL,
    asset VARCHAR(24) NOT NULL,
    source VARCHAR(64) NOT NULL,
    source_weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    headline TEXT NOT NULL,
    url TEXT,
    prob_positive DOUBLE PRECISION NOT NULL,
    prob_negative DOUBLE PRECISION NOT NULL,
    prob_neutral DOUBLE PRECISION NOT NULL,
    sentiment_score DOUBLE PRECISION NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (event_id, published_utc)
);

SELECT create_hypertable('news_events', 'published_utc', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS signals_log (
    timestamp_utc TIMESTAMPTZ NOT NULL,
    signal_id VARCHAR(64) NOT NULL,
    asset VARCHAR(24) NOT NULL,
    timeframe VARCHAR(8) NOT NULL,
    direction VARCHAR(16) NOT NULL,
    composite_score DOUBLE PRECISION NOT NULL,
    blackout_active BOOLEAN NOT NULL DEFAULT FALSE,
    blackout_reason TEXT,
    factors_json JSONB NOT NULL,
    risk_plan_json JSONB,
    agent_synthesis_json JSONB,
    source_timestamps_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (signal_id, timestamp_utc)
);

SELECT create_hypertable('signals_log', 'timestamp_utc', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS idx_signals_asset_ts_desc
    ON signals_log (asset, timestamp_utc DESC);
