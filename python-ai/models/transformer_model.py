"""
Optional Experimental Transformer Classifier (Section 7).
Retained only if validation comparison outperforms BiLSTM without excessive complexity.
"""

from typing import Dict, Optional
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

from models.bilstm_model import BiLSTMTradingModel, build_sequences


class TransformerSequenceNet(nn.Module):
    def __init__(
        self,
        input_dim: int,
        seq_len: int = 60,
        d_model: int = 64,
        nhead: int = 4,
        num_layers: int = 2,
        dropout: float = 0.25,
        num_classes: int = 3,
    ):
        super().__init__()
        self.proj = nn.Sequential(
            nn.LayerNorm(input_dim),
            nn.Linear(input_dim, d_model),
            nn.GELU(),
        )
        self.pos_emb = nn.Parameter(torch.randn(1, seq_len, d_model) * 0.02)
        enc_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=nhead,
            dim_feedforward=d_model * 2,
            dropout=dropout,
            activation="gelu",
            batch_first=True,
        )
        self.encoder = nn.TransformerEncoder(enc_layer, num_layers=num_layers)
        self.head = nn.Sequential(
            nn.LayerNorm(d_model),
            nn.Dropout(dropout),
            nn.Linear(d_model, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        seq_len = x.shape[1]
        h = self.proj(x) + self.pos_emb[:, :seq_len, :]
        h = self.encoder(h)
        return self.head(h[:, -1, :])


class ExperimentalTransformerModel(BiLSTMTradingModel):
    """Experimental Transformer model matching BiLSTM's leak-free training/inference API."""

    def fit(
        self,
        X_train: pd.DataFrame,
        y_train: np.ndarray,
        X_val: pd.DataFrame,
        y_val: np.ndarray,
    ) -> "ExperimentalTransformerModel":
        torch.manual_seed(42)
        self.feature_columns = list(X_train.columns)
        self._fit_scaler(X_train[self.feature_columns].to_numpy(dtype=np.float32))

        X_tr_s = self._transform(X_train[self.feature_columns].to_numpy(dtype=np.float32))
        X_va_s = self._transform(X_val[self.feature_columns].to_numpy(dtype=np.float32))

        seq_tr, y_tr_seq = build_sequences(X_tr_s, y_train, self.seq_len)
        seq_va, y_va_seq = build_sequences(X_va_s, y_val, self.seq_len)
        if len(seq_tr) == 0 or len(seq_va) == 0:
            raise ValueError("Insufficient rows for experimental Transformer sequences")

        counts = np.maximum(np.bincount(y_tr_seq, minlength=3).astype(np.float32), 1.0)
        cls_weights = np.clip(np.sum(counts) / (3.0 * counts), 0.5, 4.0)

        self.net = TransformerSequenceNet(
            input_dim=len(self.feature_columns),
            seq_len=self.seq_len,
            d_model=64,
            nhead=4,
            num_layers=2,
            dropout=self.dropout,
            num_classes=3,
        ).to(self.device)

        criterion = nn.CrossEntropyLoss(weight=torch.tensor(cls_weights, dtype=torch.float32, device=self.device))
        optimizer = torch.optim.AdamW(self.net.parameters(), lr=self.lr, weight_decay=1e-4)

        tr_loader = DataLoader(TensorDataset(torch.tensor(seq_tr), torch.tensor(y_tr_seq)), batch_size=self.batch_size, shuffle=True)
        va_loader = DataLoader(TensorDataset(torch.tensor(seq_va), torch.tensor(y_va_seq)), batch_size=self.batch_size, shuffle=False)

        best_state: Optional[Dict[str, torch.Tensor]] = None
        self.best_val_loss = float("inf")
        self.best_val_acc = 0.0
        no_improve = 0

        for _ in range(1, self.epochs + 1):
            self.net.train()
            for bx, by in tr_loader:
                optimizer.zero_grad()
                loss = criterion(self.net(bx.to(self.device)), by.to(self.device))
                loss.backward()
                nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                optimizer.step()

            self.net.eval()
            val_loss = 0.0
            correct = 0
            total = 0
            with torch.no_grad():
                for bx, by in va_loader:
                    logits = self.net(bx.to(self.device))
                    val_loss += float(criterion(logits, by.to(self.device)).item()) * len(by)
                    correct += int((torch.argmax(logits, dim=1).cpu() == by).sum().item())
                    total += len(by)

            val_loss /= max(total, 1)
            val_acc = correct / max(total, 1)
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

