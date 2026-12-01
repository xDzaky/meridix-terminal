"""Portfolio Risk Allocation, HRP, CVaR & Cross-Asset Correlation (`skfolio` + SciPy HRP).

Implements PRD Section 4 (`skfolio`) & Section 6.9 Cross-Asset Correlation Cap:
- 30-day rolling correlation rho_30(XAU, BTC)
- Hierarchical Risk Parity (HRP) weights across XAU/USD and BTC/USDT
- 95% Historical Expected Shortfall (CVaR)
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.spatial.distance import squareform

from src.core.schemas import OHLCVBar

try:
    from skfolio.optimization import HierarchicalRiskParity  # type: ignore[import-not-found]
except (ImportError, OSError):
    HierarchicalRiskParity = None


@dataclass(frozen=True)
class PortfolioRiskMetrics:
    rolling_corr_30d: float
    hrp_weights: dict[str, float]
    portfolio_cvar_95: float
    realized_vol_xau_ann: float
    realized_vol_btc_ann: float


def _log_returns_from_bars(bars: list[OHLCVBar]) -> np.ndarray:
    closes = np.array([b.close for b in bars], dtype=np.float64)
    if len(closes) < 3:
        return np.zeros(1, dtype=np.float64)
    return np.diff(np.log(np.maximum(closes, 1e-9)))


def compute_rolling_correlation_30d(
    xau_bars_1d: list[OHLCVBar], btc_bars_1d: list[OHLCVBar], window: int = 30
) -> float:
    r_xau = _log_returns_from_bars(xau_bars_1d)
    r_btc = _log_returns_from_bars(btc_bars_1d)
    m = min(len(r_xau), len(r_btc), window)
    if m < 5:
        return 0.0
    x = r_xau[-m:]
    y = r_btc[-m:]
    if np.std(x) < 1e-12 or np.std(y) < 1e-12:
        return 0.0
    corr = float(np.corrcoef(x, y)[0, 1])
    return round(float(np.clip(corr, -1.0, 1.0)), 4)


def _cluster_var(cov: np.ndarray, indices: list[int]) -> float:
    sub_cov = cov[np.ix_(indices, indices)]
    diag = np.maximum(np.diag(sub_cov), 1e-12)
    inv_diag = 1.0 / diag
    w = inv_diag / np.sum(inv_diag)
    return float(w.T @ sub_cov @ w)


def compute_hrp_weights_matrix(returns_matrix: np.ndarray, asset_names: list[str]) -> dict[str, float]:
    """Lopez de Prado Hierarchical Risk Parity (uses skfolio when installed, exact SciPy fallback)."""
    n_obs, n_assets = returns_matrix.shape
    if n_obs < 5 or n_assets == 0:
        eq = round(1.0 / max(n_assets, 1), 4)
        return {name: eq for name in asset_names}

    if HierarchicalRiskParity is not None:
        try:
            model = HierarchicalRiskParity()
            model.fit(returns_matrix)
            return {
                name: round(float(w), 4)
                for name, w in zip(asset_names, model.weights_, strict=False)
            }
        except Exception:
            pass

    cov = np.cov(returns_matrix, rowvar=False) + np.eye(n_assets) * 1e-10
    corr = np.corrcoef(returns_matrix, rowvar=False)
    corr = np.nan_to_num(corr, nan=0.0)
    np.fill_diagonal(corr, 1.0)

    dist = np.sqrt(np.clip(0.5 * (1.0 - corr), 0.0, 1.0))
    np.fill_diagonal(dist, 0.0)
    condensed = squareform(dist, checks=False)
    link = linkage(condensed, method="single")
    sort_ix = list(map(int, leaves_list(link)))

    weights = np.ones(n_assets, dtype=np.float64)
    clusters: list[list[int]] = [sort_ix]

    while clusters:
        next_clusters: list[list[int]] = []
        for cluster in clusters:
            if len(cluster) <= 1:
                continue
            mid = len(cluster) // 2
            left = cluster[:mid]
            right = cluster[mid:]
            var_left = _cluster_var(cov, left)
            var_right = _cluster_var(cov, right)
            alpha = 1.0 - var_left / max(var_left + var_right, 1e-12)
            weights[left] *= alpha
            weights[right] *= 1.0 - alpha
            if len(left) > 1:
                next_clusters.append(left)
            if len(right) > 1:
                next_clusters.append(right)
        clusters = next_clusters

    weights = weights / np.sum(weights)
    return {name: round(float(weights[i]), 4) for i, name in enumerate(asset_names)}


def compute_portfolio_risk_metrics(
    xau_bars_1d: list[OHLCVBar], btc_bars_1d: list[OHLCVBar]
) -> PortfolioRiskMetrics:
    r_xau = _log_returns_from_bars(xau_bars_1d)
    r_btc = _log_returns_from_bars(btc_bars_1d)
    m = min(len(r_xau), len(r_btc))
    if m < 10:
        return PortfolioRiskMetrics(
            rolling_corr_30d=0.0,
            hrp_weights={"XAU/USD": 0.75, "BTC/USDT": 0.25},
            portfolio_cvar_95=0.015,
            realized_vol_xau_ann=0.14,
            realized_vol_btc_ann=0.48,
        )

    mat = np.column_stack([r_xau[-m:], r_btc[-m:]])
    names = ["XAU/USD", "BTC/USDT"]
    hrp_w = compute_hrp_weights_matrix(mat, names)
    corr_30 = compute_rolling_correlation_30d(xau_bars_1d, btc_bars_1d, window=30)

    w_vec = np.array([hrp_w["XAU/USD"], hrp_w["BTC/USDT"]], dtype=np.float64)
    port_rets = mat @ w_vec
    cutoff = float(np.percentile(port_rets, 5.0))
    tail = port_rets[port_rets <= cutoff]
    cvar_95 = abs(float(np.mean(tail))) if len(tail) > 0 else abs(cutoff)

    vol_xau = float(np.std(r_xau[-min(30, m) :], ddof=0) * np.sqrt(252.0))
    vol_btc = float(np.std(r_btc[-min(30, m) :], ddof=0) * np.sqrt(365.0))

    return PortfolioRiskMetrics(
        rolling_corr_30d=corr_30,
        hrp_weights=hrp_w,
        portfolio_cvar_95=round(cvar_95, 4),
        realized_vol_xau_ann=round(vol_xau, 4),
        realized_vol_btc_ann=round(vol_btc, 4),
    )
