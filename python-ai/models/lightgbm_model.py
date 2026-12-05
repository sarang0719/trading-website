"""Model 2: 3-Class LightGBM Classifier with chronological early stopping & regularization."""

import json
import os
from typing import Any, Dict, List, Optional
import joblib
import numpy as np
import pandas as pd
import lightgbm as lgb
from lightgbm import LGBMClassifier
from sklearn.utils.class_weight import compute_sample_weight


class LightGBMTradingModel:
    def __init__(self, params: Optional[Dict[str, Any]] = None):
        default_params: Dict[str, Any] = {
            "objective": "multiclass",
            "num_class": 3,
            "n_estimators": 500,
            "learning_rate": 0.03,
            "num_leaves": 23,
            "max_depth": 5,
            "min_child_samples": 40,
            "subsample": 0.8,
            "colsample_bytree": 0.75,
            "reg_alpha": 1.5,
            "reg_lambda": 5.0,
            "random_state": 42,
            "n_jobs": 1,
            "verbose": -1,
        }
        if params:
            default_params.update(params)
        self.params = default_params
        self.model = LGBMClassifier(**self.params)
        self.feature_columns: List[str] = []

    def fit(
        self,
        X_train: pd.DataFrame,
        y_train: np.ndarray,
        X_val: pd.DataFrame,
        y_val: np.ndarray,
        sample_weight: Optional[np.ndarray] = None,
    ) -> "LightGBMTradingModel":
        self.feature_columns = list(X_train.columns)
        bal_w = compute_sample_weight("balanced", y_train)
        fit_w = bal_w * sample_weight if sample_weight is not None else bal_w

        X_tr = X_train[self.feature_columns]
        X_va = X_val[self.feature_columns]

        self.model.fit(
            X_tr,
            y_train.astype(int),
            sample_weight=fit_w,
            eval_set=[(X_va, y_val.astype(int))],
            eval_metric="multi_logloss",
            callbacks=[lgb.early_stopping(stopping_rounds=35, verbose=False)],
        )
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        work = X.copy()
        for col in self.feature_columns:
            if col not in work.columns:
                work[col] = 0.0
        probs = self.model.predict_proba(work[self.feature_columns])
        return np.asarray(probs, dtype=float)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return np.argmax(self.predict_proba(X), axis=1)

    def feature_importance(self, top_k: int = 20) -> List[Dict[str, float]]:
        importances = getattr(self.model, "feature_importances_", None)
        if importances is None or not self.feature_columns:
            return []
        total = max(float(np.sum(importances)), 1e-9)
        pairs = sorted(
            zip(self.feature_columns, [float(v) / total for v in importances]),
            key=lambda x: x[1],
            reverse=True,
        )
        return [{"feature": name, "importance": round(val, 6)} for name, val in pairs[:top_k]]

    def save(self, directory: str, prefix: str) -> str:
        os.makedirs(directory, exist_ok=True)
        model_path = os.path.join(directory, f"{prefix}_lgbm.pkl")
        meta_path = os.path.join(directory, f"{prefix}_lgbm_meta.json")
        joblib.dump(self.model, model_path, compress=3)
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "model_type": "lightgbm",
                    "params": self.params,
                    "feature_columns": self.feature_columns,
                    "top_features": self.feature_importance(20),
                },
                f,
                indent=2,
            )
        return model_path

    @classmethod
    def load(cls, directory: str, prefix: str) -> Optional["LightGBMTradingModel"]:
        model_path = os.path.join(directory, f"{prefix}_lgbm.pkl")
        meta_path = os.path.join(directory, f"{prefix}_lgbm_meta.json")
        if not os.path.exists(model_path) or not os.path.exists(meta_path):
            return None
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        inst = cls(params=meta.get("params"))
        inst.model = joblib.load(model_path)
        inst.feature_columns = list(meta.get("feature_columns", []))
        return inst
