"""Validation-only probability calibration (Sigmoid & Isotonic) for 3-class probabilities."""

from typing import Any, Dict, List, Optional
import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss


class ProbabilityCalibrator:
    """
    Calibrates 3-class [NO_TRADE, BUY, SELL] probabilities using validation data ONLY.
    Compares 'none', 'sigmoid', and 'isotonic' on validation multi-class log-loss
    and selects the best calibration strategy without touching the test set.
    """

    def __init__(self, method: str = "auto"):
        self.requested_method = method
        self.selected_method: str = "none"
        self.calibrators: List[Any] = []
        self.val_log_losses: Dict[str, float] = {}

    @staticmethod
    def _normalize_rows(probs: np.ndarray) -> np.ndarray:
        p = np.clip(probs, 1e-6, 1.0 - 1e-6)
        row_sums = np.sum(p, axis=1, keepdims=True)
        return p / np.maximum(row_sums, 1e-9)

    def _fit_sigmoid(self, probs_val: np.ndarray, y_val: np.ndarray) -> List[Optional[LogisticRegression]]:
        models: List[Optional[LogisticRegression]] = []
        for cls_idx in range(3):
            y_bin = (y_val == cls_idx).astype(int)
            if len(np.unique(y_bin)) < 2:
                models.append(None)
                continue
            lr = LogisticRegression(C=1.0, max_iter=500)
            p_col = np.clip(probs_val[:, cls_idx], 1e-6, 1.0 - 1e-6)
            logits = np.log(p_col / (1.0 - p_col)).reshape(-1, 1)
            lr.fit(logits, y_bin)
            models.append(lr)
        return models

    def _fit_isotonic(self, probs_val: np.ndarray, y_val: np.ndarray) -> List[Optional[IsotonicRegression]]:
        models: List[Optional[IsotonicRegression]] = []
        for cls_idx in range(3):
            y_bin = (y_val == cls_idx).astype(int)
            if len(np.unique(y_bin)) < 2:
                models.append(None)
                continue
            iso = IsotonicRegression(out_of_bounds="clip", y_min=1e-4, y_max=1.0 - 1e-4)
            iso.fit(probs_val[:, cls_idx], y_bin)
            models.append(iso)
        return models

    @classmethod
    def _apply_models(cls, probs: np.ndarray, models: List[Any], method: str) -> np.ndarray:
        if method == "none" or not models:
            return cls._normalize_rows(probs)
        out = np.zeros_like(probs, dtype=float)
        for cls_idx in range(3):
            m = models[cls_idx]
            if m is None:
                out[:, cls_idx] = probs[:, cls_idx]
            elif method == "sigmoid":
                p_col = np.clip(probs[:, cls_idx], 1e-6, 1.0 - 1e-6)
                logits = np.log(p_col / (1.0 - p_col)).reshape(-1, 1)
                out[:, cls_idx] = m.predict_proba(logits)[:, 1]
            elif method == "isotonic":
                out[:, cls_idx] = m.predict(probs[:, cls_idx])
        return cls._normalize_rows(out)

    def fit(self, probs_val: np.ndarray, y_val: np.ndarray) -> "ProbabilityCalibrator":
        probs_val = self._normalize_rows(np.asarray(probs_val, dtype=float))
        y_val = np.asarray(y_val, dtype=int)

        candidates: Dict[str, List[Any]] = {"none": []}
        losses: Dict[str, float] = {
            "none": float(log_loss(y_val, probs_val, labels=[0, 1, 2]))
        }

        if len(y_val) >= 60:
            if self.requested_method in ("auto", "sigmoid"):
                sig_models = self._fit_sigmoid(probs_val, y_val)
                sig_probs = self._apply_models(probs_val, sig_models, "sigmoid")
                candidates["sigmoid"] = sig_models
                losses["sigmoid"] = float(log_loss(y_val, sig_probs, labels=[0, 1, 2]))

            if self.requested_method in ("auto", "isotonic") and len(y_val) >= 150:
                iso_models = self._fit_isotonic(probs_val, y_val)
                iso_probs = self._apply_models(probs_val, iso_models, "isotonic")
                candidates["isotonic"] = iso_models
                losses["isotonic"] = float(log_loss(y_val, iso_probs, labels=[0, 1, 2]))

        self.val_log_losses = {k: round(v, 6) for k, v in losses.items()}
        if self.requested_method != "auto" and self.requested_method in candidates:
            self.selected_method = self.requested_method
        else:
            self.selected_method = min(losses, key=lambda k: losses[k])
        self.calibrators = candidates[self.selected_method]
        return self

    def transform(self, probs: np.ndarray) -> np.ndarray:
        return self._apply_models(np.asarray(probs, dtype=float), self.calibrators, self.selected_method)

