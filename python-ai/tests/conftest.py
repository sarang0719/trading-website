"""
Pytest configuration and deterministic synthetic market fixtures for unit tests ONLY.
Synthetic data in this file is strictly for verifying pipeline mechanics, leakage guards,
and broker/collector mocking — never for reporting live or historical model accuracy.
"""

import os
import sys

# Prevent macOS OpenMP collision between PyTorch, XGBoost, and LightGBM
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import numpy as np
import pandas as pd
import pytest

PYTHON_AI_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PYTHON_AI_ROOT not in sys.path:
    sys.path.insert(0, PYTHON_AI_ROOT)


def make_synthetic_ohlcv(
    n_bars: int = 500,
    start_ts: str = "2026-01-01T00:00:00Z",
    freq: str = "1min",
    base_price: float = 50000.0,
    volatility: float = 40.0,
    drift: float = 0.5,
    seed: int = 42,
    spread: float = 2.0,
    symbol: str = "BTCUSDT",
    market: str = "CRYPTO",
    timeframe: str = "1m",
    source: str = "unit_test_fixture",
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    timestamps = pd.date_range(start=start_ts, periods=n_bars, freq=freq, tz="UTC")
    noise = rng.normal(loc=drift, scale=volatility, size=n_bars)
    close = np.maximum(base_price + np.cumsum(noise), 10.0)
    open_px = np.concatenate([[close[0]], close[:-1]])
    wick_up = np.abs(rng.normal(loc=volatility * 0.4, scale=volatility * 0.2, size=n_bars))
    wick_dn = np.abs(rng.normal(loc=volatility * 0.4, scale=volatility * 0.2, size=n_bars))
    high = np.maximum(open_px, close) + wick_up
    low = np.minimum(open_px, close) - wick_dn
    vol = rng.uniform(50.0, 500.0, size=n_bars)

    return pd.DataFrame(
        {
            "symbol": symbol,
            "market": market,
            "timeframe": timeframe,
            "timestamp": timestamps,
            "open": open_px,
            "high": high,
            "low": low,
            "close": close,
            "tick_volume": vol,
            "volume": vol,
            "spread": spread,
            "source": source,
            "data_quality_status": "OK",
        }
    )


@pytest.fixture
def synthetic_1m_df() -> pd.DataFrame:
    return make_synthetic_ohlcv(n_bars=600, timeframe="1m")


@pytest.fixture
def synthetic_htf_frames(synthetic_1m_df: pd.DataFrame) -> dict:
    df = synthetic_1m_df.set_index("timestamp")
    out = {}
    for tf, rule in [("5m", "5min"), ("15m", "15min"), ("1h", "1h")]:
        res = (
            df.resample(rule)
            .agg(
                {
                    "open": "first",
                    "high": "max",
                    "low": "min",
                    "close": "last",
                    "tick_volume": "sum",
                    "volume": "sum",
                    "spread": "mean",
                }
            )
            .dropna()
            .reset_index()
        )
        res["symbol"] = "BTCUSDT"
        res["market"] = "CRYPTO"
        res["timeframe"] = tf
        res["source"] = "unit_test_fixture"
        res["data_quality_status"] = "OK"
        out[tf] = res
    return out
