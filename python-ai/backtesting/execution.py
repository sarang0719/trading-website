"""Backtest execution model with Bid/Ask spread, commission, slippage, and conservative barrier resolution."""

from dataclasses import dataclass
from typing import Optional


@dataclass
class TradeRecord:
    trade_id: int
    symbol: str
    timeframe: str
    side: str
    signal_time: str
    entry_time: str
    exit_time: str
    entry_price: float
    exit_price: float
    stop_loss: float
    take_profit: float
    spread_cost: float
    commission_cost: float
    slippage_cost: float
    gross_pnl_pct: float
    net_pnl_pct: float
    net_pnl_usd: float
    exit_reason: str  # TP | SL | TIME_EXIT
    holding_bars: int


@dataclass(frozen=True)
class ExecutionAssumptions:
    commission_bps: float = 4.0
    slippage_bps: float = 1.0
    default_spread_bps: float = 1.5
    tp_atr_mult: float = 1.8
    sl_atr_mult: float = 1.2
    max_holding_bars: int = 10
    risk_per_trade_frac: float = 0.01


def compute_entry_price(
    mid_open: float,
    side: str,
    spread: float,
    slippage_bps: float,
) -> float:
    half_sp = max(spread, 0.0) / 2.0
    slip = mid_open * (slippage_bps / 10000.0)
    if side == "BUY":
        return mid_open + half_sp + slip
    return mid_open - half_sp - slip


def resolve_bar_exit(
    side: str,
    bar_high: float,
    bar_low: float,
    stop_loss: float,
    take_profit: float,
    spread: float,
    slippage_bps: float,
) -> Optional[tuple[float, str]]:
    """
    Conservative candle barrier resolution:
      - Long exits at Bid (low - half_spread, high - half_spread).
      - Short exits at Ask (high + half_spread, low + half_spread).
      - If BOTH SL and TP trigger in the same bar, Stop Loss is assumed first.
    """
    half_sp = max(spread, 0.0) / 2.0
    if side == "BUY":
        bid_low = bar_low - half_sp
        bid_high = bar_high - half_sp
        if bid_low <= stop_loss:
            slip = stop_loss * (slippage_bps / 10000.0)
            return stop_loss - slip, "SL"
        if bid_high >= take_profit:
            return take_profit, "TP"
    else:
        ask_high = bar_high + half_sp
        ask_low = bar_low + half_sp
        if ask_high >= stop_loss:
            slip = stop_loss * (slippage_bps / 10000.0)
            return stop_loss + slip, "SL"
        if ask_low <= take_profit:
            return take_profit, "TP"
    return None

