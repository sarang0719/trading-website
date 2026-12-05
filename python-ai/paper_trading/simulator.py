"""Live Paper-Trading Simulator: records every signal, simulates Bid/Ask entry/exit, tracks calibration."""

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from config import settings
from paper_trading.portfolio import PaperPortfolio, PaperPosition


class PaperTradingSimulator:
    """
    Paper-trading engine ONLY:
      - Records every generated prediction signal (BUY / SELL / NO TRADE).
      - Simulates position opening on actionable signals using Bid/Ask + spread + fees.
      - Settles simulated positions against live quotes or candle highs/lows.
      - Never places real orders or touches real wallet balances.
    """

    def __init__(self, state_path: Optional[str] = None, commission_bps: float = 4.0):
        self.state_path = state_path or os.path.join(settings.saved_models_dir, "paper_trading_state.json")
        self.commission_bps = commission_bps
        self.portfolio = PaperPortfolio()
        self.signal_history: List[Dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.state_path):
            return
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.portfolio.initial_capital = float(data.get("initial_capital", 10000.0))
            self.portfolio.cash = float(data.get("cash", 10000.0))
            self.portfolio.realized_pnl = float(data.get("realized_pnl", 0.0))
            self.portfolio.closed_trades = list(data.get("closed_trades", []))
            self.signal_history = list(data.get("signal_history", []))
            for k, p in data.get("open_positions", {}).items():
                self.portfolio.open_positions[k] = PaperPosition(**p)
        except Exception:
            pass

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        payload = {
            "initial_capital": self.portfolio.initial_capital,
            "cash": self.portfolio.cash,
            "realized_pnl": self.portfolio.realized_pnl,
            "open_positions": {k: v.__dict__ for k, v in self.portfolio.open_positions.items()},
            "closed_trades": self.portfolio.closed_trades[-500:],
            "signal_history": self.signal_history[-500:],
        }
        tmp = f"{self.state_path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, self.state_path)

    def record_prediction(self, prediction: Dict[str, Any]) -> Dict[str, Any]:
        """Record signal and open simulated paper position if signal is BUY/SELL and slot is free."""
        sym = str(prediction.get("symbol", "")).upper()
        tf = str(prediction.get("timeframe", "1m")).lower()
        sig = str(prediction.get("signal", "NO TRADE")).upper()
        probs = prediction.get("probabilities", {})
        pred_prob = max(float(probs.get("buy", 0.0)), float(probs.get("sell", 0.0)))

        signal_entry = {
            "signal_id": str(uuid.uuid4())[:12],
            "symbol": sym,
            "timeframe": tf,
            "signal": sig,
            "predicted_prob": round(pred_prob, 4),
            "probabilities": probs,
            "market_regime": prediction.get("market_regime", "uncertain"),
            "entry_price": prediction.get("entry_price"),
            "stop_loss": prediction.get("stop_loss"),
            "take_profit": prediction.get("take_profit"),
            "spread": prediction.get("spread"),
            "model_version": prediction.get("model_version"),
            "timestamp": prediction.get("timestamp") or datetime.now(timezone.utc).isoformat(),
            "status": "RECORDED",
        }

        pos_key = f"{sym}_{tf}"
        if (
            sig in ("BUY", "SELL")
            and pos_key not in self.portfolio.open_positions
            and prediction.get("entry_price")
            and prediction.get("stop_loss")
            and prediction.get("take_profit")
        ):
            entry_px = float(prediction["entry_price"])
            sl_px = float(prediction["stop_loss"])
            tp_px = float(prediction["take_profit"])
            spread = float(prediction.get("spread") or 0.0)
            sl_frac = max(abs(entry_px - sl_px) / max(entry_px, 1e-8), 1e-4)
            notional = min(self.portfolio.cash * 0.5, (self.portfolio.cash * 0.01) / sl_frac)
            comm_usd = notional * (self.commission_bps / 10000.0)

            self.portfolio.open_positions[pos_key] = PaperPosition(
                position_id=signal_entry["signal_id"],
                symbol=sym,
                timeframe=tf,
                side=sig,
                entry_price=entry_px,
                stop_loss=sl_px,
                take_profit=tp_px,
                notional_usd=round(notional, 2),
                spread_paid=round(spread, 5),
                commission_paid=round(comm_usd, 4),
                predicted_prob=round(pred_prob, 4),
                opened_at=signal_entry["timestamp"],
            )
            signal_entry["status"] = "SIMULATED_OPEN"

        self.signal_history.append(signal_entry)
        self.signal_history = self.signal_history[-500:]
        self._save()
        return signal_entry

    def update_on_market_tick(
        self,
        symbol: str,
        timeframe: str,
        bid: float,
        ask: float,
        bar_high: Optional[float] = None,
        bar_low: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        pos_key = f"{symbol.upper()}_{timeframe.lower()}"
        pos = self.portfolio.open_positions.get(pos_key)
        if pos is None:
            return None

        pos.bars_open += 1
        exit_px: Optional[float] = None
        exit_reason: Optional[str] = None
        hi = bar_high if bar_high is not None else max(bid, ask)
        lo = bar_low if bar_low is not None else min(bid, ask)

        if pos.side == "BUY":
            if lo <= pos.stop_loss or bid <= pos.stop_loss:
                exit_px = pos.stop_loss
                exit_reason = "SL"
            elif hi >= pos.take_profit or bid >= pos.take_profit:
                exit_px = pos.take_profit
                exit_reason = "TP"
            elif pos.bars_open >= pos.max_bars:
                exit_px = bid
                exit_reason = "TIME_EXIT"
        else:
            if hi >= pos.stop_loss or ask >= pos.stop_loss:
                exit_px = pos.stop_loss
                exit_reason = "SL"
            elif lo <= pos.take_profit or ask <= pos.take_profit:
                exit_px = pos.take_profit
                exit_reason = "TP"
            elif pos.bars_open >= pos.max_bars:
                exit_px = ask
                exit_reason = "TIME_EXIT"

        if exit_px is None:
            self._save()
            return None

        gross_frac = ((exit_px - pos.entry_price) / pos.entry_price) if pos.side == "BUY" else ((pos.entry_price - exit_px) / pos.entry_price)
        exit_comm = pos.notional_usd * (self.commission_bps / 10000.0)
        net_usd = pos.notional_usd * gross_frac - (pos.commission_paid + exit_comm)

        self.portfolio.cash += net_usd
        self.portfolio.realized_pnl += net_usd
        del self.portfolio.open_positions[pos_key]

        outcome = {
            "position_id": pos.position_id,
            "symbol": pos.symbol,
            "timeframe": pos.timeframe,
            "side": pos.side,
            "entry_price": pos.entry_price,
            "exit_price": round(exit_px, 5),
            "predicted_prob": pos.predicted_prob,
            "actual_win": net_usd > 0,
            "net_pnl_usd": round(net_usd, 2),
            "exit_reason": exit_reason,
            "opened_at": pos.opened_at,
            "closed_at": datetime.now(timezone.utc).isoformat(),
        }
        self.portfolio.closed_trades.append(outcome)
        self._save()
        return outcome

    def get_status(self) -> Dict[str, Any]:
        return {
            "mode": "PAPER_TRADING_SIMULATION_ONLY",
            "real_orders_disabled": True,
            "open_positions": [v.__dict__ for v in self.portfolio.open_positions.values()],
            "summary": self.portfolio.daily_and_weekly_summary(),
        }

    def get_signals(self, limit: int = 50) -> List[Dict[str, Any]]:
        return list(reversed(self.signal_history[-limit:]))

    def get_performance(self) -> Dict[str, Any]:
        return {
            **self.portfolio.daily_and_weekly_summary(),
            "recent_outcomes": list(reversed(self.portfolio.closed_trades[-50:])),
        }

