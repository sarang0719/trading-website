"""Independently testable Market Regime Detection Engine."""

from typing import Dict
import numpy as np
import pandas as pd


REGIME_LABELS = [
    "strong_uptrend",
    "strong_downtrend",
    "sideways",
    "high_volatility",
    "low_volatility",
    "uncertain",
]

REGIME_TO_ID: Dict[str, int] = {name: i for i, name in enumerate(REGIME_LABELS)}


def classify_market_regime(df: pd.DataFrame) -> pd.DataFrame:
    """
    Classify market regime into one of:
      strong_uptrend, strong_downtrend, sideways, high_volatility, low_volatility, uncertain
    Uses ADX, ATR expansion, realized volatility, EMA alignment/slopes, and candle price action.
    """
    work = df.copy()
    n = len(work)
    if n == 0:
        work["market_regime"] = pd.Series(dtype=str)
        work["market_regime_id"] = pd.Series(dtype=int)
        return work

    adx = pd.to_numeric(work.get("adx_14", pd.Series(20.0, index=work.index)), errors="coerce").fillna(20.0).to_numpy(dtype=float)
    atr_exp = pd.to_numeric(work.get("atr_expansion", pd.Series(1.0, index=work.index)), errors="coerce").fillna(1.0).to_numpy(dtype=float)
    bb_width = pd.to_numeric(work.get("bb_width", pd.Series(0.01, index=work.index)), errors="coerce").fillna(0.01).to_numpy(dtype=float)
    ema20_slope = pd.to_numeric(work.get("ema_20_slope_atr", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).to_numpy(dtype=float)
    dist_ema20 = pd.to_numeric(work.get("dist_ema_20_atr", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).to_numpy(dtype=float)
    dist_ema50 = pd.to_numeric(work.get("dist_ema_50_atr", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).to_numpy(dtype=float)
    ema_spread = pd.to_numeric(work.get("ema_20_50_spread_atr", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).to_numpy(dtype=float)
    vol_ratio = pd.to_numeric(work.get("realized_vol_10", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).to_numpy(dtype=float)
    vol_base = pd.Series(vol_ratio).rolling(50, min_periods=5).median().bfill().fillna(1e-6).to_numpy(dtype=float)
    rel_rvol = vol_ratio / np.maximum(vol_base, 1e-6)

    is_high_vol = (atr_exp >= 1.75) | (rel_rvol >= 1.90)
    is_strong_up = (~is_high_vol) & (adx >= 24.0) & (ema_spread > 0.15) & (ema20_slope > 0.02) & (dist_ema20 > 0.0) & (dist_ema50 > 0.15)
    is_strong_down = (~is_high_vol) & (adx >= 24.0) & (ema_spread < -0.15) & (ema20_slope < -0.02) & (dist_ema20 < 0.0) & (dist_ema50 < -0.15)
    is_low_vol = (~is_high_vol) & (atr_exp <= 0.72) & (adx < 18.0) & (bb_width < np.nanpercentile(bb_width, 35) if n > 20 else bb_width < 0.005)
    is_sideways = (~is_high_vol) & (~is_strong_up) & (~is_strong_down) & (~is_low_vol) & (adx < 20.0) & (np.abs(ema20_slope) < 0.08)

    conditions = [is_high_vol, is_strong_up, is_strong_down, is_low_vol, is_sideways]
    choices = ["high_volatility", "strong_uptrend", "strong_downtrend", "low_volatility", "sideways"]
    regime = np.select(conditions, choices, default="uncertain")

    work["market_regime"] = regime
    work["market_regime_id"] = pd.Series(regime).map(REGIME_TO_ID).fillna(REGIME_TO_ID["uncertain"]).astype(int).to_numpy()
    work["regime_is_tradeable"] = np.isin(regime, ["strong_uptrend", "strong_downtrend", "uncertain"]).astype(float)
    work["regime_is_high_vol"] = is_high_vol.astype(float)
    work["regime_is_sideways"] = is_sideways.astype(float)
    return work

