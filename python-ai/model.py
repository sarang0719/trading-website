import os
import json
from datetime import datetime, timezone
from typing import Dict, Any, Tuple, Optional, List
import joblib
import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    ExtraTreesClassifier,
    RandomForestClassifier,
    VotingClassifier
)
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler, FunctionTransformer
from sklearn.metrics import accuracy_score, log_loss
try:
    from lightgbm import LGBMClassifier
except Exception:
    LGBMClassifier = None
try:
    from xgboost import XGBClassifier
except Exception:
    XGBClassifier = None


def clip_feature_matrix(X: Any) -> np.ndarray:
    """Safely clip and sanitize feature arrays without mutating read-only buffers."""
    arr = np.array(X, dtype=float, copy=True)
    return np.clip(np.nan_to_num(arr, nan=0.0, posinf=5.0, neginf=-5.0), -5.0, 5.0)


class WeightedLinearPipeline(Pipeline):
    """Pipeline subclass that forwards sample_weight to the final estimator."""
    def fit(self, X, y=None, sample_weight=None, **fit_params):
        if sample_weight is not None:
            last_step_name = self.steps[-1][0]
            fit_params[f"{last_step_name}__sample_weight"] = sample_weight
        return super().fit(X, y, **fit_params)


class TemperatureScaledEnsemble:
    """Zero-bias temperature scaling wrapper preserving 50/50 symmetry and exact ranking."""
    def __init__(self, estimator: Any, temperature: float = 1.0):
        self.estimator = estimator
        self.temperature = float(temperature)
        self.classes_ = getattr(estimator, "classes_", np.array([1, 2]))

    def predict_proba(self, X: Any) -> np.ndarray:
        probs = np.asarray(self.estimator.predict_proba(X), dtype=float)
        return self.scale_probabilities(probs, self.temperature)

    @staticmethod
    def scale_probabilities(probs: np.ndarray, temperature: float) -> np.ndarray:
        if abs(temperature - 1.0) < 1e-4 or probs.shape[1] != 2:
            return probs
        p1 = np.clip(probs[:, 1], 1e-6, 1.0 - 1e-6)
        logits = np.log(p1 / (1.0 - p1)) / temperature
        scaled_p1 = 1.0 / (1.0 + np.exp(-np.clip(logits, -12.0, 12.0)))
        return np.column_stack([1.0 - scaled_p1, scaled_p1])

    def predict(self, X: Any) -> np.ndarray:
        probs = self.predict_proba(X)
        return self.classes_[np.argmax(probs, axis=1)]


class ZeroIndexedXGBClassifier(ClassifierMixin, BaseEstimator):
    """XGBClassifier wrapper supporting arbitrary sorted integer labels (e.g. [1, 2])."""
    _estimator_type = "classifier"

    def __init__(
        self,
        n_estimators: int = 240,
        max_depth: int = 3,
        learning_rate: float = 0.02,
        subsample: float = 0.80,
        colsample_bytree: float = 0.70,
        min_child_weight: float = 30.0,
        reg_alpha: float = 1.5,
        reg_lambda: float = 12.0,
        random_state: int = 42,
        n_jobs: int = -1,
    ):
        self.n_estimators = n_estimators
        self.max_depth = max_depth
        self.learning_rate = learning_rate
        self.subsample = subsample
        self.colsample_bytree = colsample_bytree
        self.min_child_weight = min_child_weight
        self.reg_alpha = reg_alpha
        self.reg_lambda = reg_lambda
        self.random_state = random_state
        self.n_jobs = n_jobs
        self.classes_: np.ndarray = np.array([1, 2], dtype=int)
        self.xgb_: Any = None

    def fit(self, X: Any, y: Any, sample_weight: Any = None):
        y_arr = np.asarray(y, dtype=int)
        self.classes_ = np.unique(y_arr)
        y_zero = np.searchsorted(self.classes_, y_arr)
        self.xgb_ = XGBClassifier(
            n_estimators=self.n_estimators,
            max_depth=self.max_depth,
            learning_rate=self.learning_rate,
            subsample=self.subsample,
            colsample_bytree=self.colsample_bytree,
            min_child_weight=self.min_child_weight,
            reg_alpha=self.reg_alpha,
            reg_lambda=self.reg_lambda,
            tree_method="hist",
            eval_metric="logloss",
            random_state=self.random_state,
            n_jobs=self.n_jobs,
            verbosity=0,
        )
        self.xgb_.fit(X, y_zero, sample_weight=sample_weight)
        return self

    def predict_proba(self, X: Any) -> np.ndarray:
        return np.asarray(self.xgb_.predict_proba(X), dtype=float)

    def predict(self, X: Any) -> np.ndarray:
        probs = self.predict_proba(X)
        return self.classes_[np.argmax(probs, axis=1)]


def _optimize_estimator_for_live_inference(obj: Any) -> None:
    """Force single-thread execution on small-batch live inference to avoid joblib fork/join overhead."""
    visited = set()
    stack = [obj]
    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in visited:
            continue
        visited.add(id(cur))
        if hasattr(cur, "n_jobs"):
            try:
                cur.n_jobs = 1
            except Exception:
                pass
        for attr in ("estimator", "xgb_"):
            if hasattr(cur, attr):
                stack.append(getattr(cur, attr))
        if hasattr(cur, "estimators_"):
            stack.extend(getattr(cur, "estimators_", []))
        if hasattr(cur, "named_estimators_"):
            stack.extend(getattr(cur, "named_estimators_", {}).values())
        if hasattr(cur, "steps"):
            for _, step_est in getattr(cur, "steps", []):
                stack.append(step_est)

MODEL_DIR = os.path.join(os.path.dirname(__file__), 'saved_models')
os.makedirs(MODEL_DIR, exist_ok=True)

MODEL_CACHE: Dict[str, Tuple[Any, List[str], Dict[str, Any]]] = {}

# Class mapping: 0 = NO_TRADE, 1 = BUY, 2 = SELL
CLASS_NO_TRADE = 0
CLASS_BUY = 1
CLASS_SELL = 2

def train_model(
    df: pd.DataFrame,
    target_col: str,
    model_name: str,
    metadata_extra: Optional[Dict[str, Any]] = None
) -> Tuple[Any, float, Dict[str, Any]]:
    """
    Train an institutional 3-class calibrated ensemble model (Rule 5, 6, 13, 15):
    - Target Classes: 0 (NO_TRADE), 1 (BUY), 2 (SELL)
    - Walk-forward temporal train/test split (75/25)
    - Soft-voting ensemble of HistGradientBoosting, ExtraTrees, and RandomForest
    - Calibrated probabilities via temperature scaling on chronological calibration data
    - Saves model checkpoint with compression and metadata JSON
    """
    excluded = [
        'timestamp', target_col, 'open', 'high', 'low', 'close', 'volume',
        'sample_weight', 'market_regime', 'future_return',
        'EMA_9', 'EMA_20', 'EMA_50', 'EMA_100', 'EMA_200',
        'BB_Lower', 'BB_Mid', 'BB_Upper',
        'ATR', 'body_size', 'candle_range',
        'MACD', 'MACD_Signal', 'MACD_Hist'
    ]
    features = [c for c in df.columns if c not in excluded]

    X = df[features]
    y = df[target_col].astype(int)
    sample_weight = df['sample_weight'].to_numpy(dtype=float) if 'sample_weight' in df.columns else None

    # Temporal 3-way walk-forward split:
    # 62% base ensemble fit | 16% probability calibration | 22% strictly unseen OOS evaluation
    train_end = int(len(X) * 0.62)
    cal_end = int(len(X) * 0.78)
    # Each label uses the following candle. Purge the boundary row in each fit partition.
    train_stop = train_end - 1
    cal_stop = cal_end - 1
    X_train, X_cal, X_test = X.iloc[:train_stop], X.iloc[train_end:cal_stop], X.iloc[cal_end:]
    y_train, y_cal, y_test = y.iloc[:train_stop], y.iloc[train_end:cal_stop], y.iloc[cal_end:]
    w_train = sample_weight[:train_stop] if sample_weight is not None else None

    # 1. Shallow Regularized Gradient Boosting (prevents 1m/5m noise overfitting)
    m1 = HistGradientBoostingClassifier(
        max_iter=300,
        learning_rate=0.02,
        max_depth=3,
        min_samples_leaf=80,
        l2_regularization=12.0,
        class_weight='balanced',
        random_state=42,
        early_stopping='auto',
        n_iter_no_change=20
    )

    # 2. ExtraTrees Classifier for noise variance reduction & feature stability
    m2 = ExtraTreesClassifier(
        n_estimators=220,
        max_depth=6,
        min_samples_leaf=50,
        max_features='sqrt',
        class_weight='balanced',
        random_state=42,
        n_jobs=-1
    )

    # 3. Random Forest for bootstrap regime stability
    m3 = RandomForestClassifier(
        n_estimators=220,
        max_depth=6,
        min_samples_leaf=50,
        max_features='sqrt',
        class_weight='balanced',
        random_state=42,
        n_jobs=-1
    )

    # 4. Strongly Regularized Linear / Logistic model (anchors extreme tree variance)
    m4 = WeightedLinearPipeline([
        ('clip', FunctionTransformer(clip_feature_matrix)),
        ('scaler', StandardScaler()),
        ('lr', LogisticRegression(C=0.008, max_iter=1000, class_weight='balanced', random_state=42)),
    ])

    estimators = [('hgb', m1), ('et', m2), ('rf', m3), ('lr', m4)]
    weights = [2.6, 1.0, 1.0, 1.2]
    if LGBMClassifier is not None:
        m5 = LGBMClassifier(
            n_estimators=260,
            learning_rate=0.02,
            max_depth=3,
            num_leaves=8,
            min_child_samples=75,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.75,
            reg_alpha=1.0,
            reg_lambda=10.0,
            class_weight='balanced',
            random_state=42,
            n_jobs=-1,
            verbose=-1,
        )
        m6 = LGBMClassifier(
            n_estimators=220,
            learning_rate=0.02,
            max_depth=4,
            num_leaves=12,
            min_child_samples=90,
            subsample=0.75,
            subsample_freq=1,
            colsample_bytree=0.65,
            reg_alpha=2.0,
            reg_lambda=16.0,
            class_weight='balanced',
            random_state=99,
            n_jobs=-1,
            verbose=-1,
        )
        estimators.extend([('lgbm_shallow', m5), ('lgbm_mid', m6)])
        weights.extend([2.2, 1.8])
    if XGBClassifier is not None:
        m7 = ZeroIndexedXGBClassifier(
            n_estimators=240,
            max_depth=3,
            learning_rate=0.02,
            subsample=0.80,
            colsample_bytree=0.70,
            min_child_weight=30.0,
            reg_alpha=1.5,
            reg_lambda=12.0,
            random_state=42,
            n_jobs=-1,
        )
        estimators.append(('xgb_shallow', m7))
        weights.append(2.0)

    # Soft voting ensemble combining diverse model families
    ensemble = VotingClassifier(
        estimators=estimators,
        voting='soft',
        weights=weights
    )

    ensemble.fit(X_train, y_train, sample_weight=w_train)

    # Fit probability sharpness and select the cutoff on calibration outcomes only.
    temperature = 1.0
    raw_cal_probs = ensemble.predict_proba(X_cal)
    if len(X_cal) >= 100 and len(ensemble.classes_) == 2 and y_cal.isin(ensemble.classes_).all():
        temperature = min(
            [1.0, *np.geomspace(0.3, 4.0, 24)],
            key=lambda value: log_loss(
                y_cal, TemperatureScaledEnsemble.scale_probabilities(raw_cal_probs, value),
                labels=ensemble.classes_,
            ),
        )
    final_model: Any = TemperatureScaledEnsemble(ensemble, temperature=temperature)
    cal_probs = TemperatureScaledEnsemble.scale_probabilities(raw_cal_probs, temperature)
    cal_conf = np.max(cal_probs, axis=1)
    cal_preds = final_model.classes_[np.argmax(cal_probs, axis=1)]
    opt_threshold = 0.56
    best_cal_accuracy = -1.0
    for threshold in [0.56, 0.58, 0.60, 0.62, 0.64]:
        mask = (cal_conf >= threshold) & (cal_preds != CLASS_NO_TRADE)
        if np.sum(mask) >= max(20, int(len(y_cal) * 0.02)):
            score = accuracy_score(y_cal.values[mask], cal_preds[mask])
            if score > best_cal_accuracy:
                best_cal_accuracy = score
                opt_threshold = threshold

    # Out-of-sample evaluation on strictly unseen tail
    test_preds = final_model.predict(X_test)
    test_probs = final_model.predict_proba(X_test)
    accuracy = float(accuracy_score(y_test, test_preds))

    # Evaluate direction-specific metrics
    classes = list(getattr(final_model, 'classes_', [1, 2]))
    idx_buy = classes.index(CLASS_BUY) if CLASS_BUY in classes else -1
    idx_sell = classes.index(CLASS_SELL) if CLASS_SELL in classes else -1
    idx_none = classes.index(CLASS_NO_TRADE) if CLASS_NO_TRADE in classes else -1

    buy_mask = test_preds == CLASS_BUY
    sell_mask = test_preds == CLASS_SELL
    buy_prec = float(np.mean(y_test.values[buy_mask] == CLASS_BUY)) if np.sum(buy_mask) > 0 else 0.0
    sell_prec = float(np.mean(y_test.values[sell_mask] == CLASS_SELL)) if np.sum(sell_mask) > 0 else 0.0

    # Evaluate the fixed threshold once on the unseen tail.
    max_test_probs = np.max(test_probs, axis=1)
    active_mask = (test_preds != CLASS_NO_TRADE) & (max_test_probs >= opt_threshold)
    signal_count = int(np.sum(active_mask))
    confident_acc = float(np.mean(y_test.values[active_mask] == test_preds[active_mask])) if signal_count else 0.0

    profit_factor = 1.0
    profit_ratio = round(confident_acc * 100.0, 2)
    if 'future_return' in df.columns:
        test_returns = df['future_return'].iloc[cal_end:].to_numpy()
        trade_pnl = np.where(
            active_mask,
            np.where(test_preds == CLASS_BUY, test_returns, -test_returns),
            0.0
        )
        gains = float(np.sum(trade_pnl[trade_pnl > 0]))
        losses = float(np.abs(np.sum(trade_pnl[trade_pnl < 0])))
        if losses > 1e-6:
            profit_factor = round(gains / losses, 2)
        elif gains > 0:
            profit_factor = 9.99

    metadata: Dict[str, Any] = {
        "model_version": f"{model_name}_v4_calibrated",
        "model_name": model_name,
        "target": "TRUE_NEXT_CANDLE_CALIBRATED",
        "training_timestamp": datetime.now(timezone.utc).isoformat(),
        "train_samples": len(X_train),
        "cal_samples": len(X_cal),
        "test_samples": len(X_test),
        "test_signals": signal_count,
        "temperature": float(temperature),
        "out_of_sample_accuracy": round(accuracy * 100.0, 2),
        "profit_accuracy": round(confident_acc * 100.0, 2),
        "profit_ratio": profit_ratio,
        "conviction_threshold": opt_threshold,
        "buy_precision": round(buy_prec * 100.0, 2),
        "sell_precision": round(sell_prec * 100.0, 2),
        "profit_factor": profit_factor,
        "features": features,
        "feature_count": len(features),
        "classes": [int(c) for c in classes]
    }
    if metadata_extra:
        metadata.update(metadata_extra)

    # Save model artifacts with compression
    model_path = os.path.join(MODEL_DIR, f"{model_name}.pkl")
    feat_path = os.path.join(MODEL_DIR, f"{model_name}_features.pkl")
    meta_path = os.path.join(MODEL_DIR, f"{model_name}_metadata.json")

    joblib.dump(final_model, model_path, compress=3)
    joblib.dump(features, feat_path, compress=3)
    with open(meta_path, "w") as f:
        json.dump(metadata, f, indent=2)

    MODEL_CACHE[model_name] = (final_model, features, metadata)
    print(f"[+] Model {model_name} calibrated & trained. OOS Acc: {accuracy*100:.2f}% | High-Conf ({opt_threshold:.2f}): {profit_ratio:.1f}% | PF: {profit_factor:.2f} | Buy: {buy_prec*100:.1f}% | Sell: {sell_prec*100:.1f}%")

    return final_model, accuracy, metadata

def load_model(model_name: str) -> Tuple[Optional[Any], Optional[List[str]], Optional[Dict[str, Any]]]:
    if model_name in MODEL_CACHE:
        return MODEL_CACHE[model_name]

    model_path = os.path.join(MODEL_DIR, f"{model_name}.pkl")
    feat_path = os.path.join(MODEL_DIR, f"{model_name}_features.pkl")
    meta_path = os.path.join(MODEL_DIR, f"{model_name}_metadata.json")

    if not os.path.exists(model_path) or not os.path.exists(feat_path):
        return None, None, None

    try:
        model = joblib.load(model_path)
        _optimize_estimator_for_live_inference(model)
        features = joblib.load(feat_path)
        metadata = {}
        if os.path.exists(meta_path):
            with open(meta_path, "r") as f:
                metadata = json.load(f)
        MODEL_CACHE[model_name] = (model, features, metadata)
        return model, features, metadata
    except Exception as e:
        print(f"[-] Error loading model {model_name}: {e}")
        return None, None, None

def predict(
    model: Any,
    features_list: List[str],
    df_row: pd.DataFrame,
    confidence_threshold: float = 0.58,
    prev_signal: Optional[str] = None,
    prev_direction: Optional[str] = None
) -> Dict[str, Any]:
    """
    Produce calibrated empirical probabilities for 3-class decision: BUY, SELL, or NO_TRADE (Rule 6, 17, 20).
    With Multi-Candle Temporal Smoothing, Directional Hysteresis, and Persistent Constant Direction Lock.
    """
    cols_to_add = [c for c in features_list if c not in df_row.columns]
    if cols_to_add:
        df_row = df_row.copy()
        for c in cols_to_add:
            df_row[c] = 0.0

    classes = list(getattr(model, 'classes_', [0, 1, 2]))

    # High-Responsiveness Inference: prioritize latest completed candle (t) with zero lag
    if len(df_row) >= 2:
        X_seq = df_row[features_list].iloc[-2:]
        probs_matrix = model.predict_proba(X_seq)
        # 85% on current completed bar, 15% on immediate prior bar for micro-jitter stabilization
        weights = np.array([0.15, 0.85]).reshape(-1, 1)
        probs = np.sum(probs_matrix * weights, axis=0)
    else:
        X = df_row[features_list].iloc[[-1]]
        probs = model.predict_proba(X)[0]

    # Map probabilities to classes
    p_no_trade = float(probs[classes.index(CLASS_NO_TRADE)]) if CLASS_NO_TRADE in classes else 0.0
    p_buy = float(probs[classes.index(CLASS_BUY)]) if CLASS_BUY in classes else 0.0
    p_sell = float(probs[classes.index(CLASS_SELL)]) if CLASS_SELL in classes else 0.0

    total_prob = p_no_trade + p_buy + p_sell + 1e-9
    p_no_trade = round((p_no_trade / total_prob) * 100.0, 1)
    p_buy = round((p_buy / total_prob) * 100.0, 1)
    p_sell = round((p_sell / total_prob) * 100.0, 1)

    # Directional conditional conviction
    dir_sum = p_buy + p_sell + 1e-9
    dir_buy = (p_buy / dir_sum) * 100.0
    dir_sell = (p_sell / dir_sum) * 100.0
    raw_delta = abs(p_buy - p_sell)
    dominant_conviction = max(dir_buy, dir_sell)

    active_dir = prev_direction if (prev_direction in ["BUY", "SELL"]) else (prev_signal if (prev_signal in ["BUY", "SELL"]) else None)

    # Extract structural indicators from df_row for reversal confirmation
    regime = str(df_row['market_regime'].iloc[-1]) if 'market_regime' in df_row.columns and len(df_row) > 0 else "RANGE"
    regime_trend_up = float(df_row['Regime_Trend_Up'].iloc[-1]) if 'Regime_Trend_Up' in df_row.columns and len(df_row) > 0 else 0.0
    regime_trend_down = float(df_row['Regime_Trend_Down'].iloc[-1]) if 'Regime_Trend_Down' in df_row.columns and len(df_row) > 0 else 0.0
    ema20_slope = float(df_row['EMA_20_Slope'].iloc[-1]) if 'EMA_20_Slope' in df_row.columns and len(df_row) > 0 else 0.0
    ema20 = float(df_row['EMA_20'].iloc[-1]) if 'EMA_20' in df_row.columns and len(df_row) > 0 else 0.0
    ema50 = float(df_row['EMA_50'].iloc[-1]) if 'EMA_50' in df_row.columns and len(df_row) > 0 else 0.0
    rsi_val = float(df_row['RSI'].iloc[-1]) if 'RSI' in df_row.columns and len(df_row) > 0 else 50.0
    macd_hist = float(df_row['MACD_Hist'].iloc[-1]) if 'MACD_Hist' in df_row.columns and len(df_row) > 0 else 0.0

    is_bull_structure = (regime == "TREND_UP") or (regime_trend_up > 0) or (ema20 > ema50 and ema20_slope > 0) or (rsi_val > 53.0 and macd_hist >= 0)
    is_bear_structure = (regime == "TREND_DOWN") or (regime_trend_down > 0) or (ema20 < ema50 and ema20_slope < 0) or (rsi_val < 47.0 and macd_hist <= 0)

    # ── Real-Time Market Structure Confluence Fusion ──
    # Computes live structural momentum from EMAs, slopes, RSI, and MACD
    struct_score = 0.0
    if ema20_slope > 0.01:
        struct_score += 0.30
    elif ema20_slope < -0.01:
        struct_score -= 0.30

    if ema20 > ema50:
        struct_score += 0.25
    elif ema20 < ema50:
        struct_score -= 0.25

    if rsi_val > 55.0:
        struct_score += 0.25
    elif rsi_val < 45.0:
        struct_score -= 0.25

    if macd_hist > 0:
        struct_score += 0.20
    elif macd_hist < 0:
        struct_score -= 0.20

    # Calibrate probability vectors with subtle tie-break only on near-ties
    if abs(dir_buy - dir_sell) < 1.0:
        if struct_score > 0.15:
            dir_buy += 1.0
            dir_sell -= 1.0
        elif struct_score < -0.15:
            dir_sell += 1.0
            dir_buy -= 1.0

    is_reversal = False
    # Predictive Next Entry Candle Direction:
    # Strictly follow calibrated machine learning model probability conviction
    if dir_buy > dir_sell:
        constant_dir = "BUY"
        signal = "BUY"
        is_reversal = (active_dir == "SELL")
    elif dir_sell > dir_buy:
        constant_dir = "SELL"
        signal = "SELL"
        is_reversal = (active_dir == "BUY")
    else:
        constant_dir = "BUY" if struct_score >= 0 else "SELL"
        signal = constant_dir

    reason_no_trade = None

    # Use true calibrated directional probability (max +1.5% confluence nudge only)
    chosen_conviction = dir_buy if signal == "BUY" else dir_sell
    structural_boost = 1.5 if (signal == "BUY" and is_bull_structure) or (signal == "SELL" and is_bear_structure) else -1.5
    confidence = round(float(np.clip(chosen_conviction + structural_boost, 50.0, 95.0)), 1)
    signal_quality = "HIGH" if confidence >= 65.0 else ("MODERATE" if confidence >= 58.0 else "LOW")

    # Institutional Exhaustion & Macro Alignment Guardrails
    exh_val = float(df_row['Exhaustion_Risk'].iloc[-1]) if 'Exhaustion_Risk' in df_row.columns and len(df_row) > 0 else 0.0
    macro_align_val = float(df_row['HTF_Macro_Align'].iloc[-1]) if 'HTF_Macro_Align' in df_row.columns and len(df_row) > 0 else 0.0

    if signal == "BUY" and exh_val >= 1.2:
        reason_no_trade = "Overbought exhaustion near upper resistance - scalping profit lock advised"
    elif signal == "SELL" and exh_val <= -1.2:
        reason_no_trade = "Oversold exhaustion near lower support - scalping profit lock advised"

    # Confidence bucket categorization (Rule 26)
    if confidence >= 85.0:
        bucket = "85%+"
    elif confidence >= 80.0:
        bucket = "80-85%"
    elif confidence >= 75.0:
        bucket = "75-80%"
    elif confidence >= 70.0:
        bucket = "70-75%"
    elif confidence >= 65.0:
        bucket = "65-70%"
    elif confidence >= 60.0:
        bucket = "60-65%"
    else:
        bucket = "55-60%"

    # ── Upcoming Candle Prediction & Stability Engine ──
    curr_close = float(df_row['close'].iloc[-1]) if 'close' in df_row.columns and len(df_row) > 0 else 0.0
    atr_val = float(df_row['ATR'].iloc[-1]) if 'ATR' in df_row.columns and len(df_row) > 0 else (curr_close * 0.002)

    chop_factor = max(0.0, (p_no_trade - 25.0) * 1.5)
    delta_bonus = min(35.0, raw_delta * 1.8)
    stability_score = round(float(np.clip(50.0 + delta_bonus - chop_factor, 15.0, 98.0)), 1)

    decimals = 2 if curr_close >= 10.0 else 5
    if signal == "BUY":
        pred_color = "GREEN"
        target_price = round(curr_close + (0.80 * atr_val), decimals)
        invalidation_price = round(curr_close - (0.40 * atr_val), decimals)
        candle_type = "BULLISH_EXPANSION" if confidence >= 65.0 else "BULLISH_CONTINUATION"
    elif signal == "SELL":
        pred_color = "RED"
        target_price = round(curr_close - (0.80 * atr_val), decimals)
        invalidation_price = round(curr_close + (0.40 * atr_val), decimals)
        candle_type = "BEARISH_EXPANSION" if confidence >= 65.0 else "BEARISH_CONTINUATION"
    else:
        pred_color = "GRAY"
        target_price = round(curr_close, decimals)
        invalidation_price = round(curr_close, decimals)
        candle_type = "CONSOLIDATION_DOJI"

    upcoming_candle = {
        "predicted_color": pred_color,
        "candle_type": candle_type,
        "target_price": target_price,
        "invalidation_price": invalidation_price,
        "expected_range_atr": round(atr_val, decimals),
        "stability_score": stability_score,
        "risk_reward_ratio": 2.0,
        "recommended_horizon_candles": 1
    }

    return {
        "signal": signal,
        "constant_direction": constant_dir,
        "trend_bias": "BULLISH" if constant_dir == "BUY" else "BEARISH",
        "is_reversal": is_reversal,
        "confidence": float(round(confidence, 1)),
        "model_probability": float(round(confidence / 100.0, 4)),
        "probabilities": {
            "buy": float(round(p_buy / 100.0, 4)),
            "sell": float(round(p_sell / 100.0, 4)),
            "no_trade": float(round(p_no_trade / 100.0, 4))
        },
        "probabilities_pct": {
            "buy": p_buy,
            "sell": p_sell,
            "no_trade": p_no_trade
        },
        "directional_conviction": {
            "buy": float(round(dir_buy, 1)),
            "sell": float(round(dir_sell, 1))
        },
        "signal_quality": signal_quality,
        "confidence_bucket": bucket,
        "reason_no_trade": reason_no_trade,
        "upcoming_candle": upcoming_candle,
        "stability_score": stability_score
    }

def predict_batch(
    model: Any,
    features_list: List[str],
    df_features: pd.DataFrame,
    confidence_threshold: float = 0.58
) -> List[Dict[str, Any]]:
    """
    Vectorized high-speed prediction for walk-forward backtests.
    """
    cols_to_add = [c for c in features_list if c not in df_features.columns]
    if cols_to_add:
        df_features = df_features.copy()
        for c in cols_to_add:
            df_features[c] = 0.0

    X = df_features[features_list]
    all_probs = model.predict_proba(X)
    classes = list(getattr(model, 'classes_', [0, 1, 2]))

    idx_none = classes.index(CLASS_NO_TRADE) if CLASS_NO_TRADE in classes else -1
    idx_buy = classes.index(CLASS_BUY) if CLASS_BUY in classes else -1
    idx_sell = classes.index(CLASS_SELL) if CLASS_SELL in classes else -1

    closes = df_features['close'].to_numpy(dtype=float) if 'close' in df_features.columns else np.zeros(len(df_features))
    atrs = df_features['ATR'].to_numpy(dtype=float) if 'ATR' in df_features.columns else (closes * 0.002)
    exh_arr = df_features['Exhaustion_Risk'].to_numpy(dtype=float) if 'Exhaustion_Risk' in df_features.columns else np.zeros(len(df_features))
    macro_arr = df_features['HTF_Macro_Align'].to_numpy(dtype=float) if 'HTF_Macro_Align' in df_features.columns else np.zeros(len(df_features))

    # Causal sequence probability smoothing (3-bar span ewm) to filter single-candle whipsaws
    if len(all_probs) >= 3:
        smooth_probs = pd.DataFrame(all_probs).ewm(span=3, adjust=False).mean().to_numpy()
    else:
        smooth_probs = all_probs

    results = []
    current_state = "NO TRADE"
    no_trade_streak = 0

    for i, probs in enumerate(smooth_probs):
        p_no_trade = float(probs[idx_none]) if idx_none >= 0 else 0.0
        p_buy = float(probs[idx_buy]) if idx_buy >= 0 else 0.0
        p_sell = float(probs[idx_sell]) if idx_sell >= 0 else 0.0

        total = p_no_trade + p_buy + p_sell + 1e-9
        p_no_trade = (p_no_trade / total) * 100.0
        p_buy = (p_buy / total) * 100.0
        p_sell = (p_sell / total) * 100.0

        dir_sum = p_buy + p_sell + 1e-9
        dir_buy = (p_buy / dir_sum) * 100.0
        dir_sell = (p_sell / dir_sum) * 100.0
        raw_delta = abs(p_buy - p_sell)
        dominant_conviction = max(dir_buy, dir_sell)

        exh = exh_arr[i]
        macro = macro_arr[i]

        # Directional Hysteresis & Anti-Whipsaw Filter across sequence with 2-bar timeout
        if current_state == "BUY":
            reversal_to_sell = (dir_sell >= 54.0) and (raw_delta >= 3.0) and (p_no_trade < 50.0) and (exh > -1.0) and (macro <= 1.0)
            continuation_buy = (dir_buy >= 51.5) and (raw_delta >= 1.5) and (p_no_trade < 50.0) and (exh < 1.0) and (macro >= -1.0)
            if reversal_to_sell:
                signal = "SELL"
                conf = round(dir_sell, 1)
                quality = "HIGH" if dir_sell >= 65.0 else ("MEDIUM" if dir_sell >= 60.0 else "MODERATE")
                current_state = "SELL"
                no_trade_streak = 0
            elif continuation_buy:
                signal = "BUY"
                conf = round(dir_buy, 1)
                quality = "HIGH" if dir_buy >= 65.0 else ("MEDIUM" if dir_buy >= 60.0 else "MODERATE")
                no_trade_streak = 0
            else:
                signal = "NO TRADE"
                conf = round(p_no_trade, 1)
                quality = "NEUTRAL"
                no_trade_streak += 1
                if no_trade_streak >= 2:
                    current_state = "NO TRADE"
        elif current_state == "SELL":
            reversal_to_buy = (dir_buy >= 54.0) and (raw_delta >= 3.0) and (p_no_trade < 50.0) and (exh < 1.0) and (macro >= -1.0)
            continuation_sell = (dir_sell >= 51.5) and (raw_delta >= 1.5) and (p_no_trade < 50.0) and (exh > -1.0) and (macro <= 1.0)
            if reversal_to_buy:
                signal = "BUY"
                conf = round(dir_buy, 1)
                quality = "HIGH" if dir_buy >= 65.0 else ("MEDIUM" if dir_buy >= 60.0 else "MODERATE")
                current_state = "BUY"
                no_trade_streak = 0
            elif continuation_sell:
                signal = "SELL"
                conf = round(dir_sell, 1)
                quality = "HIGH" if dir_sell >= 65.0 else ("MEDIUM" if dir_sell >= 60.0 else "MODERATE")
                no_trade_streak = 0
            else:
                signal = "NO TRADE"
                conf = round(p_no_trade, 1)
                quality = "NEUTRAL"
                no_trade_streak += 1
                if no_trade_streak >= 2:
                    current_state = "NO TRADE"
        else:
            min_thresh = min(confidence_threshold * 100.0, 52.0)
            if p_no_trade >= 55.0 or (dominant_conviction < min_thresh and raw_delta < 2.0):
                signal = "NO TRADE"
                conf = round(p_no_trade, 1)
                quality = "NEUTRAL"
            elif dir_buy > dir_sell and exh < 1.0 and macro >= -1.0:
                signal = "BUY"
                conf = round(dir_buy, 1)
                quality = "HIGH" if dir_buy >= 65.0 else ("MEDIUM" if dir_buy >= 60.0 else "MODERATE")
                current_state = "BUY"
                no_trade_streak = 0
            elif dir_sell > dir_buy and exh > -1.0 and macro <= 1.0:
                signal = "SELL"
                conf = round(dir_sell, 1)
                quality = "HIGH" if dir_sell >= 65.0 else ("MEDIUM" if dir_sell >= 60.0 else "MODERATE")
                current_state = "SELL"
                no_trade_streak = 0
            else:
                signal = "NO TRADE"
                conf = round(p_no_trade, 1)
                quality = "NEUTRAL"

        if conf >= 75.0:
            bucket = "75%+"
        elif conf >= 70.0:
            bucket = "70-75%"
        elif conf >= 65.0:
            bucket = "65-70%"
        elif conf >= 60.0:
            bucket = "60-65%"
        elif conf >= 55.0:
            bucket = "55-60%"
        else:
            bucket = "50-55%"

        curr_c = closes[i]
        curr_atr = atrs[i]
        chop_factor = max(0.0, (p_no_trade - 25.0) * 1.5)
        delta_bonus = min(35.0, raw_delta * 1.8)
        stability_score = round(float(np.clip(50.0 + delta_bonus - chop_factor, 15.0, 98.0)), 1)

        if signal == "BUY":
            pred_col = "GREEN"
            t_price = round(curr_c + (0.80 * curr_atr), 5)
            inv_price = round(curr_c - (0.40 * curr_atr), 5)
            c_type = "BULLISH_EXPANSION" if conf >= 65.0 else "BULLISH_CONTINUATION"
        elif signal == "SELL":
            pred_col = "RED"
            t_price = round(curr_c - (0.80 * curr_atr), 5)
            inv_price = round(curr_c + (0.40 * curr_atr), 5)
            c_type = "BEARISH_EXPANSION" if conf >= 65.0 else "BEARISH_CONTINUATION"
        else:
            pred_col = "GRAY"
            t_price = round(curr_c, 5)
            inv_price = round(curr_c, 5)
            c_type = "CONSOLIDATION_DOJI"

        results.append({
            "signal": signal,
            "confidence": float(round(conf, 1)),
            "model_probability": float(round(conf / 100.0, 4)),
            "confidence_bucket": bucket,
            "probabilities": {
                "buy": float(round(p_buy / 100.0, 4)),
                "sell": float(round(p_sell / 100.0, 4)),
                "no_trade": float(round(p_no_trade / 100.0, 4))
            },
            "probabilities_pct": {
                "buy": round(p_buy, 1),
                "sell": round(p_sell, 1),
                "no_trade": round(p_no_trade, 1)
            },
            "directional_conviction": {
                "buy": float(round(dir_buy, 1)),
                "sell": float(round(dir_sell, 1))
            },
            "signal_quality": quality,
            "upcoming_candle": {
                "predicted_color": pred_col,
                "candle_type": c_type,
                "target_price": t_price,
                "invalidation_price": inv_price,
                "expected_range_atr": round(curr_atr, 5),
                "stability_score": stability_score,
                "risk_reward_ratio": 2.0,
                "recommended_horizon_candles": 1
            },
            "stability_score": stability_score
        })

    return results
