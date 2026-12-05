"""
Model 3: PyTorch 3-Class BiLSTM Sequential Classifier.
Leak-free design:
  - Feature scaler is fitted ONLY on training split.
  - Early stopping, LR scheduling, and best checkpoint selection use ONLY validation split.
  - Untouched test split is never inspected during training or tuning.
"""

import json
import os
from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, TensorDataset


def _select_device() -> torch.device:
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


class BiLSTMClassifierNet(nn.Module):
    def __init__(
        self,
        input_dim: int,
        hidden_dim: int = 64,
        num_layers: int = 2,
        dropout: float = 0.25,
        num_classes: int = 3,
    ):
        super().__init__()
        self.input_norm = nn.LayerNorm(input_dim)
        self.lstm = nn.LSTM(
            input_size=input_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            bidirectional=True,
            dropout=dropout if num_layers > 1 else 0.0,
        )
        self.head = nn.Sequential(
            nn.LayerNorm(hidden_dim * 2),
            nn.Dropout(dropout),
            nn.Linear(hidden_dim * 2, 64),
            nn.GELU(),
            nn.Dropout(dropout * 0.7),
            nn.Linear(64, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.input_norm(x)
        out, _ = self.lstm(x)
        last_hidden = out[:, -1, :]
        return self.head(last_hidden)


def build_sequences(
    X_scaled: np.ndarray,
    y: Optional[np.ndarray],
    seq_len: int,
) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    n = len(X_scaled)
    if n < seq_len:
        return np.empty((0, seq_len, X_scaled.shape[1]), dtype=np.float32), (
            np.empty((0,), dtype=np.int64) if y is not None else None
        )
    seqs = np.lib.stride_tricks.sliding_window_view(X_scaled, window_shape=seq_len, axis=0)
    # sliding_window_view shape: (n - seq_len + 1, features, seq_len) -> transpose to (N, seq_len, features)
    seqs = np.transpose(seqs, (0, 2, 1)).astype(np.float32)
    labels = y[seq_len - 1:].astype(np.int64) if y is not None else None
    return np.ascontiguousarray(seqs), labels


class BiLSTMTradingModel:
    def __init__(
        self,
        seq_len: int = 60,
        hidden_dim: int = 64,
        num_layers: int = 2,
        dropout: float = 0.25,
        lr: float = 1e-3,
        batch_size: int = 128,
        epochs: int = 25,
        patience: int = 6,
    ):
        self.seq_len = seq_len
        self.hidden_dim = hidden_dim
        self.num_layers = num_layers
        self.dropout = dropout
        self.lr = lr
        self.batch_size = batch_size
        self.epochs = epochs
        self.patience = patience

        self.device = _select_device()
        self.feature_columns: List[str] = []
        self.scaler_mean: Optional[np.ndarray] = None
        self.scaler_std: Optional[np.ndarray] = None
        self.net: Optional[BiLSTMClassifierNet] = None
        self.best_val_loss: float = float("inf")
        self.best_val_acc: float = 0.0

    def _fit_scaler(self, X_train: np.ndarray) -> None:
        clipped = np.clip(np.nan_to_num(X_train, nan=0.0, posinf=0.0, neginf=0.0), -1e6, 1e6)
        self.scaler_mean = np.mean(clipped, axis=0)
        self.scaler_std = np.maximum(np.std(clipped, axis=0), 1e-6)

    def _transform(self, X: np.ndarray) -> np.ndarray:
        assert self.scaler_mean is not None and self.scaler_std is not None
        clipped = np.clip(np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0), -1e6, 1e6)
        z = (clipped - self.scaler_mean) / self.scaler_std
        return np.clip(z, -6.0, 6.0).astype(np.float32)

    def fit(
        self,
        X_train: pd.DataFrame,
        y_train: np.ndarray,
        X_val: pd.DataFrame,
        y_val: np.ndarray,
    ) -> "BiLSTMTradingModel":
        torch.manual_seed(42)
        self.feature_columns = list(X_train.columns)
        self._fit_scaler(X_train[self.feature_columns].to_numpy(dtype=np.float32))

        X_tr_s = self._transform(X_train[self.feature_columns].to_numpy(dtype=np.float32))
        X_va_s = self._transform(X_val[self.feature_columns].to_numpy(dtype=np.float32))

        seq_tr, y_tr_seq = build_sequences(X_tr_s, y_train, self.seq_len)
        seq_va, y_va_seq = build_sequences(X_va_s, y_val, self.seq_len)
        if len(seq_tr) == 0 or len(seq_va) == 0:
            raise ValueError(f"Insufficient rows for seq_len={self.seq_len}: train={len(X_tr_s)}, val={len(X_va_s)}")

        # Compute class weights from training labels only
        counts = np.bincount(y_tr_seq, minlength=3).astype(np.float32)
        counts = np.maximum(counts, 1.0)
        cls_weights = np.sum(counts) / (3.0 * counts)
        cls_weights = np.clip(cls_weights, 0.5, 4.0)

        self.net = BiLSTMClassifierNet(
            input_dim=len(self.feature_columns),
            hidden_dim=self.hidden_dim,
            num_layers=self.num_layers,
            dropout=self.dropout,
            num_classes=3,
        ).to(self.device)

        criterion = nn.CrossEntropyLoss(weight=torch.tensor(cls_weights, dtype=torch.float32, device=self.device))
        optimizer = torch.optim.AdamW(self.net.parameters(), lr=self.lr, weight_decay=1e-4)
        scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="min", factor=0.5, patience=2)

        tr_loader = DataLoader(
            TensorDataset(torch.tensor(seq_tr), torch.tensor(y_tr_seq)),
            batch_size=self.batch_size,
            shuffle=True,
        )
        va_loader = DataLoader(
            TensorDataset(torch.tensor(seq_va), torch.tensor(y_va_seq)),
            batch_size=self.batch_size,
            shuffle=False,
        )

        best_state: Optional[Dict[str, torch.Tensor]] = None
        self.best_val_loss = float("inf")
        self.best_val_acc = 0.0
        no_improve = 0

        for _epoch in range(1, self.epochs + 1):
            self.net.train()
            for bx, by in tr_loader:
                bx = bx.to(self.device)
                by = by.to(self.device)
                optimizer.zero_grad()
                logits = self.net(bx)
                loss = criterion(logits, by)
                loss.backward()
                nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                optimizer.step()

            # Chronological validation loss (NEVER test data)
            self.net.eval()
            val_loss = 0.0
            correct = 0
            total = 0
            with torch.no_grad():
                for bx, by in va_loader:
                    bx = bx.to(self.device)
                    by = by.to(self.device)
                    logits = self.net(bx)
                    loss = criterion(logits, by)
                    val_loss += float(loss.item()) * len(by)
                    preds = torch.argmax(logits, dim=1)
                    correct += int((preds == by).sum().item())
                    total += len(by)

            val_loss /= max(total, 1)
            val_acc = correct / max(total, 1)
            scheduler.step(val_loss)

            if val_loss < self.best_val_loss - 1e-4:
                self.best_val_loss = val_loss
                self.best_val_acc = val_acc
                best_state = {k: v.detach().cpu().clone() for k, v in self.net.state_dict().items()}
                no_improve = 0
            else:
                no_improve += 1
                if no_improve >= self.patience:
                    break

        if best_state is not None:
            self.net.load_state_dict(best_state)
        self.net.eval()
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        """
        Return (len(X), 3) probabilities aligned to rows of X.
        Rows before seq_len - 1 receive neutral NO_TRADE prior [1, 0, 0] if sequence isn't full yet.
        """
        if self.net is None:
            raise RuntimeError("BiLSTMTradingModel is not fitted or loaded")

        work = X.copy()
        for col in self.feature_columns:
            if col not in work.columns:
                work[col] = 0.0
        X_s = self._transform(work[self.feature_columns].to_numpy(dtype=np.float32))
        n = len(X_s)

        out = np.zeros((n, 3), dtype=float)
        out[:, 0] = 1.0  # neutral NO_TRADE for insufficient warmup rows

        if n < self.seq_len:
            return out

        seqs, _ = build_sequences(X_s, None, self.seq_len)
        loader = DataLoader(TensorDataset(torch.tensor(seqs)), batch_size=256, shuffle=False)
        probs_list: List[np.ndarray] = []
        self.net.eval()
        with torch.no_grad():
            for (bx,) in loader:
                logits = self.net(bx.to(self.device))
                probs_list.append(F.softmax(logits, dim=1).cpu().numpy())

        all_probs = np.vstack(probs_list)
        out[self.seq_len - 1:] = all_probs
        return out

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return np.argmax(self.predict_proba(X), axis=1)

    def save(self, directory: str, prefix: str) -> str:
        if self.net is None:
            raise RuntimeError("Cannot save unfitted BiLSTMTradingModel")
        os.makedirs(directory, exist_ok=True)
        pt_path = os.path.join(directory, f"{prefix}_bilstm.pt")
        meta_path = os.path.join(directory, f"{prefix}_bilstm_meta.json")
        torch.save(
            {
                "state_dict": self.net.state_dict(),
                "input_dim": len(self.feature_columns),
                "seq_len": self.seq_len,
                "hidden_dim": self.hidden_dim,
                "num_layers": self.num_layers,
                "dropout": self.dropout,
                "scaler_mean": self.scaler_mean.tolist() if self.scaler_mean is not None else [],
                "scaler_std": self.scaler_std.tolist() if self.scaler_std is not None else [],
                "feature_columns": self.feature_columns,
            },
            pt_path,
        )
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "model_type": "bilstm",
                    "seq_len": self.seq_len,
                    "hidden_dim": self.hidden_dim,
                    "num_layers": self.num_layers,
                    "dropout": self.dropout,
                    "best_val_loss": round(self.best_val_loss, 6),
                    "best_val_acc": round(self.best_val_acc, 6),
                    "feature_columns": self.feature_columns,
                },
                f,
                indent=2,
            )
        return pt_path

    @classmethod
    def load(cls, directory: str, prefix: str) -> Optional["BiLSTMTradingModel"]:
        pt_path = os.path.join(directory, f"{prefix}_bilstm.pt")
        if not os.path.exists(pt_path):
            return None
        ckpt = torch.load(pt_path, map_location="cpu", weights_only=False)
        inst = cls(
            seq_len=int(ckpt["seq_len"]),
            hidden_dim=int(ckpt["hidden_dim"]),
            num_layers=int(ckpt["num_layers"]),
            dropout=float(ckpt["dropout"]),
        )
        inst.feature_columns = list(ckpt["feature_columns"])
        inst.scaler_mean = np.array(ckpt["scaler_mean"], dtype=np.float32)
        inst.scaler_std = np.array(ckpt["scaler_std"], dtype=np.float32)
        inst.net = BiLSTMClassifierNet(
            input_dim=int(ckpt["input_dim"]),
            hidden_dim=inst.hidden_dim,
            num_layers=inst.num_layers,
            dropout=inst.dropout,
            num_classes=3,
        ).to(inst.device)
        inst.net.load_state_dict(ckpt["state_dict"])
        inst.net.eval()
        return inst

