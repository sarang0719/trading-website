"""FastAPI V2 Router for HTC Hybrid AI Trading Prediction Engine V2."""

import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import pandas as pd
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backtesting.engine import EventDrivenBacktester
from backtesting.execution import ExecutionAssumptions
from config import settings
from data.binance_collector.collector import BinanceBTCCollector
from data.mt5_collector.collector import MT5RemoteBridgeClient
from data.storage.market_repository import MarketParquetRepository
from data.validation.quality_checks import validate_and_normalize_candles
from ensemble.hybrid_engine import HybridEnsembleEngine
from features.feature_engine import FeaturePipelineV2
from monitoring.drift import evaluate_drift
from monitoring.model_registry import ModelRegistryManager
from paper_trading.simulator import PaperTradingSimulator
from training.train_hybrid import load_symbol_dataset, train_hybrid_v2


router = APIRouter()

_repo = MarketParquetRepository()
_binance = BinanceBTCCollector(repository=_repo)
_mt5_bridge = MT5RemoteBridgeClient(repository=_repo)
_registry = ModelRegistryManager()
_paper_sim = PaperTradingSimulator()
_latest_predictions: Dict[str, Dict[str, Any]] = {}
_backtest_history: List[Dict[str, Any]] = []
_engine_cache: Dict[str, HybridEnsembleEngine] = {}
_rate_buckets: Dict[str, List[float]] = defaultdict(list)


def _check_rate_limit(request: Request, max_per_min: int = 120) -> None:
    ip = request.client.host if request.client else "local"
    now = time.time()
    bucket = [t for t in _rate_buckets[ip] if now - t < 60.0]
    if len(bucket) >= max_per_min:
        raise HTTPException(status_code=429, detail="Rate limit exceeded for AI service")
    bucket.append(now)
    _rate_buckets[ip] = bucket


def _require_private_auth(x_api_key: Optional[str] = Header(default=None)) -> None:
    if settings.ai_api_key and x_api_key != settings.ai_api_key:
        raise HTTPException(status_code=401, detail="Unauthorized: invalid AI_SERVICE_API_KEY")


def _validate_symbol(symbol: str) -> str:
    sym = symbol.upper().strip()
    if sym not in {"BTCUSDT", "XAUUSD"}:
        raise HTTPException(status_code=400, detail="Supported symbols are strictly BTCUSDT and XAUUSD")
    return sym


def _validate_tf(timeframe: str) -> str:
    tf = timeframe.lower().strip()
    if tf not in {"1m", "5m", "15m", "1h"}:
        raise HTTPException(status_code=400, detail="Supported timeframes are 1m, 5m, 15m, 1h")
    return tf


def _get_engine(symbol: str, timeframe: str) -> Optional[HybridEnsembleEngine]:
    key = f"{symbol}_{timeframe}"
    if key in _engine_cache:
        return _engine_cache[key]
    eng = HybridEnsembleEngine.load(settings.saved_models_dir, symbol, timeframe)
    if eng is not None:
        _engine_cache[key] = eng
    return eng


class GeneratePredictionRequest(BaseModel):
    symbol: str = Field(..., examples=["BTCUSDT", "XAUUSD"])
    timeframe: str = Field(default="1m")
    record_paper_trade: bool = Field(default=True)


class RunBacktestRequest(BaseModel):
    symbol: str = Field(default="BTCUSDT")
    timeframe: str = Field(default="1m")
    limit: int = Field(default=2000, ge=200, le=20000)


class TrainV2Request(BaseModel):
    symbol: str = Field(default="BTCUSDT")
    timeframe: str = Field(default="1m")
    limit: int = Field(default=6000, ge=400, le=50000)
    tune_trials: int = Field(default=0, ge=0, le=30)
    epochs: int = Field(default=12, ge=3, le=50)


@router.get("/api/market/status")
def market_status(request: Request):
    _check_rate_limit(request)
    btc_quote = _binance.get_book_ticker("BTCUSDT")
    mt5_status = _mt5_bridge.get_status()
    btc_cached = _repo.load_raw_candles("BTCUSDT", "1m", limit=5)
    xau_cached = _repo.load_raw_candles("XAUUSD", "1m", limit=5)

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "real_orders_disabled": not settings.enable_automated_trading,
        "markets": {
            "BTCUSDT": {
                "source": "binance_public",
                "status": "LIVE" if btc_quote else ("DELAYED" if not btc_cached.empty else "UNAVAILABLE"),
                "live_quote_available": btc_quote is not None,
                "stored_1m_candles": len(_repo.load_raw_candles("BTCUSDT", "1m")),
            },
            "XAUUSD": {
                "source": "mt5_broker",
                "status": "LIVE" if mt5_status.get("connected") else ("STALE_CACHE" if not xau_cached.empty else "UNAVAILABLE"),
                "mt5_connected": bool(mt5_status.get("connected", False)),
                "broker_symbol": mt5_status.get("broker_symbol"),
                "error": mt5_status.get("error"),
                "stored_1m_candles": len(_repo.load_raw_candles("XAUUSD", "1m")),
            },
        },
    }


@router.get("/api/market/latest")
def market_latest(request: Request, symbol: str = Query(default="BTCUSDT")):
    _check_rate_limit(request)
    sym = _validate_symbol(symbol)
    if sym == "BTCUSDT":
        quote = _binance.get_book_ticker("BTCUSDT")
        if quote:
            return {**quote, "status": "LIVE"}
        return {
            "symbol": "BTCUSDT",
            "bid": None,
            "ask": None,
            "spread": None,
            "status": "UNAVAILABLE",
            "source": "binance_book_ticker",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    # XAUUSD: strictly genuine MT5 broker quote (never PAXGUSDT)
    mt5_q = _mt5_bridge.get_live_quote()
    if mt5_q:
        return {**mt5_q, "status": "LIVE"}
    return {
        "symbol": "XAUUSD",
        "bid": None,
        "ask": None,
        "spread": None,
        "status": "UNAVAILABLE",
        "source": "mt5_broker",
        "detail": "Windows MT5 collector offline or not configured; no synthetic or PAXGUSDT price substituted.",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/api/market/candles")
def market_candles(
    request: Request,
    symbol: str = Query(default="BTCUSDT"),
    timeframe: str = Query(default="1m"),
    limit: int = Query(default=300, ge=10, le=5000),
):
    _check_rate_limit(request)
    sym = _validate_symbol(symbol)
    tf = _validate_tf(timeframe)

    if sym == "BTCUSDT":
        df = _binance.fetch_historical_candles(timeframe=tf, limit=limit, persist=True)
        src = "binance_public"
    else:
        df = _mt5_bridge.fetch_candles(timeframe=tf, limit=limit)
        src = "mt5_broker"

    if df.empty:
        return {
            "symbol": sym,
            "timeframe": tf,
            "source": src,
            "data_quality_status": "UNAVAILABLE",
            "count": 0,
            "candles": [],
        }

    clean_df, report = validate_and_normalize_candles(df, symbol=sym, market=("CRYPTO" if sym == "BTCUSDT" else "METALS"), timeframe=tf, source=src)
    out = clean_df.tail(limit).copy()
    out["timestamp"] = pd.to_datetime(out["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "symbol": sym,
        "timeframe": tf,
        "source": src,
        "data_quality_status": report.quality_status,
        "missing_gaps_detected": report.missing_gaps_detected,
        "count": len(out),
        "candles": out.to_dict(orient="records"),
    }


@router.get("/api/prediction/latest")
def prediction_latest(
    request: Request,
    symbol: str = Query(default="BTCUSDT"),
    timeframe: str = Query(default="1m"),
):
    _check_rate_limit(request)
    sym = _validate_symbol(symbol)
    tf = _validate_tf(timeframe)
    key = f"{sym}_{tf}"
    if key not in _latest_predictions:
        return {
            "symbol": sym,
            "timeframe": tf,
            "signal": "NO TRADE",
            "status": "NO_PREDICTION_YET",
            "probabilities": {"buy": 0.0, "sell": 0.0, "no_trade": 1.0},
            "reason": ["No prediction generated yet for this symbol/timeframe"],
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    return _latest_predictions[key]


@router.post("/api/prediction/generate")
def prediction_generate(request: Request, req: GeneratePredictionRequest):
    _check_rate_limit(request)
    sym = _validate_symbol(req.symbol)
    tf = _validate_tf(req.timeframe)

    engine = _get_engine(sym, tf)
    if engine is None:
        raise HTTPException(
            status_code=503,
            detail=f"Hybrid V2 model for {sym} {tf} is not trained yet. Train via /api/models/train first.",
        )

    if sym == "BTCUSDT":
        frames = {
            t: _binance.fetch_historical_candles(timeframe=t, limit=(400 if t == tf else 200), persist=True)
            for t in ("1m", "5m", "15m", "1h")
        }
    else:
        frames = load_symbol_dataset(sym, timeframe=tf, limit=400, repo=_repo)
    df_primary = frames.get(tf, pd.DataFrame())
    if df_primary.empty or len(df_primary) < 80:
        raise HTTPException(
            status_code=503,
            detail=f"Insufficient live market candles for {sym} {tf} (got {len(df_primary)}).",
        )

    # Use completed candles only (drop potentially open trailing bar if live)
    df_completed = df_primary.iloc[:-1].copy() if len(df_primary) > 85 else df_primary.copy()
    htf_frames = {k: v for k, v in frames.items() if k != tf}

    spread_bps = settings.default_spread_bps.get(sym, 1.5)
    comm_bps = settings.default_commission_bps.get(sym, 4.0)
    pipe = FeaturePipelineV2(default_spread_bps=spread_bps, commission_bps=comm_bps)
    df_feat = pipe.transform(df_completed, htf_frames=htf_frames, drop_warmup=False, feature_columns=engine.feature_columns)

    pred = engine.predict_latest(df_feat)

    # Re-anchor actionable EP/TP/SL to live Bid/Ask ticker so AI prices match real-time market quote 1:1
    if pred.get("signal") in ("BUY", "SELL") and pred.get("entry_price") and pred.get("stop_loss") and pred.get("take_profit"):
        live_quote = _binance.get_book_ticker("BTCUSDT") if sym == "BTCUSDT" else _mt5_bridge.get_live_quote()
        if live_quote:
            live_px = float(live_quote["ask"] if pred["signal"] == "BUY" else live_quote["bid"])
            if live_px > 0:
                decimals = 2 if live_px >= 100 else 5
                old_ep = float(pred["entry_price"])
                sl_dist = abs(old_ep - float(pred["stop_loss"]))
                tp_dist = abs(float(pred["take_profit"]) - old_ep)
                pred["entry_price"] = round(live_px, decimals)
                pred["stop_loss"] = round(live_px - sl_dist if pred["signal"] == "BUY" else live_px + sl_dist, decimals)
                pred["take_profit"] = round(live_px + tp_dist if pred["signal"] == "BUY" else live_px - tp_dist, decimals)
                if live_quote.get("spread") is not None:
                    pred["spread"] = float(live_quote["spread"])
    pred["data_quality_status"] = str(df_completed["data_quality_status"].iloc[-1]) if "data_quality_status" in df_completed.columns else "OK"
    _latest_predictions[f"{sym}_{tf}"] = pred

    if req.record_paper_trade:
        _paper_sim.record_prediction(pred)

    return pred


@router.get("/api/models/status")
def models_status(request: Request):
    _check_rate_limit(request)
    return _registry.get_status()


@router.get("/api/models/metrics")
def models_metrics(request: Request, symbol: Optional[str] = Query(default=None)):
    _check_rate_limit(request)
    sym = _validate_symbol(symbol) if symbol else None
    return {"runs": _registry.get_latest_metrics(sym)}


@router.post("/api/models/rollback", dependencies=[Depends(_require_private_auth)])
def models_rollback(symbol: str = Query(...), timeframe: str = Query(default="1m")):
    sym = _validate_symbol(symbol)
    tf = _validate_tf(timeframe)
    restored = _registry.rollback(sym, tf)
    if not restored:
        raise HTTPException(status_code=404, detail=f"No previous approved model available for {sym} {tf}")
    _engine_cache.pop(f"{sym}_{tf}", None)
    return {"status": "rolled_back", "approved": restored}


@router.post("/api/models/train", dependencies=[Depends(_require_private_auth)])
def models_train(req: TrainV2Request):
    sym = _validate_symbol(req.symbol)
    tf = _validate_tf(req.timeframe)
    try:
        summary = train_hybrid_v2(
            symbol=sym,
            timeframe=tf,
            limit=req.limit,
            tune_trials=req.tune_trials,
            bilstm_epochs=req.epochs,
        )
        _engine_cache.pop(f"{sym}_{tf}", None)
        return summary
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get("/api/backtest/results")
def backtest_results(request: Request, symbol: Optional[str] = Query(default=None)):
    _check_rate_limit(request)
    if symbol:
        sym = _validate_symbol(symbol)
        return {"results": [r for r in reversed(_backtest_history) if r["symbol"] == sym]}
    return {"results": list(reversed(_backtest_history[-20:]))}


@router.post("/api/backtest/run", dependencies=[Depends(_require_private_auth)])
def backtest_run(request: Request, req: RunBacktestRequest):
    _check_rate_limit(request)
    sym = _validate_symbol(req.symbol)
    tf = _validate_tf(req.timeframe)
    engine = _get_engine(sym, tf)
    if engine is None:
        raise HTTPException(status_code=503, detail=f"Hybrid V2 model for {sym} {tf} is not trained yet.")

    frames = load_symbol_dataset(sym, timeframe=tf, limit=req.limit, repo=_repo)
    df_primary = frames.get(tf, pd.DataFrame())
    if df_primary.empty or len(df_primary) < 150:
        raise HTTPException(status_code=503, detail=f"Insufficient historical data for {sym} {tf}")

    htf_frames = {k: v for k, v in frames.items() if k != tf}
    spread_bps = settings.default_spread_bps.get(sym, 1.5)
    comm_bps = settings.default_commission_bps.get(sym, 4.0)
    pipe = FeaturePipelineV2(default_spread_bps=spread_bps, commission_bps=comm_bps)
    df_feat = pipe.transform(df_primary, htf_frames=htf_frames, drop_warmup=True, feature_columns=engine.feature_columns)

    preds_df = engine.predict_batch(df_feat)
    bt = EventDrivenBacktester(
        assumptions=ExecutionAssumptions(
            commission_bps=comm_bps,
            slippage_bps=settings.default_slippage_bps.get(sym, 1.0),
            default_spread_bps=spread_bps,
            tp_atr_mult=settings.tp_atr_mult,
            sl_atr_mult=settings.sl_atr_mult,
            max_holding_bars=settings.max_holding_bars,
        )
    )
    res = bt.run(df_feat, preds_df["signal"].tolist(), symbol=sym, timeframe=tf)
    res["run_timestamp"] = datetime.now(timezone.utc).isoformat()
    res["model_version"] = engine.model_version
    _backtest_history.append(res)
    return res


@router.get("/api/paper-trading/status")
def paper_trading_status(request: Request):
    _check_rate_limit(request)
    return _paper_sim.get_status()


@router.get("/api/paper-trading/signals")
def paper_trading_signals(request: Request, limit: int = Query(default=50, ge=1, le=200)):
    _check_rate_limit(request)
    return {"signals": _paper_sim.get_signals(limit=limit)}


@router.get("/api/paper-trading/performance")
def paper_trading_performance(request: Request):
    _check_rate_limit(request)
    return _paper_sim.get_performance()


@router.get("/api/monitoring/drift")
def monitoring_drift(
    request: Request,
    symbol: str = Query(default="BTCUSDT"),
    timeframe: str = Query(default="1m"),
):
    _check_rate_limit(request)
    sym = _validate_symbol(symbol)
    tf = _validate_tf(timeframe)
    engine = _get_engine(sym, tf)
    feat_df = _repo.load_processed_features(sym, tf, version="v2")
    if engine is None or feat_df.empty or len(feat_df) < 100:
        return {"symbol": sym, "timeframe": tf, "status": "INSUFFICIENT_DATA", "retrain_recommended": False}

    split = len(feat_df) // 2
    ref_df = feat_df.iloc[:split]
    cur_df = feat_df.iloc[split:]
    drift_res = evaluate_drift(ref_df, cur_df, engine.feature_columns)
    return {"symbol": sym, "timeframe": tf, **drift_res}

