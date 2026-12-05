"""
Hybrid AI Ensemble Engine V2:
Combines XGBoost + LightGBM + BiLSTM calibrated probabilities with market regime,
multi-timeframe confirmation, spread/cost validation, and optional validation meta-model.
"""

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss

from ensemble.calibration import ProbabilityCalibrator
from ensemble.confidence_filter import ConfidenceFilterConfig, evaluate_signal_gate
from models.bilstm_model import BiLSTMTradingModel
from models.lightgbm_model import LightGBMTradingModel
from models.xgboost_model import XGBoostTradingModel


CLASS_TO_NAME = {0: "NO TRADE", 1: "BUY", 2: "SELL"}


class HybridEnsembleEngine:
    def __init__(
        self,
        symbol: str,
        timeframe: str = "1m",
        weights: Tuple[float, float, float] = (0.40, 0.35, 0.25),
        filter_config: Optional[ConfidenceFilterConfig] = None,
        model_version: str = "hybrid-v2",
    ):
        self.symbol = symbol.upper()
        self.timeframe = timeframe.lower()
        self.weights = weights  # (xgb, lgbm, bilstm)
        self.filter_config = filter_config or ConfidenceFilterConfig()
        self.model_version = model_version

        self.xgb_model: Optional[XGBoostTradingModel] = None
        self.lgbm_model: Optional[LightGBMTradingModel] = None
        self.bilstm_model: Optional[BiLSTMTradingModel] = None
        self.meta_model: Optional[LogisticRegression] = None
        self.use_meta_model: bool = False
        self.calibrator = ProbabilityCalibrator(method="auto")
        self.frozen_actionable_threshold: float = self.filter_config.candidate_threshold
        self.feature_columns: List[str] = []

    def combine_raw_probabilities(
        self,
        p_xgb: np.ndarray,
        p_lgbm: np.ndarray,
        p_bilstm: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        w_x, w_l, w_b = self.weights
        if p_bilstm is None:
            tot = w_x + w_l
            raw = (w_x / tot) * p_xgb + (w_l / tot) * p_lgbm
        else:
            tot = w_x + w_l + w_b
            raw = (w_x / tot) * p_xgb + (w_l / tot) * p_lgbm + (w_b / tot) * p_bilstm
        row_sums = np.sum(raw, axis=1, keepdims=True)
        return raw / np.maximum(row_sums, 1e-9)

    def fit_calibration_and_threshold(
        self,
        X_val: pd.DataFrame,
        y_val: np.ndarray,
        df_val_full: pd.DataFrame,
        try_meta_model: bool = True,
    ) -> Dict[str, Any]:
        """
        Use validation split ONLY to:
          1. Optimize blend weights or optional meta-learner.
          2. Fit sigmoid/isotonic probability calibration.
          3. Select and freeze actionable confidence threshold.
        """
        assert self.xgb_model is not None and self.lgbm_model is not None
        p_xgb = self.xgb_model.predict_proba(X_val)
        p_lgbm = self.lgbm_model.predict_proba(X_val)
        p_bilstm = self.bilstm_model.predict_proba(X_val) if self.bilstm_model is not None else None

        # Search validation weights on 5-point simplex if all 3 models are present
        if p_bilstm is not None:
            best_loss = float("inf")
            best_w = self.weights
            for wx in (0.30, 0.40, 0.50):
                for wl in (0.25, 0.35, 0.45):
                    wb = round(1.0 - wx - wl, 2)
                    if wb < 0.10 or wb > 0.45:
                        continue
                    cand = wx * p_xgb + wl * p_lgbm + wb * p_bilstm
                    cand = cand / np.maximum(cand.sum(axis=1, keepdims=True), 1e-9)
                    ll = float(log_loss(y_val, np.clip(cand, 1e-6, 1.0), labels=[0, 1, 2]))
                    if ll < best_loss:
                        best_loss = ll
                        best_w = (wx, wl, wb)
            self.weights = best_w

        blended_val = self.combine_raw_probabilities(p_xgb, p_lgbm, p_bilstm)
        blend_loss = float(log_loss(y_val, np.clip(blended_val, 1e-6, 1.0), labels=[0, 1, 2]))

        # Optional stacked logistic meta-model trained only on out-of-sample validation features
        self.use_meta_model = False
        if try_meta_model and p_bilstm is not None and len(X_val) >= 200 and len(np.unique(y_val)) == 3:
            meta_X = np.hstack([p_xgb, p_lgbm, p_bilstm])
            split_m = len(meta_X) // 2
            meta = LogisticRegression(C=0.5, class_weight="balanced", max_iter=1000)
            meta.fit(meta_X[:split_m], y_val[:split_m])
            meta_probs = meta.predict_proba(meta_X[split_m:])
            meta_loss = float(log_loss(y_val[split_m:], np.clip(meta_probs, 1e-6, 1.0), labels=[0, 1, 2]))
            blend_half_loss = float(log_loss(y_val[split_m:], np.clip(blended_val[split_m:], 1e-6, 1.0), labels=[0, 1, 2]))
            meta_pred_cls = np.argmax(meta_probs, axis=1)
            meta_non_degenerate = (
                int(np.sum(meta_pred_cls == 1)) >= 15 and int(np.sum(meta_pred_cls == 2)) >= 15
            )
            if meta_non_degenerate and meta_loss < blend_half_loss - 0.005:
                self.meta_model = meta
                self.use_meta_model = True
                blended_val = meta.predict_proba(meta_X)

        self.calibrator.fit(blended_val, y_val)
        cal_probs = self.calibrator.transform(blended_val)

        # Select actionable threshold on validation data ONLY (optimizing directional precision & coverage)
        best_thr = self.filter_config.candidate_threshold
        best_score = -1.0
        for thr in (0.42, 0.45, 0.48, 0.52, 0.56, 0.60, 0.64):
            dir_probs = np.maximum(cal_probs[:, 1], cal_probs[:, 2])
            dir_preds = np.where(cal_probs[:, 1] >= cal_probs[:, 2], 1, 2)
            cond_edge = dir_probs / np.maximum(cal_probs[:, 1] + cal_probs[:, 2], 1e-6)
            sel = (dir_probs >= thr) & (cond_edge >= self.filter_config.min_conditional_edge) & (np.argmax(cal_probs, axis=1) != 0)
            cov = float(np.mean(sel))
            if cov >= 0.04 and int(np.sum(sel)) >= 20:
                acc = float(np.mean(dir_preds[sel] == y_val[sel]))
                score = acc + 0.05 * min(cov, 0.25)
                if score > best_score:
                    best_score = score
                    best_thr = thr

        self.frozen_actionable_threshold = best_thr
        return {
            "weights": list(self.weights),
            "use_meta_model": self.use_meta_model,
            "calibration_method": self.calibrator.selected_method,
            "val_log_losses": self.calibrator.val_log_losses,
            "blend_val_log_loss": round(blend_loss, 6),
            "frozen_actionable_threshold": self.frozen_actionable_threshold,
        }

    def predict_batch(self, df_features: pd.DataFrame) -> pd.DataFrame:
        """Vectorized batch inference returning raw/calibrated probs, per-model signals, and filtered signal."""
        assert self.xgb_model is not None and self.lgbm_model is not None
        X = df_features[self.feature_columns]
        p_xgb = self.xgb_model.predict_proba(X)
        p_lgbm = self.lgbm_model.predict_proba(X)
        p_bilstm = self.bilstm_model.predict_proba(X) if self.bilstm_model is not None else None

        if self.use_meta_model and self.meta_model is not None and p_bilstm is not None:
            raw_blend = self.meta_model.predict_proba(np.hstack([p_xgb, p_lgbm, p_bilstm]))
        else:
            raw_blend = self.combine_raw_probabilities(p_xgb, p_lgbm, p_bilstm)

        cal_probs = self.calibrator.transform(raw_blend)
        regimes = df_features.get("market_regime", pd.Series("uncertain", index=df_features.index)).astype(str).tolist()
        mtf_vals = pd.to_numeric(df_features.get("mtf_trend_confluence", pd.Series(0.0, index=df_features.index)), errors="coerce").fillna(0.0).to_numpy()
        spread_atr_vals = pd.to_numeric(df_features.get("spread_to_atr", pd.Series(0.05, index=df_features.index)), errors="coerce").fillna(0.05).to_numpy()
        atr_vals = pd.to_numeric(df_features.get("atr_14", pd.Series(1.0, index=df_features.index)), errors="coerce").fillna(1.0).to_numpy()
        spread_vals = pd.to_numeric(df_features.get("spread", pd.Series(0.0, index=df_features.index)), errors="coerce").fillna(0.0).to_numpy()

        signals: List[str] = []
        tiers: List[str] = []
        reasons_col: List[List[str]] = []

        for i in range(len(df_features)):
            votes = {
                "xgboost": CLASS_TO_NAME[int(np.argmax(p_xgb[i]))],
                "lightgbm": CLASS_TO_NAME[int(np.argmax(p_lgbm[i]))],
            }
            if p_bilstm is not None:
                votes["bilstm"] = CLASS_TO_NAME[int(np.argmax(p_bilstm[i]))]

            sig, tier, rsn = evaluate_signal_gate(
                p_buy=float(cal_probs[i, 1]),
                p_sell=float(cal_probs[i, 2]),
                p_no_trade=float(cal_probs[i, 0]),
                market_regime=regimes[i],
                model_votes=votes,
                mtf_confluence=float(mtf_vals[i]),
                spread_to_atr=float(spread_atr_vals[i]),
                atr=float(atr_vals[i]),
                spread=float(spread_vals[i]),
                cfg=self.filter_config,
                min_actionable_prob=self.frozen_actionable_threshold,
            )
            signals.append(sig)
            tiers.append(tier)
            reasons_col.append(rsn)

        return pd.DataFrame(
            {
                "prob_no_trade": cal_probs[:, 0],
                "prob_buy": cal_probs[:, 1],
                "prob_sell": cal_probs[:, 2],
                "xgb_signal": [CLASS_TO_NAME[int(i)] for i in np.argmax(p_xgb, axis=1)],
                "lgbm_signal": [CLASS_TO_NAME[int(i)] for i in np.argmax(p_lgbm, axis=1)],
                "bilstm_signal": [CLASS_TO_NAME[int(i)] for i in np.argmax(p_bilstm, axis=1)] if p_bilstm is not None else ["N/A"] * len(df_features),
                "signal": signals,
                "confidence_tier": tiers,
                "reasons": reasons_col,
            },
            index=df_features.index,
        )

    def predict_latest(self, df_features: pd.DataFrame) -> Dict[str, Any]:
        """Generate structured Section 9 V2 prediction payload from latest completed candle."""
        if df_features.empty:
            raise ValueError("Cannot generate prediction from empty feature DataFrame")

        batch_res = self.predict_batch(df_features)
        last_row = df_features.iloc[-1]
        last_pred = batch_res.iloc[-1]

        sig = str(last_pred["signal"])
        p_buy = round(float(last_pred["prob_buy"]), 4)
        p_sell = round(float(last_pred["prob_sell"]), 4)
        p_nt = round(float(last_pred["prob_no_trade"]), 4)

        close_px = float(last_row.get("close", 0.0))
        spread = float(last_row.get("spread", 0.0))
        atr = float(last_row.get("atr_14", 0.0))
        half_sp = spread / 2.0

        entry_price: Optional[float] = None
        stop_loss: Optional[float] = None
        take_profit: Optional[float] = None
        expected_hold_min: Optional[int] = None

        if sig in ("BUY", "SELL") and close_px > 0 and atr > 0:
            decimals = 2 if close_px >= 100 else 5
            if sig == "BUY":
                entry_price = round(close_px + half_sp, decimals)
                stop_loss = round(entry_price - self.filter_config.sl_atr_mult * atr, decimals)
                take_profit = round(entry_price + self.filter_config.tp_atr_mult * atr, decimals)
            else:
                entry_price = round(close_px - half_sp, decimals)
                stop_loss = round(entry_price + self.filter_config.sl_atr_mult * atr, decimals)
                take_profit = round(entry_price - self.filter_config.tp_atr_mult * atr, decimals)
            tf_min = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}.get(self.timeframe, 1)
            expected_hold_min = tf_min * 6

        ts_val = last_row.get("timestamp")
        ts_iso = (
            pd.to_datetime(ts_val, utc=True).isoformat()
            if ts_val is not None
            else datetime.now(timezone.utc).isoformat()
        )

        X_last = df_features[self.feature_columns].iloc[-1:]
        p_x = self.xgb_model.predict_proba(X_last)[0] if self.xgb_model else [1.0, 0.0, 0.0]
        p_l = self.lgbm_model.predict_proba(X_last)[0] if self.lgbm_model else [1.0, 0.0, 0.0]
        p_b = self.bilstm_model.predict_proba(df_features[self.feature_columns]).iloc[-1] if False else (
            self.bilstm_model.predict_proba(df_features[self.feature_columns])[-1] if self.bilstm_model else [1.0, 0.0, 0.0]
        )

        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "signal": sig,
            "confidence_tier": str(last_pred["confidence_tier"]),
            "probabilities": {
                "buy": p_buy,
                "sell": p_sell,
                "no_trade": p_nt,
            },
            "models": {
                "xgboost": {
                    "signal": str(last_pred["xgb_signal"]),
                    "probabilities": {"no_trade": round(float(p_x[0]), 4), "buy": round(float(p_x[1]), 4), "sell": round(float(p_x[2]), 4)},
                },
                "lightgbm": {
                    "signal": str(last_pred["lgbm_signal"]),
                    "probabilities": {"no_trade": round(float(p_l[0]), 4), "buy": round(float(p_l[1]), 4), "sell": round(float(p_l[2]), 4)},
                },
                "bilstm": {
                    "signal": str(last_pred["bilstm_signal"]),
                    "probabilities": {"no_trade": round(float(p_b[0]), 4), "buy": round(float(p_b[1]), 4), "sell": round(float(p_b[2]), 4)},
                },
            },
            "market_regime": str(last_row.get("market_regime", "uncertain")),
            "entry_price": entry_price,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "spread": round(spread, 5) if spread > 0 else None,
            "expected_holding_minutes": expected_hold_min,
            "model_version": self.model_version,
            "timestamp": ts_iso,
            "reason": list(last_pred["reasons"]),
        }

    def save(self, directory: str) -> str:
        os.makedirs(directory, exist_ok=True)
        prefix = f"{self.symbol}_{self.timeframe}_v2"
        if self.xgb_model:
            self.xgb_model.save(directory, prefix)
        if self.lgbm_model:
            self.lgbm_model.save(directory, prefix)
        if self.bilstm_model:
            self.bilstm_model.save(directory, prefix)

        cal_path = os.path.join(directory, f"{prefix}_hybrid_cal.pkl")
        joblib.dump(
            {
                "calibrator": self.calibrator,
                "meta_model": self.meta_model,
                "use_meta_model": self.use_meta_model,
            },
            cal_path,
            compress=3,
        )

        cfg_path = os.path.join(directory, f"{prefix}_hybrid_config.json")
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "symbol": self.symbol,
                    "timeframe": self.timeframe,
                    "model_version": self.model_version,
                    "weights": list(self.weights),
                    "frozen_actionable_threshold": self.frozen_actionable_threshold,
                    "calibration_method": self.calibrator.selected_method,
                    "feature_columns": self.feature_columns,
                    "filter_config": self.filter_config.__dict__,
                },
                f,
                indent=2,
            )
        return cfg_path

    @classmethod
    def load(cls, directory: str, symbol: str, timeframe: str = "1m") -> Optional["HybridEnsembleEngine"]:
        prefix = f"{symbol.upper()}_{timeframe.lower()}_v2"
        cfg_path = os.path.join(directory, f"{prefix}_hybrid_config.json")
        cal_path = os.path.join(directory, f"{prefix}_hybrid_cal.pkl")
        if not os.path.exists(cfg_path):
            return None

        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        fcfg = ConfidenceFilterConfig(**cfg.get("filter_config", {}))
        inst = cls(
            symbol=cfg["symbol"],
            timeframe=cfg["timeframe"],
            weights=tuple(cfg.get("weights", [0.4, 0.35, 0.25])),
            filter_config=fcfg,
            model_version=cfg.get("model_version", "hybrid-v2"),
        )
        inst.frozen_actionable_threshold = float(cfg.get("frozen_actionable_threshold", 0.65))
        inst.feature_columns = list(cfg.get("feature_columns", []))
        inst.xgb_model = XGBoostTradingModel.load(directory, prefix)
        inst.lgbm_model = LightGBMTradingModel.load(directory, prefix)
        inst.bilstm_model = BiLSTMTradingModel.load(directory, prefix)

        if os.path.exists(cal_path):
            bundle = joblib.load(cal_path)
            inst.calibrator = bundle.get("calibrator", ProbabilityCalibrator())
            inst.meta_model = bundle.get("meta_model")
            inst.use_meta_model = bool(bundle.get("use_meta_model", False))

        if inst.xgb_model is None or inst.lgbm_model is None:
            return None
        return inst

