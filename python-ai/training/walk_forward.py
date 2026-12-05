"""Chronological dataset splitting and walk-forward folds with purging and embargo."""

from dataclasses import dataclass
from typing import Iterator
import numpy as np
import pandas as pd


@dataclass(frozen=True)
class ChronologicalSplit:
    train_idx: np.ndarray
    val_idx: np.ndarray
    test_idx: np.ndarray


def _safe_end_idx(df: pd.DataFrame) -> np.ndarray:
    n = len(df)
    fallback = pd.Series(np.arange(n, dtype=float), index=df.index)
    return pd.to_numeric(df["label_end_idx"], errors="coerce").fillna(fallback).to_numpy(dtype=int)


def purged_chronological_split(
    df: pd.DataFrame,
    train_ratio: float = 0.60,
    val_ratio: float = 0.20,
    embargo_bars: int = 10,
) -> ChronologicalSplit:
    """
    Split chronologically into Train -> [Purge+Embargo] -> Validation -> [Purge+Embargo] -> Untouched Test.
    Prevents overlapping triple-barrier horizons from leaking across boundaries.
    """
    n = len(df)
    if n < 60:
        raise ValueError(f"Need at least 60 rows for chronological split, got {n}")

    raw_train_end = int(n * train_ratio)
    raw_val_end = int(n * (train_ratio + val_ratio))

    # Purge training rows whose label_end_idx overlaps into validation
    if "label_end_idx" in df.columns:
        end_idx_arr = _safe_end_idx(df)
        train_mask = (np.arange(n) < raw_train_end) & (end_idx_arr < raw_train_end)
        train_idx = np.where(train_mask)[0]
    else:
        train_idx = np.arange(0, max(1, raw_train_end - embargo_bars))

    val_start = raw_train_end + embargo_bars
    if "label_end_idx" in df.columns:
        end_idx_arr = _safe_end_idx(df)
        val_mask = (np.arange(n) >= val_start) & (np.arange(n) < raw_val_end) & (end_idx_arr < raw_val_end)
        val_idx = np.where(val_mask)[0]
    else:
        val_idx = np.arange(val_start, max(val_start + 1, raw_val_end - embargo_bars))

    test_start = raw_val_end + embargo_bars
    test_idx = np.arange(test_start, n)

    if len(train_idx) == 0 or len(val_idx) == 0 or len(test_idx) == 0:
        raise ValueError(
            f"Empty split produced (train={len(train_idx)}, val={len(val_idx)}, test={len(test_idx)}) for n={n}"
        )
    return ChronologicalSplit(train_idx=train_idx, val_idx=val_idx, test_idx=test_idx)


def walk_forward_folds(
    df: pd.DataFrame,
    n_splits: int = 3,
    min_train_ratio: float = 0.50,
    embargo_bars: int = 10,
) -> Iterator[ChronologicalSplit]:
    """Generate expanding-window chronological walk-forward folds with purging and embargo."""
    n = len(df)
    start_train_end = int(n * min_train_ratio)
    remaining = n - start_train_end
    step = max(30, remaining // (n_splits + 1))

    for fold in range(n_splits):
        tr_end = start_train_end + fold * step
        va_end = min(n - step, tr_end + step)
        te_end = min(n, va_end + step)
        if va_end <= tr_end + embargo_bars + 10 or te_end <= va_end + embargo_bars + 10:
            continue

        if "label_end_idx" in df.columns:
            end_idx_arr = _safe_end_idx(df)
            tr_idx = np.where((np.arange(n) < tr_end) & (end_idx_arr < tr_end))[0]
            va_idx = np.where((np.arange(n) >= tr_end + embargo_bars) & (np.arange(n) < va_end) & (end_idx_arr < va_end))[0]
        else:
            tr_idx = np.arange(0, tr_end - embargo_bars)
            va_idx = np.arange(tr_end + embargo_bars, va_end - embargo_bars)

        te_idx = np.arange(va_end + embargo_bars, te_end)
        if len(tr_idx) > 0 and len(va_idx) > 0 and len(te_idx) > 0:
            yield ChronologicalSplit(train_idx=tr_idx, val_idx=va_idx, test_idx=te_idx)
