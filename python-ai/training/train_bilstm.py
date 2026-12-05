"""Independent BiLSTM Trainer with validation-only sequence length selection (zero test leakage)."""

from typing import Any, Dict, List, Tuple
import numpy as np
import pandas as pd

from models.bilstm_model import BiLSTMTradingModel


def train_bilstm(
    X_train: pd.DataFrame,
    y_train: np.ndarray,
    X_val: pd.DataFrame,
    y_val: np.ndarray,
    seq_len_candidates: List[int] = [60],
    hidden_dim: int = 64,
    epochs: int = 20,
    batch_size: int = 128,
) -> Tuple[BiLSTMTradingModel, Dict[str, Any]]:
    """
    Test candidate sequence lengths strictly on the validation set.
    Selects the model with lowest validation loss; never touches the test set.
    """
    best_model: BiLSTMTradingModel | None = None
    best_val_loss = float("inf")
    val_history: Dict[int, Dict[str, float]] = {}

    for seq_len in seq_len_candidates:
        if len(X_train) <= seq_len + 10 or len(X_val) <= seq_len + 5:
            continue
        m = BiLSTMTradingModel(
            seq_len=seq_len,
            hidden_dim=hidden_dim,
            num_layers=2,
            dropout=0.25,
            epochs=epochs,
            batch_size=batch_size,
        )
        m.fit(X_train, y_train, X_val, y_val)
        val_history[seq_len] = {
            "val_loss": round(m.best_val_loss, 5),
            "val_acc": round(m.best_val_acc, 4),
        }
        if m.best_val_loss < best_val_loss:
            best_val_loss = m.best_val_loss
            best_model = m

    if best_model is None:
        fallback_seq = min(20, max(5, len(X_val) - 5))
        best_model = BiLSTMTradingModel(seq_len=fallback_seq, hidden_dim=hidden_dim, epochs=epochs, batch_size=batch_size)
        best_model.fit(X_train, y_train, X_val, y_val)

    return best_model, {
        "selected_seq_len": best_model.seq_len,
        "best_val_loss": round(best_model.best_val_loss, 5),
        "best_val_acc": round(best_model.best_val_acc, 4),
        "seq_len_validation": val_history,
    }

