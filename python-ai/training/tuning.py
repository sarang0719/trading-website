"""Optuna hyperparameter tuning strictly on chronological validation split (zero test leakage)."""

from typing import Any, Dict, Optional
import numpy as np
import optuna
import pandas as pd
from sklearn.metrics import log_loss

from models.lightgbm_model import LightGBMTradingModel
from models.xgboost_model import XGBoostTradingModel

optuna.logging.set_verbosity(optuna.logging.WARNING)


def tune_xgboost_optuna(
    X_train: pd.DataFrame,
    y_train: np.ndarray,
    X_val: pd.DataFrame,
    y_val: np.ndarray,
    sample_weight: Optional[np.ndarray] = None,
    n_trials: int = 12,
) -> Dict[str, Any]:
    def objective(trial: optuna.Trial) -> float:
        params = {
            "n_estimators": trial.suggest_int("n_estimators", 200, 600),
            "max_depth": trial.suggest_int("max_depth", 3, 6),
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.08, log=True),
            "subsample": trial.suggest_float("subsample", 0.65, 0.95),
            "colsample_bytree": trial.suggest_float("colsample_bytree", 0.55, 0.95),
            "min_child_weight": trial.suggest_int("min_child_weight", 10, 60),
            "reg_alpha": trial.suggest_float("reg_alpha", 0.5, 5.0),
            "reg_lambda": trial.suggest_float("reg_lambda", 1.0, 12.0),
        }
        m = XGBoostTradingModel(params=params)
        m.fit(X_train, y_train, X_val, y_val, sample_weight=sample_weight)
        probs = m.predict_proba(X_val)
        return float(log_loss(y_val, np.clip(probs, 1e-6, 1.0), labels=[0, 1, 2]))

    study = optuna.create_study(direction="minimize")
    study.optimize(objective, n_trials=n_trials, show_progress_bar=False)
    return dict(study.best_params)


def tune_lightgbm_optuna(
    X_train: pd.DataFrame,
    y_train: np.ndarray,
    X_val: pd.DataFrame,
    y_val: np.ndarray,
    sample_weight: Optional[np.ndarray] = None,
    n_trials: int = 12,
) -> Dict[str, Any]:
    def objective(trial: optuna.Trial) -> float:
        params = {
            "n_estimators": trial.suggest_int("n_estimators", 200, 600),
            "num_leaves": trial.suggest_int("num_leaves", 12, 48),
            "max_depth": trial.suggest_int("max_depth", 3, 7),
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.08, log=True),
            "colsample_bytree": trial.suggest_float("colsample_bytree", 0.55, 0.95),
            "min_child_samples": trial.suggest_int("min_child_samples", 20, 80),
            "reg_alpha": trial.suggest_float("reg_alpha", 0.5, 5.0),
            "reg_lambda": trial.suggest_float("reg_lambda", 1.0, 12.0),
        }
        m = LightGBMTradingModel(params=params)
        m.fit(X_train, y_train, X_val, y_val, sample_weight=sample_weight)
        probs = m.predict_proba(X_val)
        return float(log_loss(y_val, np.clip(probs, 1e-6, 1.0), labels=[0, 1, 2]))

    study = optuna.create_study(direction="minimize")
    study.optimize(objective, n_trials=n_trials, show_progress_bar=False)
    return dict(study.best_params)

