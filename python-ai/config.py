"""Centralized configuration for HTC Hybrid AI Trading Prediction Engine V2."""

import os

# Prevent macOS OpenMP collision between PyTorch, XGBoost, and LightGBM
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

from dataclasses import dataclass, field
from typing import Dict, List


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


BASE_DIR = os.path.dirname(os.path.abspath(__file__))


@dataclass(frozen=True)
class Settings:
    # Service & Auth
    host: str = _env("PYTHON_HOST", "127.0.0.1")
    port: int = _env_int("PYTHON_PORT", 8009)
    ai_api_key: str = _env("AI_SERVICE_API_KEY", "")
    enable_automated_trading: bool = _env("ENABLE_AUTOMATED_TRADING", "false").lower() == "true"

    # Storage & Tracking
    data_dir: str = os.path.join(BASE_DIR, "data")
    parquet_dir: str = _env("HTC_PARQUET_DIR", os.path.join(BASE_DIR, "data", "parquet"))
    features_dir: str = os.path.join(_env("HTC_PARQUET_DIR", os.path.join(BASE_DIR, "data", "parquet")), "features")
    saved_models_dir: str = _env("HTC_SAVED_MODELS_DIR", os.path.join(BASE_DIR, "saved_models"))
    mlflow_tracking_uri: str = _env("MLFLOW_TRACKING_URI", f"file:{os.path.join(BASE_DIR, 'mlruns')}")

    # MT5 Windows Collector (Real Broker XAUUSD)
    mt5_collector_url: str = _env("MT5_COLLECTOR_URL", "http://127.0.0.1:8010")
    mt5_collector_api_key: str = _env("MT5_COLLECTOR_API_KEY", "")
    mt5_gold_candidates: List[str] = field(
        default_factory=lambda: [
            s.strip()
            for s in _env("MT5_GOLD_SYMBOLS", "XAUUSD,XAUUSDm,GOLD,XAUUSD.raw,XAUUSD.a").split(",")
            if s.strip()
        ]
    )

    # Binance Public Market Data (BTCUSDT only)
    binance_rest_hosts: List[str] = field(
        default_factory=lambda: [
            _env("BINANCE_REST_BASE", "https://api.binance.com"),
            "https://api3.binance.com",
            "https://api1.binance.com",
            "https://data-api.binance.vision",
        ]
    )
    binance_ws_base: str = _env("BINANCE_WS_BASE", "wss://stream.binance.com:9443")

    # Supported symbols & timeframes
    supported_symbols: List[str] = field(default_factory=lambda: ["XAUUSD", "BTCUSDT"])
    primary_timeframe: str = "1m"
    confirmation_timeframes: List[str] = field(default_factory=lambda: ["5m", "15m", "1h"])
    all_timeframes: List[str] = field(default_factory=lambda: ["1m", "5m", "15m", "1h"])

    # Cost assumptions (used when live spread is unavailable in historical backtest)
    default_spread_bps: Dict[str, float] = field(
        default_factory=lambda: {"BTCUSDT": 1.0, "XAUUSD": 2.0}
    )
    default_commission_bps: Dict[str, float] = field(
        default_factory=lambda: {"BTCUSDT": 4.0, "XAUUSD": 1.0}
    )
    default_slippage_bps: Dict[str, float] = field(
        default_factory=lambda: {"BTCUSDT": 1.0, "XAUUSD": 1.0}
    )

    # Selective prediction thresholds (defaults before validation freeze)
    no_trade_threshold: float = _env_float("AI_NO_TRADE_THRESHOLD", 0.55)
    candidate_threshold: float = _env_float("AI_CANDIDATE_THRESHOLD", 0.65)
    high_conf_threshold: float = _env_float("AI_HIGH_CONF_THRESHOLD", 0.75)

    # Triple-barrier defaults
    tp_atr_mult: float = _env_float("TB_TP_ATR_MULT", 1.8)
    sl_atr_mult: float = _env_float("TB_SL_ATR_MULT", 1.2)
    max_holding_bars: int = _env_int("TB_MAX_HOLDING_BARS", 10)


settings = Settings()
os.makedirs(settings.parquet_dir, exist_ok=True)
os.makedirs(settings.features_dir, exist_ok=True)
os.makedirs(settings.saved_models_dir, exist_ok=True)
