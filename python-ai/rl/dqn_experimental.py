"""
Section 11: Experimental DQN Decision-Policy Module (strictly offline/simulation only).
Never connected to real-money order execution.
State: [p_no_trade, p_buy, p_sell, regime_id, position_state, atr_pct, spread_bps, roc_5]
Actions: 0=HOLD, 1=BUY, 2=SELL
Reward: realized net P&L - transaction costs - slippage - drawdown penalty.
"""

from collections import deque
import random
from typing import Any, Dict
import numpy as np
import pandas as pd
import torch
import torch.nn as nn


class QNetwork(nn.Module):
    def __init__(self, state_dim: int = 8, action_dim: int = 3):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(state_dim, 64),
            nn.ReLU(),
            nn.Linear(64, 64),
            nn.ReLU(),
            nn.Linear(64, action_dim),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class HistoricalDQNEnvironment:
    """Strictly causal historical trading simulator for experimental DQN policy evaluation."""

    def __init__(
        self,
        df_features: pd.DataFrame,
        model_probs: np.ndarray,
        commission_bps: float = 4.0,
        slippage_bps: float = 1.0,
    ):
        self.df = df_features.reset_index(drop=True)
        self.probs = model_probs
        self.cost_frac = (commission_bps + slippage_bps) / 10000.0
        self.reset()

    def reset(self) -> np.ndarray:
        self.idx = 0
        self.position = 0  # -1 short, 0 flat, +1 long
        self.equity = 1.0
        self.peak_equity = 1.0
        return self._state()

    def _state(self) -> np.ndarray:
        row = self.df.iloc[self.idx]
        p = self.probs[self.idx]
        return np.array(
            [
                float(p[0]),
                float(p[1]),
                float(p[2]),
                float(row.get("market_regime_id", 5)) / 5.0,
                float(self.position),
                float(row.get("atr_pct", 0.1)),
                float(row.get("spread_bps", 1.5)) / 10.0,
                float(row.get("roc_5", 0.0)),
            ],
            dtype=np.float32,
        )

    def step(self, action: int) -> tuple[np.ndarray, float, bool]:
        # action: 0=HOLD, 1=BUY(long), 2=SELL(short)
        target_pos = 0 if action == 0 else (1 if action == 1 else -1)
        turnover = abs(target_pos - self.position)
        tx_cost = turnover * self.cost_frac

        cur_close = float(self.df.iloc[self.idx]["close"])
        next_close = float(self.df.iloc[min(self.idx + 1, len(self.df) - 1)]["close"])
        bar_ret = (next_close - cur_close) / max(cur_close, 1e-8)

        pnl = target_pos * bar_ret - tx_cost
        self.equity *= (1.0 + pnl)
        self.peak_equity = max(self.peak_equity, self.equity)
        dd = (self.peak_equity - self.equity) / max(self.peak_equity, 1e-8)
        reward = pnl - 0.1 * dd - (0.0001 if target_pos != 0 else 0.0)

        self.position = target_pos
        self.idx += 1
        done = self.idx >= len(self.df) - 1
        return self._state(), float(reward), done


def run_experimental_dqn_vs_rules(
    df_features: pd.DataFrame,
    model_probs: np.ndarray,
    episodes: int = 5,
) -> Dict[str, Any]:
    """Train experimental DQN on historical slice and compare return against rule baseline."""
    if len(df_features) < 50:
        return {"error": "Insufficient rows for DQN simulation"}

    split = int(len(df_features) * 0.7)
    train_env = HistoricalDQNEnvironment(df_features.iloc[:split], model_probs[:split])
    eval_env = HistoricalDQNEnvironment(df_features.iloc[split:], model_probs[split:])

    q_net = QNetwork(8, 3)
    opt = torch.optim.Adam(q_net.parameters(), lr=1e-3)
    memory: deque = deque(maxlen=2000)
    gamma = 0.95
    eps = 0.25

    for _ in range(episodes):
        state = train_env.reset()
        done = False
        while not done:
            if random.random() < eps:
                action = random.randint(0, 2)
            else:
                with torch.no_grad():
                    action = int(torch.argmax(q_net(torch.tensor(state).unsqueeze(0))).item())
            next_state, reward, done = train_env.step(action)
            memory.append((state, action, reward, next_state, done))
            state = next_state

            if len(memory) >= 64:
                batch = random.sample(memory, 32)
                s_b = torch.tensor(np.array([b[0] for b in batch]), dtype=torch.float32)
                a_b = torch.tensor([b[1] for b in batch], dtype=torch.long)
                r_b = torch.tensor([b[2] for b in batch], dtype=torch.float32)
                ns_b = torch.tensor(np.array([b[3] for b in batch]), dtype=torch.float32)
                d_b = torch.tensor([b[4] for b in batch], dtype=torch.float32)

                q_vals = q_net(s_b).gather(1, a_b.unsqueeze(1)).squeeze(1)
                with torch.no_grad():
                    next_q = torch.max(q_net(ns_b), dim=1)[0]
                    target_q = r_b + gamma * next_q * (1.0 - d_b)
                loss = nn.functional.mse_loss(q_vals, target_q)
                opt.zero_grad()
                loss.backward()
                opt.step()

    # Evaluate DQN on held-out portion
    s = eval_env.reset()
    done = False
    while not done:
        with torch.no_grad():
            act = int(torch.argmax(q_net(torch.tensor(s).unsqueeze(0))).item())
        s, _, done = eval_env.step(act)

    # Evaluate simple rule baseline (trade when prob >= 0.60)
    rule_env = HistoricalDQNEnvironment(df_features.iloc[split:], model_probs[split:])
    rule_env.reset()
    for step_i in range(len(df_features.iloc[split:]) - 1):
        p = model_probs[split + step_i]
        act = 1 if p[1] >= 0.60 else (2 if p[2] >= 0.60 else 0)
        _, _, done = rule_env.step(act)
        if done:
            break

    return {
        "experimental_only": True,
        "dqn_eval_equity_multiplier": round(eval_env.equity, 4),
        "rule_baseline_equity_multiplier": round(rule_env.equity, 4),
        "dqn_outperformed_rules": eval_env.equity > rule_env.equity,
    }

