"""Reusable V2 Feature Engineering Pipeline shared identically by training and live inference."""

import json
import os
from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from features.technical_indicators import compute_technical_indicators
from features.multi_timeframe import align_multi_timeframe_features
from features.market_regime import classify_market_regime


WARMUP_BARS = 60

RAW_AND_META_COLUMNS = {
    "symbol",
    "market",
    "timeframe",
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "tick_volume",
    "volume",
    "spread",
    "source",
    "data_quality_status",
    "market_regime",
    "ema_9",
    "ema_20",
    "ema_50",
    "ema_100",
    "ema_200",
    "atr_7",
    "atr_14",
    "volume_ma_20",
}


class FeaturePipelineV2:
    """Deterministic causal feature extractor with schema persistence for train/inference parity."""

    def __init__(
        self,
        default_spread_bps: float = 1.5,
        commission_bps: float = 4.0,
        warmup_bars: int = WARMUP_BARS,
    ):
        self.default_spread_bps = default_spread_bps
        self.commission_bps = commission_bps
        self.warmup_bars = warmup_bars

    def transform(
        self,
        df_primary: pd.DataFrame,
        htf_frames: Optional[Dict[str, pd.DataFrame]] = None,
        drop_warmup: bool = True,
        feature_columns: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        if df_primary is None or df_primary.empty:
            return pd.DataFrame()

        work = compute_technical_indicators(
            df_primary,
            default_spread_bps=self.default_spread_bps,
            commission_bps=self.commission_bps,
        )
        work = align_multi_timeframe_features(work, htf_frames or {})
        work = classify_market_regime(work)

        # Causal sanitization only (ffill forward in time, zero bfill to prevent future leakage)
        num_cols = work.select_dtypes(include=[np.number]).columns
        work[num_cols] = work[num_cols].replace([np.inf, -np.inf], np.nan).ffill().fillna(0.0)

        if drop_warmup and len(work) > self.warmup_bars + 20:
            work = work.iloc[self.warmup_bars:].reset_index(drop=True)

        if feature_columns is not None:
            for col in feature_columns:
                if col not in work.columns:
                    work[col] = 0.0

        return work

    @staticmethod
    def get_feature_columns(df: pd.DataFrame) -> List[str]:
        return [
            c
            for c in df.columns
            if c not in RAW_AND_META_COLUMNS and pd.api.types.is_numeric_dtype(df[c])
        ]

    def save_config(self, path: str, feature_columns: List[str]) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        payload = {
            "version": "v2",
            "default_spread_bps": self.default_spread_bps,
            "commission_bps": self.commission_bps,
            "warmup_bars": self.warmup_bars,
            "feature_columns": feature_columns,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    @classmethod
    def load_config(cls, path: str) -> Tuple["FeaturePipelineV2", List[str]]:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        pipe = cls(
            default_spread_bps=float(payload.get("default_spread_bps", 1.5)),
            commission_bps=float(payload.get("commission_bps", 4.0)),
            warmup_bars=int(payload.get("warmup_bars", WARMUP_BARS)),
        )
        return pipe, list(payload.get("feature_columns", []))

