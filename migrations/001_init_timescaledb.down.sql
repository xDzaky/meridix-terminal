-- Migration 001 DOWN: Reversible drop of signal engine tables

DROP INDEX IF EXISTS idx_signals_asset_ts_desc;
DROP TABLE IF EXISTS signals_log;
DROP TABLE IF EXISTS news_events;
DROP TABLE IF EXISTS onchain_metrics;
DROP TABLE IF EXISTS macro_series;
DROP INDEX IF EXISTS idx_ohlcv_asset_tf_ts_desc;
DROP TABLE IF EXISTS ohlcv_bars;
