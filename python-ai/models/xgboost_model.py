"""Model 1: 3-Class XGBoost Classifier with chronological early stopping & feature importance."""

import json
import os
from typing import Any, Dict, List, Optional
import joblib
import numpy as np
import pandas as pd
from sklearn.utils.class_weight import compute_sample_weight
from xgboost import XGBClassifier


class XGBoostTradingModel:
    def __init__(self, params: Optional[Dict[str, Any]] = None):
        default_params: Dict[str, Any] = {
            "n_estimators": 500,
            "max_depth": 4,
            "learning_rate": 0.03,
            "subsample": 0.8,
            "colsample_bytree": 0.75,
            "min_child_weight": 25,
            "reg_alpha": 1.5,
            "reg_lambda": 5.0,
            "objective": "multi:softprob",
            "num_class": 3,
            "eval_metric": "mlogloss",
            "early_stopping_rounds": 35,
            "tree_method": "hist",
            "random_state": 42,
            "n_jobs": 1,
        }
        if params:
            default_params.update(params)
        self.params = default_params
        self.model = XGBClassifier(**self.params)
        self.feature_columns: List[str] = []

    def fit(
        self,
        X_train: pd.DataFrame,
        y_train: np.ndarray,
        X_val: pd.DataFrame,
        y_val: np.ndarray,
        sample_weight: Optional[np.ndarray] = None,
    ) -> "XGBoostTradingModel":
        self.feature_columns = list(X_train.columns)
        bal_w = compute_sample_weight("balanced", y_train)
        fit_w = bal_w * sample_weight if sample_weight is not None else bal_w

        X_tr = X_train[self.feature_columns].to_numpy(dtype=np.float32)
        X_va = X_val[self.feature_columns].to_numpy(dtype=np.float32)

        self.model.fit(
            X_tr,
            y_train.astype(int),
            sample_weight=fit_w,
            eval_set=[(X_va, y_val.astype(int))],
            verbose=False,
        )
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        work = X.copy()
        for col in self.feature_columns:
            if col not in work.columns:
                work[col] = 0.0
        arr = work[self.feature_columns].to_numpy(dtype=np.float32)
        probs = self.model.predict_proba(arr)
        return np.asarray(probs, dtype=float)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return np.argmax(self.predict_proba(X), axis=1)

    def feature_importance(self, top_k: int = 20) -> List[Dict[str, float]]:
        importances = getattr(self.model, "feature_importances_", None)
        if importances is None or not self.feature_columns:
            return []
        pairs = sorted(
            zip(self.feature_columns, [float(v) for v in importances]),
            key=lambda x: x[1],
            reverse=True,
        )
        return [{"feature": name, "importance": round(val, 6)} for name, val in pairs[:top_k]]

    def explain_shap(self, X: pd.DataFrame) -> Optional[List[Dict[str, float]]]:
        """Optional SHAP diagnostic if shap is installed in the environment."""
        try:
            import shap  # type: ignore
            explainer = shap.TreeExplainer(self.model)
            arr = X[self.feature_columns].iloc[-1:].to_numpy(dtype=np.float32)
            vals = explainer.shap_values(arr)
            return [{"feature": c, "shap": float(np.mean(np.abs(vals[0])))} for c in self.feature_columns[:10]]
        except Exception:
            return None

    def save(self, directory: str, prefix: str) -> str:
        os.makedirs(directory, exist_ok=True)
        model_path = os.path.join(directory, f"{prefix}_xgb.pkl")
        meta_path = os.path.join(directory, f"{prefix}_xgb_meta.json")
        joblib.dump(self.model, model_path, compress=3)
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "model_type": "xgboost",
                    "params": self.params,
                    "feature_columns": self.feature_columns,
                    "top_features": self.feature_importance(20),
                },
                f,
                indent=2,
            )
        return model_path

    @classmethod
    def load(cls, directory: str, prefix: str) -> Optional["XGBoostTradingModel"]:
        model_path = os.path.join(directory, f"{prefix}_xgb.pkl")
        meta_path = os.path.join(directory, f"{prefix}_xgb_meta.json")
        if not os.path.exists(model_path) or not os.path.exists(meta_path):
            return None
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        inst = cls(params=meta.get("params"))
        inst.model = joblib.load(model_path)
        inst.feature_columns = list(meta.get("feature_columns", []))
        return inst
