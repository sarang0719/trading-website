"""Selective Prediction, Regime, Spread, Agreement & Expected-Reward Confidence Filter."""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class ConfidenceFilterConfig:
    no_trade_below: float = 0.42
    candidate_threshold: float = 0.48
    high_conf_threshold: float = 0.60
    min_conditional_edge: float = 0.56
    max_spread_to_atr: float = 0.35
    min_model_agreement: int = 2  # Out of 3 primary models (XGB, LGBM, BiLSTM)
    require_mtf_confirmation: bool = True
    allow_sideways_trading: bool = False
    allow_high_vol_trading: bool = False
    tp_atr_mult: float = 1.8
    sl_atr_mult: float = 1.2


def classify_confidence_tier(prob: float, cfg: ConfidenceFilterConfig = ConfidenceFilterConfig()) -> str:
    if prob < cfg.no_trade_below:
        return "NO_TRADE"
    if prob < cfg.candidate_threshold:
        return "WEAK_MONITOR"
    if prob < cfg.high_conf_threshold:
        return "CANDIDATE"
    return "HIGH_CONFIDENCE"


def evaluate_signal_gate(
    p_buy: float,
    p_sell: float,
    p_no_trade: float,
    market_regime: str,
    model_votes: Dict[str, str],
    mtf_confluence: float,
    spread_to_atr: float,
    atr: float,
    spread: float,
    cfg: ConfidenceFilterConfig = ConfidenceFilterConfig(),
    min_actionable_prob: Optional[float] = None,
) -> Tuple[str, str, List[str]]:
    """
    Apply selective filtering to decide BUY, SELL, or NO TRADE.
    Returns (final_signal, confidence_tier, reason_list).
    """
    reasons: List[str] = []
    threshold = min_actionable_prob if min_actionable_prob is not None else cfg.candidate_threshold

    if p_buy >= p_sell and p_buy >= p_no_trade:
        raw_dir = "BUY"
        top_prob = p_buy
    elif p_sell > p_buy and p_sell >= p_no_trade:
        raw_dir = "SELL"
        top_prob = p_sell
    else:
        return "NO TRADE", "NO_TRADE", [f"Highest probability is NO TRADE ({p_no_trade:.2f})"]

    tier = classify_confidence_tier(top_prob, cfg)

    # 1. Confidence threshold gate (<55% NO TRADE, 55-64% monitor unless frozen lower/higher)
    if top_prob < cfg.no_trade_below:
        return "NO TRADE", tier, [f"Calibrated probability {top_prob:.2f} below {cfg.no_trade_below:.2f} floor"]

    # 2. Regime filter: do not force trades in sideways, low_volatility, or unstable high_volatility
    if market_regime == "sideways" and not cfg.allow_sideways_trading:
        return "NO TRADE", tier, ["Filtered out: sideways market regime"]
    if market_regime == "low_volatility":
        return "NO TRADE", tier, ["Filtered out: low volatility squeeze"]
    if market_regime == "high_volatility" and not cfg.allow_high_vol_trading:
        return "NO TRADE", tier, ["Filtered out: unstable high volatility regime"]

    # Counter-trend safety check against strong regimes
    if market_regime == "strong_uptrend" and raw_dir == "SELL":
        return "NO TRADE", tier, ["Filtered out: SELL opposed to strong_uptrend regime"]
    if market_regime == "strong_downtrend" and raw_dir == "BUY":
        return "NO TRADE", tier, ["Filtered out: BUY opposed to strong_downtrend regime"]

    # 3. Spread / cost sanity filter
    if spread_to_atr > cfg.max_spread_to_atr:
        return "NO TRADE", tier, [f"Spread/ATR ratio {spread_to_atr:.2f} exceeds max {cfg.max_spread_to_atr:.2f}"]

    # Expected net reward check using conditional win prob among directional moves + directional dominance
    cond_win_prob = top_prob / max(p_buy + p_sell, 1e-6)
    if cond_win_prob < cfg.min_conditional_edge:
        return "NO TRADE", tier, [f"Directional dominance {cond_win_prob:.2f} below {cfg.min_conditional_edge:.2f}"]

    tp_dist = cfg.tp_atr_mult * max(atr, 1e-8)
    sl_dist = cfg.sl_atr_mult * max(atr, 1e-8)
    expected_reward = cond_win_prob * tp_dist - (1.0 - cond_win_prob) * sl_dist - max(spread, 0.0)
    if expected_reward <= 0:
        return "NO TRADE", tier, ["Negative expected net reward after spread and stop-loss risk"]

    # 4. Model agreement check
    agree_count = sum(1 for v in model_votes.values() if v == raw_dir)
    if len(model_votes) >= 2 and agree_count < cfg.min_model_agreement:
        return "NO TRADE", tier, [f"Insufficient model agreement ({agree_count}/{len(model_votes)} models agree on {raw_dir})"]

    # 5. Multi-timeframe confirmation
    if cfg.require_mtf_confirmation:
        if raw_dir == "BUY" and mtf_confluence < 0.0:
            return "NO TRADE", tier, ["Higher timeframes do not confirm BUY bias"]
        if raw_dir == "SELL" and mtf_confluence > 0.0:
            return "NO TRADE", tier, ["Higher timeframes do not confirm SELL bias"]

    if top_prob < threshold:
        return "NO TRADE", tier, [f"Weak signal ({top_prob:.2f} < actionable threshold {threshold:.2f}); monitoring"]

    reasons.append(f"Market regime favorable ({market_regime})")
    reasons.append(f"Model consensus {agree_count}/{len(model_votes)} aligned on {raw_dir} ({top_prob:.2f})")
    if abs(mtf_confluence) > 0:
        reasons.append("Higher timeframe trend confirmation")
    reasons.append("Acceptable spread and positive expected reward after costs")
    return raw_dir, tier, reasons

