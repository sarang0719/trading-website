"""
Triple-Barrier Labeling Engine with Bid/Ask execution, transaction costs,
conservative simultaneous-hit resolution, and purge/embargo horizon metadata.
"""

from dataclasses import dataclass
from typing import Tuple
import numpy as np
import pandas as pd


LABEL_NO_TRADE = 0
LABEL_BUY = 1
LABEL_SELL = 2


@dataclass(frozen=True)
class TripleBarrierConfig:
    tp_atr_mult: float = 1.8
    sl_atr_mult: float = 1.2
    max_holding_bars: int = 10
    commission_bps: float = 4.0
    slippage_bps: float = 1.0
    default_spread_bps: float = 1.5
    min_net_edge_bps: float = 1.0


def _evaluate_direction(
    entry_price: float,
    tp_price: float,
    sl_price: float,
    future_highs: np.ndarray,
    future_lows: np.ndarray,
    future_closes: np.ndarray,
    half_spread: float,
    side: str,
    round_trip_cost_frac: float,
) -> Tuple[int, float, int]:
    """
    Evaluate single-side barrier trajectory.
    Returns (outcome_code: +1 TP hit / -1 SL hit / 0 vertical exit, net_return_frac, bars_held).
    Conservative rule: if both TP and SL are touched in the same candle, SL wins (-1).
    """
    n_fut = len(future_closes)
    for step in range(n_fut):
        if side == "BUY":
            # Exiting long sells at bid
            bid_high = future_highs[step] - half_spread
            bid_low = future_lows[step] - half_spread
            hit_sl = bid_low <= sl_price
            hit_tp = bid_high >= tp_price
            if hit_sl:
                gross = (sl_price - entry_price) / entry_price
                return -1, gross - round_trip_cost_frac, step + 1
            if hit_tp:
                gross = (tp_price - entry_price) / entry_price
                return 1, gross - round_trip_cost_frac, step + 1
        else:
            # Exiting short buys back at ask
            ask_low = future_lows[step] + half_spread
            ask_high = future_highs[step] + half_spread
            hit_sl = ask_high >= sl_price
            hit_tp = ask_low <= tp_price
            if hit_sl:
                gross = (entry_price - sl_price) / entry_price
                return -1, gross - round_trip_cost_frac, step + 1
            if hit_tp:
                gross = (entry_price - tp_price) / entry_price
                return 1, gross - round_trip_cost_frac, step + 1

    # Vertical barrier exit at final bar
    final_exit = (future_closes[-1] - half_spread) if side == "BUY" else (future_closes[-1] + half_spread)
    gross = ((final_exit - entry_price) / entry_price) if side == "BUY" else ((entry_price - final_exit) / entry_price)
    return 0, gross - round_trip_cost_frac, n_fut


def apply_triple_barrier_labels(
    df: pd.DataFrame,
    cfg: TripleBarrierConfig = TripleBarrierConfig(),
) -> pd.DataFrame:
    """
    Generate cost-aware 3-class triple-barrier labels:
      0 = NO_TRADE (neither direction achieves clean positive net expectancy)
      1 = BUY
      2 = SELL

    Drops trailing `max_holding_bars` rows where future horizon is incomplete so
    training never sees unobserved targets, and records `label_end_idx` & `label_end_time`
    for strict chronological purging/embargo.
    """
    if df is None or len(df) <= cfg.max_holding_bars + 2:
        return pd.DataFrame()

    work = df.copy().reset_index(drop=True)
    n = len(work)
    h = pd.to_numeric(work["high"], errors="coerce").to_numpy(dtype=float)
    l = pd.to_numeric(work["low"], errors="coerce").to_numpy(dtype=float)
    c = pd.to_numeric(work["close"], errors="coerce").to_numpy(dtype=float)
    atr = pd.to_numeric(
        work.get("atr_14", work.get("ATR", pd.Series(h - l))),
        errors="coerce",
    ).fillna(0.0).to_numpy(dtype=float)
    spread = pd.to_numeric(work.get("spread", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).to_numpy(dtype=float)

    ts_arr = pd.to_datetime(work["timestamp"], utc=True).to_numpy() if "timestamp" in work.columns else np.arange(n)

    max_idx = n - cfg.max_holding_bars
    labels = np.zeros(max_idx, dtype=int)
    net_rets = np.zeros(max_idx, dtype=float)
    long_rets = np.zeros(max_idx, dtype=float)
    short_rets = np.zeros(max_idx, dtype=float)
    holding_bars = np.zeros(max_idx, dtype=int)
    end_indices = np.zeros(max_idx, dtype=int)
    end_times = np.empty(max_idx, dtype=ts_arr.dtype)
    sample_weights = np.ones(max_idx, dtype=float)

    cost_frac = (2.0 * cfg.commission_bps + 2.0 * cfg.slippage_bps) / 10000.0
    min_edge = cfg.min_net_edge_bps / 10000.0

    for i in range(max_idx):
        px = max(c[i], 1e-8)
        cur_atr = max(atr[i], px * 0.0005)
        bar_spread = spread[i] if spread[i] > 0 else px * (cfg.default_spread_bps / 10000.0)
        half_sp = bar_spread / 2.0

        tp_dist = cfg.tp_atr_mult * cur_atr
        sl_dist = cfg.sl_atr_mult * cur_atr

        fh = h[i + 1 : i + 1 + cfg.max_holding_bars]
        fl = l[i + 1 : i + 1 + cfg.max_holding_bars]
        fc = c[i + 1 : i + 1 + cfg.max_holding_bars]

        # Long trajectory (enter at ask)
        long_entry = px + half_sp
        l_out, l_ret, l_bars = _evaluate_direction(
            long_entry,
            long_entry + tp_dist,
            long_entry - sl_dist,
            fh,
            fl,
            fc,
            half_sp,
            "BUY",
            cost_frac,
        )

        # Short trajectory (enter at bid)
        short_entry = px - half_sp
        s_out, s_ret, s_bars = _evaluate_direction(
            short_entry,
            short_entry - tp_dist,
            short_entry + sl_dist,
            fh,
            fl,
            fc,
            half_sp,
            "SELL",
            cost_frac,
        )

        long_rets[i] = l_ret
        short_rets[i] = s_ret

        # Select BUY or SELL only if that side hits TP cleanly (or beats cost meaningfully)
        # while the opposite side fails.
        buy_win = (l_out == 1 or l_ret > min_edge) and (l_ret > s_ret) and (l_ret > 0)
        sell_win = (s_out == 1 or s_ret > min_edge) and (s_ret > l_ret) and (s_ret > 0)

        if buy_win and l_out == 1 and s_out != 1:
            labels[i] = LABEL_BUY
            net_rets[i] = l_ret
            holding_bars[i] = l_bars
        elif sell_win and s_out == 1 and l_out != 1:
            labels[i] = LABEL_SELL
            net_rets[i] = s_ret
            holding_bars[i] = s_bars
        elif buy_win and l_ret > max(min_edge * 2.0, s_ret + min_edge):
            labels[i] = LABEL_BUY
            net_rets[i] = l_ret
            holding_bars[i] = l_bars
        elif sell_win and s_ret > max(min_edge * 2.0, l_ret + min_edge):
            labels[i] = LABEL_SELL
            net_rets[i] = s_ret
            holding_bars[i] = s_bars
        else:
            labels[i] = LABEL_NO_TRADE
            net_rets[i] = 0.0
            holding_bars[i] = cfg.max_holding_bars

        end_idx = i + holding_bars[i]
        end_indices[i] = end_idx
        end_times[i] = ts_arr[min(end_idx, n - 1)]
        sample_weights[i] = float(np.clip(1.0 + abs(net_rets[i]) * 200.0, 0.75, 3.0))

    labeled = work.iloc[:max_idx].copy()
    labeled["target"] = labels
    labeled["realized_net_return"] = net_rets
    labeled["long_net_return"] = long_rets
    labeled["short_net_return"] = short_rets
    labeled["holding_bars"] = holding_bars
    labeled["label_end_idx"] = end_indices
    labeled["label_end_time"] = end_times
    labeled["sample_weight"] = sample_weights
    return labeled

