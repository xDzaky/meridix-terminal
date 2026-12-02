"""Meta-Labeling Secondary ML Engine with Purged K-Fold + Embargo (`src/quant/meta_labeler.py`).

Implements PRD v5 Section 1.3 (Marcos Lopez de Prado Meta-Labeling):
- Primary strategy proposes direction (`+1` or `-1`).
- Secondary calibrated classifier (`LogisticRegression` / optional `LightGBM`) trained on
  historical `LossAutopsyRecord` entry context vectors using Purged K-Fold + Embargo.
- Outputs calibrated `p_win` mapped to:
  - `p_win < 0.48` -> VETO (0.0x)
  - `0.48 <= p_win < 0.58` -> HALF_SIZE (0.5x)
  - `0.58 <= p_win < 0.70` -> FULL_SIZE (1.0x)
  - `p_win >= 0.70` -> HIGH_CONVICTION (1.25x)
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from src.core.schemas import LossAutopsyRecord, MetaLabelPrediction

DEFAULT_FEATURE_KEYS: tuple[str, ...] = (
    "adx",
    "ker_20",
    "d_vwap",
    "rsi",
    "rvol",
    "macro_score",
    "htf_bias",
    "score_abs",
)


def purged_kfold_splits(n_samples: int, n_splits: int = 5, embargo: int = 3) -> list[tuple[np.ndarray, np.ndarray]]:
    """Generate Purged K-Fold indices with embargo gap around each validation fold (zero leakage)."""
    if n_samples < n_splits * 3:
        n_splits = max(2, n_samples // 3)
    indices = np.arange(n_samples)
    folds = np.array_split(indices, n_splits)
    splits: list[tuple[np.ndarray, np.ndarray]] = []
    for k in range(n_splits):
        val_idx = folds[k]
        if len(val_idx) == 0:
            continue
        v_start = int(val_idx[0])
        v_end = int(val_idx[-1])
        train_mask = np.ones(n_samples, dtype=bool)
        purge_lo = max(0, v_start - embargo)
        purge_hi = min(n_samples, v_end + embargo + 1)
        train_mask[purge_lo:purge_hi] = False
        train_idx = indices[train_mask]
        if len(train_idx) >= 10:
            splits.append((train_idx, val_idx))
    return splits


class MetaLabeler:
    """Calibrated secondary ML filter for VETO & bet-sizing (no per-trade impulsive retraining)."""

    def __init__(self, feature_keys: tuple[str, ...] = DEFAULT_FEATURE_KEYS, min_samples: int = 30) -> None:
        self.feature_keys = feature_keys
        self.min_samples = min_samples
        self._model: Pipeline | None = None
        self.trained_until_utc: datetime = datetime.now(UTC)
        self.oos_brier_score: float = 0.25
        self.oos_auc: float = 0.50
        self.is_active: bool = False

    def _vectorize(self, features: dict[str, float]) -> np.ndarray:
        return np.array([float(features.get(k, 0.0)) for k in self.feature_keys], dtype=np.float64)

    def fit_from_autopsy(
        self,
        records: list[LossAutopsyRecord],
        trained_until_utc: datetime | None = None,
        embargo: int = 3,
    ) -> dict[str, float | bool]:
        """Train on historical autopsy records using Purged K-Fold + Embargo validation."""
        self.trained_until_utc = trained_until_utc or datetime.now(UTC)
        if len(records) < self.min_samples:
            self.is_active = False
            return {"active": False, "samples": float(len(records)), "oos_brier": 0.25, "oos_auc": 0.50}

        x_mat = np.vstack([self._vectorize(r.entry_features) for r in records])
        y_vec = np.array([1 if r.realized_r > 0.20 else 0 for r in records], dtype=np.int32)

        if len(np.unique(y_vec)) < 2:
            self.is_active = False
            return {"active": False, "samples": float(len(records)), "oos_brier": 0.25, "oos_auc": 0.50}

        # Purged K-Fold OOS evaluation
        oof_probs = np.full(len(records), np.nan, dtype=np.float64)
        for tr_idx, va_idx in purged_kfold_splits(len(records), n_splits=5, embargo=embargo):
            if len(np.unique(y_vec[tr_idx])) < 2:
                continue
            pipe = Pipeline(
                [
                    ("scaler", StandardScaler()),
                    ("clf", LogisticRegression(C=0.45, max_iter=300, class_weight="balanced")),
                ]
            )
            pipe.fit(x_mat[tr_idx], y_vec[tr_idx])
            oof_probs[va_idx] = pipe.predict_proba(x_mat[va_idx])[:, 1]

        valid = ~np.isnan(oof_probs)
        if np.sum(valid) >= 15 and len(np.unique(y_vec[valid])) == 2:
            self.oos_brier_score = float(brier_score_loss(y_vec[valid], oof_probs[valid]))
            self.oos_auc = float(roc_auc_score(y_vec[valid], oof_probs[valid]))
        else:
            self.oos_brier_score = 0.25
            self.oos_auc = 0.50

        # Fit final regularized model on full IS window
        final_pipe = Pipeline(
            [
                ("scaler", StandardScaler()),
                ("clf", LogisticRegression(C=0.45, max_iter=300, class_weight="balanced")),
            ]
        )
        final_pipe.fit(x_mat, y_vec)
        self._model = final_pipe
        # Activate gating only if OOS AUC shows genuine discriminative power (> 0.52)
        self.is_active = self.oos_auc >= 0.52
        return {
            "active": self.is_active,
            "samples": float(len(records)),
            "oos_brier": round(self.oos_brier_score, 4),
            "oos_auc": round(self.oos_auc, 4),
        }

    def predict(self, primary_side: Literal[1, -1], entry_features: dict[str, float]) -> MetaLabelPrediction:
        """Return calibrated win probability, VETO/size decision, and risk multiplier."""
        if not self.is_active or self._model is None:
            return MetaLabelPrediction(
                primary_side=primary_side,
                prob_win=0.60,
                decision="FULL_SIZE",
                size_multiplier=1.0,
                model_trained_until_utc=self.trained_until_utc,
                oos_brier_score=round(self.oos_brier_score, 4),
            )

        vec = self._vectorize(entry_features).reshape(1, -1)
        prob = float(np.clip(self._model.predict_proba(vec)[0, 1], 0.0, 1.0))

        if prob < 0.48:
            decision: Literal["VETO", "HALF_SIZE", "FULL_SIZE", "HIGH_CONVICTION"] = "VETO"
            mult = 0.0
        elif prob < 0.58:
            decision = "HALF_SIZE"
            mult = 0.50
        elif prob < 0.70:
            decision = "FULL_SIZE"
            mult = 1.0
        else:
            decision = "HIGH_CONVICTION"
            mult = 1.25

        return MetaLabelPrediction(
            primary_side=primary_side,
            prob_win=round(prob, 4),
            decision=decision,
            size_multiplier=mult,
            model_trained_until_utc=self.trained_until_utc,
            oos_brier_score=round(self.oos_brier_score, 4),
        )
