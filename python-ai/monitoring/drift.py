"""Feature drift, prediction drift, and live performance degradation monitor."""

from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd
from scipy.stats import ks_2samp


def compute_psi(expected: np.ndarray, actual: np.ndarray, bins: int = 10) -> float:
    """Population Stability Index (PSI) for feature distribution shift."""
    exp_clean = expected[np.isfinite(expected)]
    act_clean = actual[np.isfinite(actual)]
    if len(exp_clean) < 20 or len(act_clean) < 20:
        return 0.0

    quantiles = np.linspace(0, 100, bins + 1)
    edges = np.unique(np.percentile(exp_clean, quantiles))
    if len(edges) < 3:
        return 0.0

    exp_counts, _ = np.histogram(exp_clean, bins=edges)
    act_counts, _ = np.histogram(act_clean, bins=edges)
    exp_pct = np.clip(exp_counts / max(len(exp_clean), 1), 1e-4, 1.0)
    act_pct = np.clip(act_counts / max(len(act_clean), 1), 1e-4, 1.0)
    return float(np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct)))


def evaluate_drift(
    reference_features: pd.DataFrame,
    current_features: pd.DataFrame,
    feature_columns: List[str],
    reference_signals: Optional[List[str]] = None,
    current_signals: Optional[List[str]] = None,
    live_win_rate: Optional[float] = None,
    expected_win_rate: Optional[float] = None,
) -> Dict[str, Any]:
    drifted_features: List[Dict[str, Any]] = []
    max_psi = 0.0

    for col in feature_columns[:30]:
        if col not in reference_features.columns or col not in current_features.columns:
            continue
        ref_arr = pd.to_numeric(reference_features[col], errors="coerce").dropna().to_numpy(dtype=float)
        cur_arr = pd.to_numeric(current_features[col], errors="coerce").dropna().to_numpy(dtype=float)
        if len(ref_arr) < 20 or len(cur_arr) < 20:
            continue
        psi = compute_psi(ref_arr, cur_arr)
        ks_stat, ks_p = ks_2samp(ref_arr, cur_arr)
        max_psi = max(max_psi, psi)
        if psi >= 0.25 or ks_p < 0.001:
            drifted_features.append(
                {
                    "feature": col,
                    "psi": round(psi, 4),
                    "ks_stat": round(float(ks_stat), 4),
                    "ks_p_value": round(float(ks_p), 6),
                }
            )

    # Prediction drift check
    pred_drift = {}
    if reference_signals and current_signals:
        for lbl in ("BUY", "SELL", "NO TRADE"):
            r_share = sum(1 for s in reference_signals if s == lbl) / len(reference_signals)
            c_share = sum(1 for s in current_signals if s == lbl) / len(current_signals)
            pred_drift[lbl] = {"reference_share": round(r_share, 4), "current_share": round(c_share, 4), "delta": round(c_share - r_share, 4)}

    degraded = False
    degradation_reason = None
    if live_win_rate is not None and expected_win_rate is not None:
        if expected_win_rate - live_win_rate >= 0.10:
            degraded = True
            degradation_reason = f"Live win rate ({live_win_rate:.2%}) dropped >=10% below validation expectation ({expected_win_rate:.2%})"

    retrain_recommended = (len(drifted_features) >= 5) or (max_psi >= 0.35) or degraded
    return {
        "feature_drift_count": len(drifted_features),
        "max_psi": round(max_psi, 4),
        "drifted_features": drifted_features[:10],
        "prediction_drift": pred_drift,
        "performance_degraded": degraded,
        "degradation_reason": degradation_reason,
        "retrain_recommended": retrain_recommended,
    }
