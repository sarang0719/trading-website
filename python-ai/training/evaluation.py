"""Comprehensive prediction & cost-aware trading metrics evaluation suite (Section 1)."""

from typing import Any, Dict, List
import numpy as np
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)


NAME_TO_CLASS = {"NO TRADE": 0, "NO_TRADE": 0, "BUY": 1, "SELL": 2}


def evaluate_predictions_and_returns(
    y_true: np.ndarray,
    signals: List[str],
    long_net_returns: np.ndarray,
    short_net_returns: np.ndarray,
    initial_capital: float = 10000.0,
) -> Dict[str, Any]:
    """
    Compute all required classification and cost-aware financial performance metrics.
    """
    y_true = np.asarray(y_true, dtype=int)
    y_pred = np.array([NAME_TO_CLASS.get(str(s).upper(), 0) for s in signals], dtype=int)
    n_total = len(y_true)

    overall_acc = float(accuracy_score(y_true, y_pred)) if n_total > 0 else 0.0

    # Directional accuracy strictly on BUY/SELL predictions (excluding NO TRADE)
    selected_mask = np.isin(y_pred, [1, 2])
    n_selected = int(np.sum(selected_mask))
    signal_coverage = (n_selected / n_total) if n_total > 0 else 0.0

    if n_selected > 0:
        selected_acc = float(np.mean(y_pred[selected_mask] == y_true[selected_mask]))
    else:
        selected_acc = 0.0

    prec_macro = float(precision_score(y_true, y_pred, labels=[0, 1, 2], average="macro", zero_division=0))
    rec_macro = float(recall_score(y_true, y_pred, labels=[0, 1, 2], average="macro", zero_division=0))
    f1_macro = float(f1_score(y_true, y_pred, labels=[0, 1, 2], average="macro", zero_division=0))

    prec_per_cls = precision_score(y_true, y_pred, labels=[0, 1, 2], average=None, zero_division=0)
    rec_per_cls = recall_score(y_true, y_pred, labels=[0, 1, 2], average=None, zero_division=0)
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1, 2]).tolist()

    # Realized net trading P&L on selected BUY/SELL signals using net triple-barrier returns (after costs)
    trade_returns = np.where(
        y_pred == 1,
        long_net_returns,
        np.where(y_pred == 2, short_net_returns, 0.0),
    )
    active_rets = trade_returns[selected_mask]

    gross_profit = float(np.sum(active_rets[active_rets > 0])) if len(active_rets) > 0 else 0.0
    gross_loss = float(np.abs(np.sum(active_rets[active_rets < 0]))) if len(active_rets) > 0 else 0.0
    net_ret_sum = float(np.sum(active_rets)) if len(active_rets) > 0 else 0.0
    net_profit_after_costs = round(initial_capital * net_ret_sum, 2)
    profit_factor = round(gross_profit / gross_loss, 3) if gross_loss > 1e-9 else (9.99 if gross_profit > 0 else 0.0)

    wins = active_rets[active_rets > 0]
    losses = active_rets[active_rets < 0]
    avg_win = float(np.mean(wins)) if len(wins) > 0 else 0.0
    avg_loss = float(np.mean(losses)) if len(losses) > 0 else 0.0

    # Equity curve, max drawdown, and per-trade Sharpe ratio
    equity = initial_capital * np.cumprod(1.0 + active_rets) if len(active_rets) > 0 else np.array([initial_capital])
    peak = np.maximum.accumulate(np.concatenate(([initial_capital], equity)))[1:]
    drawdowns = (peak - equity) / np.maximum(peak, 1e-9)
    max_drawdown = float(np.max(drawdowns)) if len(drawdowns) > 0 else 0.0

    if len(active_rets) >= 2 and np.std(active_rets) > 1e-9:
        sharpe = float((np.mean(active_rets) / np.std(active_rets)) * np.sqrt(len(active_rets)))
    else:
        sharpe = 0.0

    return {
        "total_samples": n_total,
        "overall_directional_accuracy": round(overall_acc, 4),
        "selected_signal_accuracy": round(selected_acc, 4),
        "signal_coverage": round(signal_coverage, 4),
        "precision_macro": round(prec_macro, 4),
        "recall_macro": round(rec_macro, 4),
        "f1_macro": round(f1_macro, 4),
        "precision_by_class": {
            "no_trade": round(float(prec_per_cls[0]), 4),
            "buy": round(float(prec_per_cls[1]), 4),
            "sell": round(float(prec_per_cls[2]), 4),
        },
        "recall_by_class": {
            "no_trade": round(float(rec_per_cls[0]), 4),
            "buy": round(float(rec_per_cls[1]), 4),
            "sell": round(float(rec_per_cls[2]), 4),
        },
        "confusion_matrix": cm,
        "profit_factor": profit_factor,
        "net_profit_after_costs": net_profit_after_costs,
        "max_drawdown": round(max_drawdown, 4),
        "sharpe_ratio": round(sharpe, 3),
        "avg_win": round(avg_win, 6),
        "avg_loss": round(avg_loss, 6),
        "signal_counts": {
            "BUY": int(np.sum(y_pred == 1)),
            "SELL": int(np.sum(y_pred == 2)),
            "NO TRADE": int(np.sum(y_pred == 0)),
        },
    }

