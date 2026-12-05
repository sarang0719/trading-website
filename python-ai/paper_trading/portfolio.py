"""Isolated Paper-Trading Portfolio Tracker (no real wallet access, no live orders)."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List


@dataclass
class PaperPosition:
    position_id: str
    symbol: str
    timeframe: str
    side: str
    entry_price: float
    stop_loss: float
    take_profit: float
    notional_usd: float
    spread_paid: float
    commission_paid: float
    predicted_prob: float
    opened_at: str
    bars_open: int = 0
    max_bars: int = 10


@dataclass
class PaperPortfolio:
    initial_capital: float = 10000.0
    cash: float = 10000.0
    realized_pnl: float = 0.0
    open_positions: Dict[str, PaperPosition] = field(default_factory=dict)
    closed_trades: List[Dict[str, Any]] = field(default_factory=list)

    def equity(self) -> float:
        return round(self.cash, 2)

    def daily_and_weekly_summary(self) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        daily_pnl = 0.0
        weekly_pnl = 0.0
        daily_count = 0
        weekly_count = 0

        for tr in self.closed_trades:
            try:
                closed_dt = datetime.fromisoformat(str(tr["closed_at"]).replace("Z", "+00:00"))
            except Exception:
                continue
            age_days = (now - closed_dt).total_seconds() / 86400.0
            pnl = float(tr.get("net_pnl_usd", 0.0))
            if age_days <= 1.0:
                daily_pnl += pnl
                daily_count += 1
            if age_days <= 7.0:
                weekly_pnl += pnl
                weekly_count += 1

        wins = sum(1 for t in self.closed_trades if t.get("net_pnl_usd", 0.0) > 0)
        total = len(self.closed_trades)
        win_rate = (wins / total) if total > 0 else 0.0
        avg_pred_prob = (
            sum(float(t.get("predicted_prob", 0.0)) for t in self.closed_trades) / total
            if total > 0
            else 0.0
        )

        return {
            "initial_capital": self.initial_capital,
            "current_equity": self.equity(),
            "realized_pnl": round(self.realized_pnl, 2),
            "total_closed_trades": total,
            "open_positions_count": len(self.open_positions),
            "realized_win_rate": round(win_rate, 4),
            "avg_predicted_probability": round(avg_pred_prob, 4),
            "calibration_gap": round(win_rate - avg_pred_prob, 4) if total > 0 else 0.0,
            "daily": {"trades": daily_count, "net_pnl": round(daily_pnl, 2)},
            "weekly": {"trades": weekly_count, "net_pnl": round(weekly_pnl, 2)},
        }

