"""
End-to-end leak-free V2 training orchestrator for BTCUSDT and XAUUSD:
  1. Loads raw OHLCV data (Binance BTCUSDT or MT5 XAUUSD Parquet/collector — never PAXGUSDT for XAUUSD).
  2. Builds causal V2 technical + multi-timeframe + regime features.
  3. Applies cost-aware triple-barrier labeling.
  4. Splits chronologically with purging & embargo (Train / Val / Untouched Test).
  5. Trains XGBoost, LightGBM, BiLSTM independently (+ optional Transformer comparison).
  6. Fits validation-only probability calibration & freezes confidence thresholds.
  7. Evaluates frozen hybrid ensemble on untouched test set + backtest.
  8. Logs to MLflow and updates rollback-safe Model Registry.
"""

import argparse
import os
from config import settings  # noqa: E402 (sets OpenMP guards before numpy/torch/xgboost)
from typing import Any, Dict, List, Optional
import pandas as pd

from data.binance_collector.collector import BinanceBTCCollector
from data.mt5_collector.collector import MT5RemoteBridgeClient
from data.storage.market_repository import MarketParquetRepository
from ensemble.confidence_filter import ConfidenceFilterConfig
from ensemble.hybrid_engine import HybridEnsembleEngine
from features.feature_engine import FeaturePipelineV2
from labeling.triple_barrier import TripleBarrierConfig, apply_triple_barrier_labels
from models.transformer_model import ExperimentalTransformerModel
from monitoring.model_registry import ModelRegistryManager
from training.evaluation import evaluate_predictions_and_returns
from training.train_bilstm import train_bilstm
from training.train_lightgbm import train_lightgbm
from training.train_xgboost import train_xgboost
from training.walk_forward import purged_chronological_split


def load_symbol_dataset(
    symbol: str,
    timeframe: str = "1m",
    limit: int = 12000,
    repo: Optional[MarketParquetRepository] = None,
) -> Dict[str, pd.DataFrame]:
    """Load strictly isolated datasets per symbol across 1m, 5m, 15m, 1h."""
    sym = symbol.upper()
    store = repo or MarketParquetRepository()
    frames: Dict[str, pd.DataFrame] = {}

    if sym == "BTCUSDT":
        collector = BinanceBTCCollector(repository=store)
        for tf in ("1m", "5m", "15m", "1h"):
            tf_lim = limit if tf == timeframe.lower() else max(600, limit // 4)
            cached = store.load_raw_candles("BTCUSDT", tf, limit=tf_lim)
            if len(cached) >= int(tf_lim * 0.95):
                frames[tf] = cached
            else:
                frames[tf] = collector.fetch_historical_candles(timeframe=tf, limit=tf_lim, persist=True)
    elif sym == "XAUUSD":
        bridge = MT5RemoteBridgeClient(repository=store)
        for tf in ("1m", "5m", "15m", "1h"):
            tf_lim = limit if tf == timeframe.lower() else max(600, limit // 4)
            df_tf = bridge.fetch_candles(timeframe=tf, limit=tf_lim)
            frames[tf] = df_tf
    else:
        raise ValueError(f"Unsupported symbol '{symbol}'. Expected BTCUSDT or XAUUSD.")
    return frames


def train_hybrid_v2(
    symbol: str,
    timeframe: str = "1m",
    limit: int = 12000,
    tune_trials: int = 0,
    seq_lens: Optional[List[int]] = None,
    bilstm_epochs: int = 18,
    compare_transformer: bool = False,
    promote_if_valid: bool = True,
    frames_override: Optional[Dict[str, pd.DataFrame]] = None,
) -> Dict[str, Any]:
    sym = symbol.upper()
    tf = timeframe.lower()
    repo = MarketParquetRepository()
    frames = frames_override or load_symbol_dataset(sym, timeframe=tf, limit=limit, repo=repo)

    df_primary = frames.get(tf, pd.DataFrame())
    if df_primary.empty or len(df_primary) < 300:
        raise RuntimeError(
            f"Insufficient genuine market data for {sym} {tf} (rows={len(df_primary)}). "
            + ("Connect Windows MT5 collector for genuine XAUUSD data." if sym == "XAUUSD" else "")
        )

    spread_bps = settings.default_spread_bps.get(sym, 1.5)
    comm_bps = settings.default_commission_bps.get(sym, 4.0)
    slip_bps = settings.default_slippage_bps.get(sym, 1.0)

    htf_frames = {k: v for k, v in frames.items() if k != tf}
    pipe = FeaturePipelineV2(default_spread_bps=spread_bps, commission_bps=comm_bps)
    df_feat = pipe.transform(df_primary, htf_frames=htf_frames, drop_warmup=True)
    repo.save_processed_features(df_feat, sym, tf, version="v2")

    tb_cfg = TripleBarrierConfig(
        tp_atr_mult=settings.tp_atr_mult,
        sl_atr_mult=settings.sl_atr_mult,
        max_holding_bars=settings.max_holding_bars,
        commission_bps=comm_bps,
        slippage_bps=slip_bps,
        default_spread_bps=spread_bps,
    )
    df_labeled = apply_triple_barrier_labels(df_feat, tb_cfg)
    feature_cols = pipe.get_feature_columns(df_feat)

    split = purged_chronological_split(
        df_labeled,
        train_ratio=0.60,
        val_ratio=0.20,
        embargo_bars=tb_cfg.max_holding_bars,
    )

    X_train = df_labeled[feature_cols].iloc[split.train_idx]
    y_train = df_labeled["target"].iloc[split.train_idx].to_numpy(dtype=int)
    w_train = df_labeled["sample_weight"].iloc[split.train_idx].to_numpy(dtype=float)

    X_val = df_labeled[feature_cols].iloc[split.val_idx]
    y_val = df_labeled["target"].iloc[split.val_idx].to_numpy(dtype=int)

    X_test = df_labeled[feature_cols].iloc[split.test_idx]
    y_test = df_labeled["target"].iloc[split.test_idx].to_numpy(dtype=int)
    df_val = df_labeled.iloc[split.val_idx]
    df_test = df_labeled.iloc[split.test_idx]

    # Train 3 primary models independently (validation only for tuning/early-stopping)
    xgb_model, xgb_info = train_xgboost(X_train, y_train, X_val, y_val, sample_weight=w_train, tune_trials=tune_trials)
    lgbm_model, lgbm_info = train_lightgbm(X_train, y_train, X_val, y_val, sample_weight=w_train, tune_trials=tune_trials)

    seq_candidates = seq_lens or ([60] if len(X_val) >= 120 else [20])
    bilstm_model, bilstm_info = train_bilstm(
        X_train,
        y_train,
        X_val,
        y_val,
        seq_len_candidates=seq_candidates,
        epochs=bilstm_epochs,
    )

    transformer_comparison: Optional[Dict[str, Any]] = None
    if compare_transformer and len(X_val) > bilstm_model.seq_len + 10:
        trf = ExperimentalTransformerModel(seq_len=bilstm_model.seq_len, epochs=bilstm_epochs)
        trf.fit(X_train, y_train, X_val, y_val)
        transformer_comparison = {
            "bilstm_val_loss": bilstm_info["best_val_loss"],
            "bilstm_val_acc": bilstm_info["best_val_acc"],
            "transformer_val_loss": round(trf.best_val_loss, 5),
            "transformer_val_acc": round(trf.best_val_acc, 4),
            "retained_transformer": trf.best_val_loss < bilstm_info["best_val_loss"] - 0.005,
        }

    # Assemble Hybrid Ensemble + Validation Calibration + Frozen Threshold
    version_tag = f"hybrid-v2-{pd.Timestamp.now(tz='UTC').strftime('%Y%m%d%H%M%S')}"
    engine = HybridEnsembleEngine(
        symbol=sym,
        timeframe=tf,
        filter_config=ConfidenceFilterConfig(
            tp_atr_mult=tb_cfg.tp_atr_mult,
            sl_atr_mult=tb_cfg.sl_atr_mult,
        ),
        model_version=version_tag,
    )
    engine.feature_columns = feature_cols
    engine.xgb_model = xgb_model
    engine.lgbm_model = lgbm_model
    engine.bilstm_model = bilstm_model

    val_calibration_info = engine.fit_calibration_and_threshold(X_val, y_val, df_val)

    # Evaluate frozen model ONCE on strictly untouched Test Set
    test_preds_df = engine.predict_batch(df_test)
    long_ret_test = df_test["long_net_return"].to_numpy(dtype=float)
    short_ret_test = df_test["short_net_return"].to_numpy(dtype=float)

    test_metrics = evaluate_predictions_and_returns(
        y_true=y_test,
        signals=test_preds_df["signal"].tolist(),
        long_net_returns=long_ret_test,
        short_net_returns=short_ret_test,
    )

    # Individual model test comparison (logged for diagnostic transparency only)
    xgb_sig_test = [["NO TRADE", "BUY", "SELL"][i] for i in xgb_model.predict(X_test)]
    lgbm_sig_test = [["NO TRADE", "BUY", "SELL"][i] for i in lgbm_model.predict(X_test)]
    bilstm_sig_test = [["NO TRADE", "BUY", "SELL"][i] for i in bilstm_model.predict(X_test)]

    individual_test_metrics = {
        "xgboost": evaluate_predictions_and_returns(y_test, xgb_sig_test, long_ret_test, short_ret_test),
        "lightgbm": evaluate_predictions_and_returns(y_test, lgbm_sig_test, long_ret_test, short_ret_test),
        "bilstm": evaluate_predictions_and_returns(y_test, bilstm_sig_test, long_ret_test, short_ret_test),
    }

    # Persist model + feature schema + register in MLflow & ModelRegistry
    pipe_cfg_path = os.path.join(settings.saved_models_dir, f"{sym}_{tf}_v2_features_cfg.json")
    pipe.save_config(pipe_cfg_path, feature_cols)
    hybrid_cfg_path = engine.save(settings.saved_models_dir)

    registry = ModelRegistryManager()
    summary = {
        "symbol": sym,
        "timeframe": tf,
        "model_version": version_tag,
        "dataset": {
            "total_candles": len(df_primary),
            "labeled_rows": len(df_labeled),
            "train_rows": len(split.train_idx),
            "val_rows": len(split.val_idx),
            "test_rows": len(split.test_idx),
            "feature_count": len(feature_cols),
        },
        "validation": {
            "xgboost": xgb_info,
            "lightgbm": lgbm_info,
            "bilstm": bilstm_info,
            "calibration": val_calibration_info,
            "transformer_comparison": transformer_comparison,
        },
        "test_metrics": test_metrics,
        "individual_test_metrics": individual_test_metrics,
        "artifacts": {
            "hybrid_config": hybrid_cfg_path,
            "feature_config": pipe_cfg_path,
        },
    }
    registry.log_training_run(summary, promote_if_valid=promote_if_valid)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train HTC Hybrid AI V2 Engine")
    parser.add_argument("--symbol", default="BTCUSDT", choices=["BTCUSDT", "XAUUSD"])
    parser.add_argument("--timeframe", default="1m")
    parser.add_argument("--limit", type=int, default=12000)
    parser.add_argument("--tune-trials", type=int, default=0)
    parser.add_argument("--epochs", type=int, default=18)
    args = parser.parse_args()

    res = train_hybrid_v2(
        symbol=args.symbol,
        timeframe=args.timeframe,
        limit=args.limit,
        tune_trials=args.tune_trials,
        bilstm_epochs=args.epochs,
    )
    import json
    print(json.dumps(res, indent=2, default=str))
