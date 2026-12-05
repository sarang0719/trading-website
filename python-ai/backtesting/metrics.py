"""Comprehensive financial backtest performance metrics (Section 12)."""

from typing import Any, Dict, List
import numpy as np

from backtesting.execution import TradeRecord


def compute_backtest_metrics(
    trades: List[TradeRecord],
    total_opportunities: int,
    initial_capital: float = 10000.0,
) -> Dict[str, Any]:
    total_trades = len(trades)
    coverage = (total_trades / total_opportunities) if total_opportunities > 0 else 0.0

    if total_trades == 0:
        return {
            "total_trades": 0,
            "winning_trades": 0,
            "losing_trades": 0,
            "win_rate": 0.0,
            "signal_coverage": round(coverage, 4),
            "gross_profit": 0.0,
            "net_profit": 0.0,
            "profit_factor": 0.0,
            "max_drawdown": 0.0,
            "sharpe_ratio": 0.0,
            "average_reward_risk": 0.0,
            "expectancy": 0.0,
            "max_consecutive_losses": 0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "final_equity": round(initial_capital, 2),
        }

    net_usd = np.array([t.net_pnl_usd for t in trades], dtype=float)
    gross_usd = np.array([initial_capital * (t.gross_pnl_pct / 100.0) for t in trades], dtype=float)

    wins = net_usd[net_usd > 0]
    losses = net_usd[net_usd <= 0]

    winning_trades = int(len(wins))
    losing_trades = int(len(losses))
    win_rate = winning_trades / total_trades

    gross_profit = float(np.sum(wins)) if winning_trades > 0 else 0.0
    gross_loss = float(np.abs(np.sum(losses))) if losing_trades > 0 else 0.0
    net_profit = float(np.sum(net_usd))
    profit_factor = round(gross_profit / gross_loss, 3) if gross_loss > 1e-9 else (9.99 if gross_profit > 0 else 0.0)

    avg_win = float(np.mean(wins)) if winning_trades > 0 else 0.0
    avg_loss = float(np.mean(losses)) if losing_trades > 0 else 0.0
    avg_rr = abs(avg_win / avg_loss) if abs(avg_loss) > 1e-9 else 0.0
    expectancy = float(np.mean(net_usd))

    # Consecutive losses
    max_consec_losses = 0
    cur_consec = 0
    for pnl in net_usd:
        if pnl <= 0:
            cur_consec += 1
            max_consec_losses = max(max_consec_losses, cur_consec)
        else:
            cur_consec = 0

    equity_curve = initial_capital + np.cumsum(net_usd)
    peak = np.maximum.accumulate(np.concatenate(([initial_capital], equity_curve)))[1:]
    drawdowns = (peak - equity_curve) / np.maximum(peak, 1e-9)
    max_dd = float(np.max(drawdowns)) if len(drawdowns) > 0 else 0.0

    ret_series = net_usd / initial_capital
    sharpe = (
        float((np.mean(ret_series) / np.std(ret_series)) * np.sqrt(len(ret_series)))
        if len(ret_series) >= 2 and np.std(ret_series) > 1e-9
        else 0.0
    )

    return {
        "total_trades": total_trades,
        "winning_trades": winning_trades,
        "losing_trades": losing_trades,
        "win_rate": round(win_rate, 4),
        "signal_coverage": round(coverage, 4),
        "gross_profit": round(float(np.sum(gross_usd)), 2),
        "net_profit": round(net_profit, 2),
        "profit_factor": profit_factor,
        "max_drawdown": round(max_dd, 4),
        "sharpe_ratio": round(sharpe, 3),
        "average_reward_risk": round(avg_rr, 3),
        "expectancy": round(expectancy, 2),
        "max_consecutive_losses": max_consec_losses,
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "final_equity": round(float(equity_curve[-1]), 2),
    }

