"""Chronological Event-Driven Backtesting Engine (zero look-ahead bias)."""

from typing import Any, Dict, List, Optional
import pandas as pd

from backtesting.execution import (
    ExecutionAssumptions,
    TradeRecord,
    compute_entry_price,
    resolve_bar_exit,
)
from backtesting.metrics import compute_backtest_metrics


class EventDrivenBacktester:
    """
    Simulates chronological bar-by-bar execution:
      - Signal evaluated on completed bar[t] close enters at bar[t+1] open (Bid/Ask + slippage).
      - Respects single-position non-overlapping execution.
      - Tracks SL, TP, conservative simultaneous hits, vertical time exit, spread, commission & slippage.
    """

    def __init__(
        self,
        assumptions: Optional[ExecutionAssumptions] = None,
        initial_capital: float = 10000.0,
    ):
        self.assumptions = assumptions or ExecutionAssumptions()
        self.initial_capital = initial_capital

    def run(
        self,
        df_bars: pd.DataFrame,
        signals: List[str],
        symbol: str,
        timeframe: str = "1m",
    ) -> Dict[str, Any]:
        if df_bars.empty or len(df_bars) < 3 or len(signals) != len(df_bars):
            raise ValueError("df_bars and signals must be non-empty and equal length")

        work = df_bars.reset_index(drop=True)
        n = len(work)
        o = pd.to_numeric(work["open"], errors="coerce").to_numpy(dtype=float)
        h = pd.to_numeric(work["high"], errors="coerce").to_numpy(dtype=float)
        l = pd.to_numeric(work["low"], errors="coerce").to_numpy(dtype=float)
        c = pd.to_numeric(work["close"], errors="coerce").to_numpy(dtype=float)
        atr = pd.to_numeric(work.get("atr_14", pd.Series(h - l)), errors="coerce").fillna(0.0).to_numpy(dtype=float)
        spread_arr = pd.to_numeric(work.get("spread", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).to_numpy(dtype=float)
        ts = pd.to_datetime(work["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ").tolist()

        trades: List[TradeRecord] = []
        equity = self.initial_capital
        equity_curve: List[Dict[str, Any]] = [{"timestamp": ts[0], "equity": round(equity, 2)}]

        i = 0
        trade_id = 0
        while i < n - 1:
            sig = str(signals[i]).upper()
            if sig not in ("BUY", "SELL"):
                i += 1
                continue

            entry_idx = i + 1
            mid_open = max(o[entry_idx], 1e-8)
            bar_spread = spread_arr[i] if spread_arr[i] > 0 else mid_open * (self.assumptions.default_spread_bps / 10000.0)
            cur_atr = max(atr[i], mid_open * 0.0005)

            entry_px = compute_entry_price(mid_open, sig, bar_spread, self.assumptions.slippage_bps)
            tp_dist = self.assumptions.tp_atr_mult * cur_atr
            sl_dist = self.assumptions.sl_atr_mult * cur_atr

            if sig == "BUY":
                tp_px = entry_px + tp_dist
                sl_px = entry_px - sl_dist
            else:
                tp_px = entry_px - tp_dist
                sl_px = entry_px + sl_dist

            exit_idx = min(n - 1, entry_idx + self.assumptions.max_holding_bars - 1)
            exit_px = c[exit_idx] - (bar_spread / 2.0) if sig == "BUY" else c[exit_idx] + (bar_spread / 2.0)
            exit_reason = "TIME_EXIT"

            for k in range(entry_idx, min(n, entry_idx + self.assumptions.max_holding_bars)):
                k_spread = spread_arr[k] if spread_arr[k] > 0 else bar_spread
                res = resolve_bar_exit(sig, h[k], l[k], sl_px, tp_px, k_spread, self.assumptions.slippage_bps)
                if res is not None:
                    exit_px, exit_reason = res
                    exit_idx = k
                    break

            gross_frac = ((exit_px - entry_px) / entry_px) if sig == "BUY" else ((entry_px - exit_px) / entry_px)
            comm_frac = (2.0 * self.assumptions.commission_bps) / 10000.0
            net_frac = gross_frac - comm_frac

            # Position notional scaled to risk budget (1R = risk_per_trade_frac * equity)
            sl_frac = max(sl_dist / entry_px, 1e-4)
            notional = min(equity, (equity * self.assumptions.risk_per_trade_frac) / sl_frac)
            net_usd = notional * net_frac
            equity += net_usd

            trade_id += 1
            rec = TradeRecord(
                trade_id=trade_id,
                symbol=symbol.upper(),
                timeframe=timeframe.lower(),
                side=sig,
                signal_time=ts[i],
                entry_time=ts[entry_idx],
                exit_time=ts[exit_idx],
                entry_price=round(entry_px, 5),
                exit_price=round(exit_px, 5),
                stop_loss=round(sl_px, 5),
                take_profit=round(tp_px, 5),
                spread_cost=round(bar_spread, 5),
                commission_cost=round(notional * comm_frac, 4),
                slippage_cost=round(notional * (self.assumptions.slippage_bps / 10000.0), 4),
                gross_pnl_pct=round(gross_frac * 100.0, 4),
                net_pnl_pct=round(net_frac * 100.0, 4),
                net_pnl_usd=round(net_usd, 2),
                exit_reason=exit_reason,
                holding_bars=(exit_idx - entry_idx) + 1,
            )
            trades.append(rec)
            equity_curve.append({"timestamp": ts[exit_idx], "equity": round(equity, 2)})

            # Advance past exit bar so trades never overlap unrealistically
            i = exit_idx + 1

        metrics = compute_backtest_metrics(trades, total_opportunities=n, initial_capital=self.initial_capital)
        return {
            "symbol": symbol.upper(),
            "timeframe": timeframe.lower(),
            "metrics": metrics,
            "equity_curve": equity_curve,
            "trades": [t.__dict__ for t in trades[-200:]],
        }

