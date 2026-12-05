"""Causal multi-timeframe trend alignment without future candle leakage."""

from typing import Dict
import numpy as np
import pandas as pd


TF_DURATION_SEC: Dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
}


def compute_htf_trend_series(df: pd.DataFrame, tf_label: str) -> pd.DataFrame:
    """
    Summarize completed higher-timeframe trend direction, slope, and momentum.
    Crucial leakage prevention: a bar opened at T_open only finishes at T_open + duration(tf),
    so its features become available at close_available_time = T_open + duration(tf).
    """
    if df is None or df.empty or "timestamp" not in df.columns:
        return pd.DataFrame(columns=["available_ts", f"tf_{tf_label}_trend", f"tf_{tf_label}_ema_slope", f"tf_{tf_label}_rsi"])

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], utc=True)
    work = work.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last").reset_index(drop=True)

    c = pd.to_numeric(work["close"], errors="coerce").astype(float)
    h = pd.to_numeric(work["high"], errors="coerce").astype(float)
    l = pd.to_numeric(work["low"], errors="coerce").astype(float)
    prev_c = c.shift(1).fillna(c.iloc[0])
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr = np.maximum(tr.ewm(alpha=1.0 / 14.0, adjust=False).mean(), 1e-8)

    ema9 = c.ewm(span=9, adjust=False).mean()
    ema20 = c.ewm(span=20, adjust=False).mean()
    ema50 = c.ewm(span=50, adjust=False).mean()

    delta = c.diff().fillna(0.0)
    ag = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    al = (-delta).clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    rsi = 100.0 - (100.0 / (1.0 + ag / np.maximum(al, 1e-9)))

    trend = np.where((c > ema20) & (ema9 >= ema20) & (ema20 >= ema50), 1.0,
             np.where((c < ema20) & (ema9 <= ema20) & (ema20 <= ema50), -1.0,
             np.where(c > ema20, 0.5, -0.5)))

    duration_sec = TF_DURATION_SEC.get(tf_label.lower(), 300)
    # Bar opens at timestamp; completed bar closes at timestamp + duration_sec.
    # For 1m primary bars, bar at T_1m closes at T_1m + 60s. Using available_ts = timestamp + duration_sec - 60s
    # aligns completed HTF bar strictly with primary 1m bars at or after the HTF close!
    available_ts = work["timestamp"] + pd.to_timedelta(max(0, duration_sec - 60), unit="s")

    return pd.DataFrame(
        {
            "available_ts": available_ts,
            f"tf_{tf_label}_trend": trend.astype(float),
            f"tf_{tf_label}_ema_slope": ((ema20 - ema20.shift(3).fillna(ema20)) / atr).astype(float),
            f"tf_{tf_label}_rsi": rsi.astype(float),
        }
    )


def align_multi_timeframe_features(
    df_1m: pd.DataFrame,
    htf_frames: Dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """
    Merge 1m, 5m, 15m, 1h trend states strictly backward (zero look-ahead leakage).
    If an HTF dataframe is absent, derive causal resampled HTF bars from completed 1m bars.
    """
    work = df_1m.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], utc=True)
    work = work.sort_values("timestamp").reset_index(drop=True)

    # Primary 1m trend from already-computed 1m EMAs if present
    if "ema_9" in work.columns and "ema_20" in work.columns and "ema_50" in work.columns:
        c = pd.to_numeric(work["close"], errors="coerce").astype(float)
        work["tf_1m_trend"] = np.where(
            (c > work["ema_20"]) & (work["ema_9"] >= work["ema_20"]),
            1.0,
            np.where((c < work["ema_20"]) & (work["ema_9"] <= work["ema_20"]), -1.0, 0.0),
        )
    else:
        work["tf_1m_trend"] = 0.0

    for tf_label in ("5m", "15m", "1h"):
        htf_df = htf_frames.get(tf_label)
        if htf_df is None or htf_df.empty:
            rule = {"5m": "5min", "15m": "15min", "1h": "1h"}[tf_label]
            tmp = work[["timestamp", "open", "high", "low", "close"]].set_index("timestamp")
            htf_df = (
                tmp.resample(rule, label="left", closed="left")
                .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
                .dropna()
                .reset_index()
            )

        htf_summary = compute_htf_trend_series(htf_df, tf_label)
        if htf_summary.empty:
            work[f"tf_{tf_label}_trend"] = 0.0
            work[f"tf_{tf_label}_ema_slope"] = 0.0
            work[f"tf_{tf_label}_rsi"] = 50.0
            continue

        work = pd.merge_asof(
            work.sort_values("timestamp"),
            htf_summary.sort_values("available_ts"),
            left_on="timestamp",
            right_on="available_ts",
            direction="backward",
        )
        if "available_ts" in work.columns:
            work = work.drop(columns=["available_ts"])

        work[f"tf_{tf_label}_trend"] = work[f"tf_{tf_label}_trend"].fillna(0.0)
        work[f"tf_{tf_label}_ema_slope"] = work[f"tf_{tf_label}_ema_slope"].fillna(0.0)
        work[f"tf_{tf_label}_rsi"] = work[f"tf_{tf_label}_rsi"].fillna(50.0)

    work["mtf_trend_confluence"] = (
        work["tf_1m_trend"] + work["tf_5m_trend"] + work["tf_15m_trend"] + work["tf_1h_trend"]
    )
    return work

