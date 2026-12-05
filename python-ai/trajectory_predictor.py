"""
Multi-Horizon Quantile Trajectory Predictor
===========================================
Generates strictly causal forward price trajectories (0, +3, +6, +10, +15 bars)
with empirical P20 / P50 / P80 uncertainty cones and market-structure waypoints.

Trained exclusively on strictly historical completed bars (t -> t + h <= latest_closed)
so live inference has zero future data leakage.
"""

import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

try:
    from lightgbm import LGBMRegressor
except Exception:
    LGBMRegressor = None

TRAJ_FEATURES = [
    "Dist_EMA9_ATR",
    "Dist_EMA20_ATR",
    "Dist_EMA50_ATR",
    "EMA_20_Slope",
    "EMA_50_Slope",
    "RSI_Norm",
    "MACD_Hist_ATR",
    "ATR_Expansion_Ratio",
    "ADX",
    "OFD_Delta",
    "Cum_OFD_ZScore",
    "ST_Fast_Dir",
    "VR_Ratio",
    "CLV",
    "Vol_Surge",
    "QEU_Net_Confluence",
]

HORIZONS = [3, 6, 10, 15]
_TRAJ_MODEL_CACHE: Dict[str, Dict[str, Any]] = {}
_TRAJ_CACHE_TTL_SEC = 45.0


def _fit_quantile_models(df_feat: pd.DataFrame) -> Dict[int, Dict[float, Any]]:
    """
    Fit fast causal LGBM quantile regressors (q = 0.20, 0.50, 0.80) per horizon h.
    Falls back to empirical ATR-scaled drift quantiles if LightGBM is unavailable or bars < 90.
    """
    models: Dict[int, Dict[float, Any]] = {}
    if df_feat is None or len(df_feat) < 90 or LGBMRegressor is None:
        return models

    work = df_feat.tail(700).reset_index(drop=True)
    cols = [c for c in TRAJ_FEATURES if c in work.columns]
    if len(cols) < 4:
        return models

    close_arr = work["close"].to_numpy(dtype=float)
    atr_arr = np.maximum(work["ATR"].to_numpy(dtype=float) if "ATR" in work.columns else (work["high"] - work["low"]).to_numpy(dtype=float), 1e-8)
    X_all = work[cols].replace([np.inf, -np.inf], 0.0).fillna(0.0).to_numpy(dtype=float)

    for h in HORIZONS:
        max_idx = len(work) - h - 1
        if max_idx < 45:
            continue
        X_train = X_all[:max_idx]
        y_atr = (close_arr[h : max_idx + h] - close_arr[:max_idx]) / atr_arr[:max_idx]
        y_atr = np.clip(y_atr, -8.0, 8.0)

        h_models: Dict[float, Any] = {"__cols__": cols}
        for q in (0.20, 0.50, 0.80):
            reg = LGBMRegressor(
                objective="quantile",
                alpha=q,
                n_estimators=40,
                max_depth=3,
                num_leaves=7,
                learning_rate=0.06,
                min_child_samples=15,
                subsample=0.85,
                reg_lambda=4.0,
                random_state=42,
                n_jobs=1,
                verbose=-1,
            )
            reg.fit(X_train, y_atr)
            h_models[q] = reg
        models[h] = h_models
    return models


def _empirical_fallback_quantiles(atr: float, close_p: float, qeu_net: float, h: int) -> Tuple[float, float, float]:
    """Square-root-of-time volatility envelope anchored by causal QEU drift."""
    drift_atr = float(np.clip(qeu_net * 0.45 * np.sqrt(h / 3.0), -2.5, 2.5))
    vol_band = 0.85 * np.sqrt(float(h))
    return drift_atr - vol_band, drift_atr, drift_atr + vol_band


def predict_projected_trajectory(
    df_feat: pd.DataFrame,
    symbol: str,
    timeframe: str,
    current_price: float,
    signal: str,
    confidence: float,
    atr_val: float,
    tp_price: Optional[float] = None,
    sl_price: Optional[float] = None,
    decimals: int = 2,
) -> Dict[str, Any]:
    """
    Build multi-horizon forward trajectory waypoints (0, +3, +6, +10, +15 bars)
    and uncertainty cone (P20 - P80) without look-ahead bias.
    """
    now = time.time()
    cache_key = f"{symbol.upper()}_{timeframe.lower()}"
    cached = _TRAJ_MODEL_CACHE.get(cache_key)
    if cached is None or (now - cached["ts"]) > _TRAJ_CACHE_TTL_SEC or abs(len(df_feat) - cached["n_bars"]) >= 5:
        q_models = _fit_quantile_models(df_feat)
        _TRAJ_MODEL_CACHE[cache_key] = {"ts": now, "n_bars": len(df_feat), "models": q_models}
    else:
        q_models = cached["models"]

    ep = float(current_price) if current_price > 0 else float(df_feat["close"].iloc[-1])
    safe_atr = max(float(atr_val), ep * 0.0004, 1e-6)
    last = df_feat.iloc[-1]
    qeu_net = float(last.get("QEU_Net_Confluence", 0.0))
    ha_streak = float(last.get("HA_Streak_Signed", 0.0))
    st_both = float(last.get("ST_Both_Dir", 0.0))
    eff_10 = float(last.get("Efficiency_Ratio_10", 0.0))
    sig_dir = 1.0 if signal == "BUY" else (-1.0 if signal == "SELL" else (1.0 if qeu_net >= 0 else -1.0))
    is_sustained_run = (st_both == sig_dir) and (ha_streak * sig_dir >= 2.0 or abs(qeu_net) >= 0.18 or eff_10 >= 0.30)

    # Target offset in ATR units
    default_tp_atr = 2.0
    tp_atr = abs(tp_price - ep) / safe_atr if (tp_price and tp_price > 0 and abs(tp_price - ep) > safe_atr * 0.3) else default_tp_atr
    sl_atr = abs(ep - sl_price) / safe_atr if (sl_price and sl_price > 0 and abs(ep - sl_price) > safe_atr * 0.2) else 1.2

    points: List[Dict[str, Any]] = [
        {"offset_bars": 0, "price": round(ep, decimals), "p20": round(ep, decimals), "p80": round(ep, decimals), "label": "EP"}
    ]

    labels = {3: "RETEST", 6: "TP1", 10: "MID", 15: "TP2"}
    for idx_h, h in enumerate(HORIZONS):
        hm = q_models.get(h)
        if hm and "__cols__" in hm:
            cols = hm["__cols__"]
            x_row = np.array([[float(last.get(c, 0.0)) for c in cols]], dtype=float)
            x_row = np.nan_to_num(x_row, nan=0.0, posinf=4.0, neginf=-4.0)
            q20_a = float(hm[0.20].predict(x_row)[0])
            q50_a = float(hm[0.50].predict(x_row)[0])
            q80_a = float(hm[0.80].predict(x_row)[0])
        else:
            q20_a, q50_a, q80_a = _empirical_fallback_quantiles(safe_atr, ep, qeu_net, h)

        # Sort quantiles cleanly to prevent quantile crossing
        q_lo, q_mid, q_hi = sorted([q20_a, q50_a, q80_a])

        # During continuous BUY/SELL trend runs keep trajectory monotonic & steady without counter-trend jags
        progress = ([0.28, 0.55, 0.80, 1.0] if is_sustained_run else [0.22, 0.55, 0.78, 1.0])[idx_h]
        if h == 3 and not is_sustained_run:
            retest_pull = sig_dir * 0.22 * tp_atr - sig_dir * 0.28
            target_a = 0.55 * q_mid + 0.45 * retest_pull
        else:
            struct_target = sig_dir * (tp_atr * progress)
            w_struct = 0.65 if is_sustained_run else 0.50
            target_a = (1.0 - w_struct) * q_mid + w_struct * struct_target

        # Guarantee center projection stays strictly inside [q_lo, q_hi] envelope
        target_a = float(np.clip(target_a, q_lo, q_hi))
        p_center = round(ep + target_a * safe_atr, decimals)
        p_low = round(ep + q_lo * safe_atr, decimals)
        p_high = round(ep + q_hi * safe_atr, decimals)
        points.append({
            "offset_bars": h,
            "price": p_center,
            "p20": min(p_low, p_high),
            "p80": max(p_low, p_high),
            "label": labels.get(h, f"+{h}"),
        })

    alt_sl_price = round(ep - sig_dir * sl_atr * safe_atr, decimals)
    alt_sl_points = [
        {"offset_bars": 0, "price": round(ep, decimals)},
        {"offset_bars": 6, "price": alt_sl_price},
    ]

    # Breakout & Institutional Readiness HUD (purely observed indicators)
    in_sqz = bool(float(last.get("In_Squeeze", 0.0)) > 0 or float(last.get("BB_Breakout_Squeeze", 0.0)) > 0)
    liq_sweep = bool(float(last.get("BSL_Swept_20", 0.0)) > 0 or float(last.get("SSL_Swept_20", 0.0)) > 0)
    mom_up = bool(abs(float(last.get("MACD_Hist_ATR", 0.0))) > 0.12 and abs(float(last.get("RSI_Norm", 0.0))) > 0.10)
    struct_brk = bool(float(last.get("Higher_High_Lower_Low", 0.0)) != 0.0 or float(last.get("ST_Both_Dir", 0.0)) != 0.0)
    vol_conf = bool(float(last.get("Vol_Surge", 1.0)) >= 1.15)
    regime_str = str(last.get("market_regime", "RANGE"))
    if regime_str in ("BREAKOUT", "HIGH_VOLATILITY") and (in_sqz or vol_conf):
        regime_state = "EXPANSION"
    elif in_sqz:
        regime_state = "SQUEEZE_WATCH"
    elif regime_str in ("TREND_UP", "TREND_DOWN"):
        regime_state = "TREND"
    else:
        regime_state = "RANGE"

    return {
        "horizon_bars": [0, 3, 6, 10, 15],
        "direction": signal if signal in ("BUY", "SELL") else ("BUY" if sig_dir > 0 else "SELL"),
        "ep": round(ep, decimals),
        "points": points,
        "alt_sl_points": alt_sl_points,
        "regime_state": regime_state,
        "readiness_pct": round(float(confidence), 1),
        "conditions": {
            "compression_squeeze": in_sqz,
            "liquidity_sweep": liq_sweep,
            "momentum_buildup": mom_up,
            "structure_break": struct_brk,
            "volume_confirmation": vol_conf,
        },
        "disclaimer": "Probabilistic multi-horizon scenario corridor (not guaranteed timing)",
    }


def evaluate_multi_horizon_accuracy(df_feat: pd.DataFrame, horizons: Optional[List[int]] = None) -> Dict[int, Dict[str, float]]:
    """
    Out-of-sample walk-forward evaluation comparing single-bar (h=1) vs multi-horizon (h=3,6,10,15)
    directional accuracy and P20-P80 corridor coverage on the untouched tail 25%.
    """
    horizons = horizons or [1, 3, 6, 10, 15]
    if df_feat is None or len(df_feat) < 300 or LGBMRegressor is None:
        return {}

    cols = [c for c in TRAJ_FEATURES if c in df_feat.columns]
    X_all = df_feat[cols].replace([np.inf, -np.inf], 0.0).fillna(0.0).to_numpy(dtype=float)
    close_arr = df_feat["close"].to_numpy(dtype=float)
    atr_arr = np.maximum(df_feat["ATR"].to_numpy(dtype=float) if "ATR" in df_feat.columns else (df_feat["high"] - df_feat["low"]).to_numpy(dtype=float), 1e-8)

    results: Dict[int, Dict[str, float]] = {}
    for h in horizons:
        max_n = len(df_feat) - h - 1
        split = int(max_n * 0.75)
        if split < 100 or (max_n - split) < 30:
            continue
        y_all = (close_arr[h : max_n + h] - close_arr[:max_n]) / atr_arr[:max_n]
        X_tr, y_tr = X_all[:split], np.clip(y_all[:split], -8.0, 8.0)
        X_te, y_te = X_all[split:max_n], y_all[split:max_n]

        regs = {}
        for q in (0.20, 0.50, 0.80):
            r = LGBMRegressor(
                objective="quantile",
                alpha=q,
                n_estimators=55,
                max_depth=3,
                num_leaves=7,
                learning_rate=0.05,
                min_child_samples=25,
                subsample=0.85,
                reg_lambda=6.0,
                random_state=42,
                n_jobs=1,
                verbose=-1,
            )
            r.fit(X_tr, y_tr)
            regs[q] = r.predict(X_te)

        p20, p50, p80 = regs[0.20], regs[0.50], regs[0.80]
        lo = np.minimum(p20, p80)
        hi = np.maximum(p20, p80)
        dir_acc = float(np.mean(np.sign(p50) == np.sign(y_te)) * 100.0)
        strong_mask = np.abs(p50) >= np.quantile(np.abs(p50), 0.70)
        strong_acc = float(np.mean(np.sign(p50[strong_mask]) == np.sign(y_te[strong_mask])) * 100.0) if np.sum(strong_mask) > 5 else dir_acc
        coverage = float(np.mean((y_te >= lo) & (y_te <= hi)) * 100.0)
        results[h] = {
            "samples": int(len(y_te)),
            "overall_dir_acc_pct": round(dir_acc, 2),
            "top30_dir_acc_pct": round(strong_acc, 2),
            "p20_p80_coverage_pct": round(coverage, 2),
        }
    return results
