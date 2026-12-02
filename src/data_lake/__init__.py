"""Multi-Year Historical Data Lake (`src/data_lake`).

Provides multi-year OHLCV downloaders (Dukascopy / Binance Vision with Yahoo Finance
2020-2026 live fallback) and fast DuckDB/Parquet (with pandas/gzip fallback) canonical
multi-timeframe loading.
"""

from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake

__all__ = ["HistoricalDataLake", "get_data_lake"]
