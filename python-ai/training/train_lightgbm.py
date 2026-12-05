"""Independent LightGBM Trainer with optional Optuna tuning on validation data."""

from typing import Any, Dict, Optional, Tuple
import numpy as np
import pandas as pd

from models.lightgbm_model import LightGBMTradingModel
from training.tuning import tune_lightgbm_optuna


def train_lightgbm(
    X_train: pd.DataFrame,
    y_train: np.ndarray,
    X_val: pd.DataFrame,
    y_val: np.ndarray,
    sample_weight: Optional[np.ndarray] = None,
    tune_trials: int = 0,
) -> Tuple[LightGBMTradingModel, Dict[str, Any]]:
    params = (
        tune_lightgbm_optuna(X_train, y_train, X_val, y_val, sample_weight=sample_weight, n_trials=tune_trials)
        if tune_trials > 0
        else None
    )
    model = LightGBMTradingModel(params=params)
    model.fit(X_train, y_train, X_val, y_val, sample_weight=sample_weight)
    val_preds = model.predict(X_val)
    val_acc = float(np.mean(val_preds == y_val))
    return model, {"val_accuracy": round(val_acc, 4), "params": model.params, "top_features": model.feature_importance(15)}

