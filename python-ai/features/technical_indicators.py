"""Strictly causal technical, volatility, price-action, volume, and structure indicators."""

from typing import Dict
import numpy as np
import pandas as pd


def compute_supertrend(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    atr: pd.Series,
    multiplier: float = 3.0,
) -> pd.Series:
    """Strictly causal Supertrend direction (+1 bullish, -1 bearish)."""
    hl2 = (high + low) / 2.0
    upper_basic = hl2 + multiplier * atr
    lower_basic = hl2 - multiplier * atr

    n = len(close)
    final_upper = upper_basic.to_numpy(dtype=float).copy()
    final_lower = lower_basic.to_numpy(dtype=float).copy()
    c_arr = close.to_numpy(dtype=float)
    direction = np.ones(n, dtype=float)

    for i in range(1, n):
        if upper_basic.iloc[i] < final_upper[i - 1] or c_arr[i - 1] > final_upper[i - 1]:
            final_upper[i] = upper_basic.iloc[i]
        else:
            final_upper[i] = final_upper[i - 1]

        if lower_basic.iloc[i] > final_lower[i - 1] or c_arr[i - 1] < final_lower[i - 1]:
            final_lower[i] = lower_basic.iloc[i]
        else:
            final_lower[i] = final_lower[i - 1]

        if direction[i - 1] == 1.0:
            direction[i] = -1.0 if c_arr[i] < final_lower[i] else 1.0
        else:
            direction[i] = 1.0 if c_arr[i] > final_upper[i] else -1.0

    return pd.Series(direction, index=close.index)


def compute_technical_indicators(
    df: pd.DataFrame,
    default_spread_bps: float = 1.5,
    commission_bps: float = 4.0,
) -> pd.DataFrame:
    """
    Compute all causal technical indicators using only past & current completed bar information.
    Zero look-ahead bias: no shift(-k), no global mean/std normalization.
    """
    work = df.copy()
    n = len(work)
    if n == 0:
        return work

    o = pd.to_numeric(work["open"], errors="coerce").astype(float)
    h = pd.to_numeric(work["high"], errors="coerce").astype(float)
    l = pd.to_numeric(work["low"], errors="coerce").astype(float)
    c = pd.to_numeric(work["close"], errors="coerce").astype(float)
    vol = pd.to_numeric(work.get("volume", pd.Series(1.0, index=work.index)), errors="coerce").fillna(0.0).astype(float)
    tick_vol = pd.to_numeric(work.get("tick_volume", vol), errors="coerce").fillna(0.0).astype(float)
    spread = pd.to_numeric(work.get("spread", pd.Series(0.0, index=work.index)), errors="coerce").fillna(0.0).clip(lower=0.0)

    safe_c = np.maximum(c, 1e-8)
    safe_range = np.maximum(h - l, 1e-8)

    cols: Dict[str, pd.Series | np.ndarray] = {}

    # ── 1. Trend Indicators ──
    for p in (9, 20, 50, 100, 200):
        cols[f"ema_{p}"] = c.ewm(span=p, adjust=False).mean()

    prev_c = c.shift(1).fillna(c.iloc[0])
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr_7 = tr.ewm(alpha=1.0 / 7.0, adjust=False).mean()
    atr_14 = tr.ewm(alpha=1.0 / 14.0, adjust=False).mean()
    safe_atr14 = np.maximum(atr_14, 1e-8)

    cols["atr_7"] = atr_7
    cols["atr_14"] = atr_14
    cols["atr_pct"] = (atr_14 / safe_c) * 100.0
    cols["atr_expansion"] = atr_14 / np.maximum(atr_14.rolling(20, min_periods=1).mean(), 1e-8)

    up_move = h - h.shift(1).fillna(h.iloc[0])
    down_move = l.shift(1).fillna(l.iloc[0]) - l
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=work.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=work.index)
    plus_di = 100.0 * plus_dm.ewm(alpha=1.0 / 14.0, adjust=False).mean() / safe_atr14
    minus_di = 100.0 * minus_dm.ewm(alpha=1.0 / 14.0, adjust=False).mean() / safe_atr14
    dx = 100.0 * (plus_di - minus_di).abs() / np.maximum(plus_di + minus_di, 1e-8)
    cols["adx_14"] = dx.ewm(alpha=1.0 / 14.0, adjust=False).mean().fillna(20.0)
    cols["plus_di"] = plus_di
    cols["minus_di"] = minus_di
    cols["supertrend_dir"] = compute_supertrend(h, l, c, atr_14, multiplier=3.0)

    for p in (9, 20, 50, 100, 200):
        ema_p = cols[f"ema_{p}"]
        cols[f"dist_ema_{p}_atr"] = (c - ema_p) / safe_atr14
    cols["ema_9_20_spread_atr"] = (cols["ema_9"] - cols["ema_20"]) / safe_atr14
    cols["ema_20_50_spread_atr"] = (cols["ema_20"] - cols["ema_50"]) / safe_atr14
    cols["ema_20_slope_atr"] = (cols["ema_20"] - cols["ema_20"].shift(3).fillna(cols["ema_20"])) / safe_atr14
    cols["ema_50_slope_atr"] = (cols["ema_50"] - cols["ema_50"].shift(5).fillna(cols["ema_50"])) / safe_atr14

    # ── 2. Momentum Indicators ──
    delta = c.diff().fillna(0.0)
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    for rp in (7, 14):
        ag = gain.ewm(alpha=1.0 / rp, adjust=False).mean()
        al = loss.ewm(alpha=1.0 / rp, adjust=False).mean()
        rs = ag / np.maximum(al, 1e-9)
        cols[f"rsi_{rp}"] = 100.0 - (100.0 / (1.0 + rs))

    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    macd_sig = macd.ewm(span=9, adjust=False).mean()
    macd_hist = macd - macd_sig
    cols["macd_atr"] = macd / safe_atr14
    cols["macd_signal_atr"] = macd_sig / safe_atr14
    cols["macd_hist_atr"] = macd_hist / safe_atr14

    l14 = l.rolling(14, min_periods=1).min()
    h14 = h.rolling(14, min_periods=1).max()
    stoch_k = ((c - l14) / np.maximum(h14 - l14, 1e-8)) * 100.0
    cols["stoch_k"] = stoch_k
    cols["stoch_d"] = stoch_k.rolling(3, min_periods=1).mean()
    cols["roc_5"] = c.pct_change(5).fillna(0.0) * 100.0
    cols["roc_10"] = c.pct_change(10).fillna(0.0) * 100.0

    # ── 3. Volatility Indicators ──
    bb_mid = c.rolling(20, min_periods=1).mean()
    bb_std = c.rolling(20, min_periods=1).std().fillna(0.0)
    bb_upper = bb_mid + 2.0 * bb_std
    bb_lower = bb_mid - 2.0 * bb_std
    cols["bb_upper_dist_atr"] = (bb_upper - c) / safe_atr14
    cols["bb_lower_dist_atr"] = (c - bb_lower) / safe_atr14
    cols["bb_width"] = (bb_upper - bb_lower) / np.maximum(bb_mid, 1e-8)
    cols["bb_pct_b"] = (c - bb_lower) / np.maximum(bb_upper - bb_lower, 1e-8)
    cols["rolling_std_20_pct"] = (bb_std / safe_c) * 100.0

    log_ret = np.log(safe_c / np.maximum(prev_c, 1e-8)).fillna(0.0)
    cols["realized_vol_10"] = log_ret.rolling(10, min_periods=1).std().fillna(0.0) * np.sqrt(10.0)
    cols["realized_vol_30"] = log_ret.rolling(30, min_periods=1).std().fillna(0.0) * np.sqrt(30.0)

    # ── 4. Price Action Features ──
    body = c - o
    upper_wick = h - np.maximum(o, c)
    lower_wick = np.minimum(o, c) - l
    cols["body_size_atr"] = body / safe_atr14
    cols["abs_body_ratio"] = body.abs() / safe_range
    cols["upper_wick_ratio"] = upper_wick / safe_range
    cols["lower_wick_ratio"] = lower_wick / safe_range
    cols["candle_range_atr"] = (h - l) / safe_atr14
    cols["clv"] = ((c - l) - (h - c)) / safe_range
    cols["pct_return_1"] = c.pct_change(1).fillna(0.0)
    cols["pct_return_3"] = c.pct_change(3).fillna(0.0)
    cols["log_return_1"] = log_ret
    cols["prev_return_1"] = cols["pct_return_1"].shift(1).fillna(0.0)
    cols["prev_return_2"] = cols["pct_return_1"].shift(2).fillna(0.0)

    # Causal consecutive bullish (+) / bearish (-) candle streak
    dirs = np.sign(body.to_numpy(dtype=float))
    streaks = np.zeros(n, dtype=float)
    cur = 0.0
    for i in range(n):
        if dirs[i] > 0:
            cur = cur + 1.0 if cur > 0 else 1.0
        elif dirs[i] < 0:
            cur = cur - 1.0 if cur < 0 else -1.0
        else:
            cur = 0.0
        streaks[i] = cur
    cols["consecutive_candles"] = streaks

    # ── 5. Volume Features ──
    vol_src = np.where(vol > 0, vol, tick_vol)
    vol_s = pd.Series(vol_src, index=work.index, dtype=float)
    vol_ma20 = vol_s.rolling(20, min_periods=1).mean()
    cols["tick_volume_norm"] = tick_vol / np.maximum(tick_vol.rolling(20, min_periods=1).mean(), 1e-8)
    cols["volume_ma_20"] = vol_ma20
    cols["relative_volume"] = vol_s / np.maximum(vol_ma20, 1e-8)
    cols["volume_change"] = vol_s.pct_change(1).replace([np.inf, -np.inf], 0.0).fillna(0.0).clip(-5.0, 5.0)

    # ── 6. Market Structure Features (Strictly Causal) ──
    # Use rolling window up to bar t (no centered windows!)
    swing_high_20 = h.rolling(20, min_periods=1).max()
    swing_low_20 = l.rolling(20, min_periods=1).min()
    prior_high_20 = h.shift(1).rolling(20, min_periods=1).max().fillna(h)
    prior_low_20 = l.shift(1).rolling(20, min_periods=1).min().fillna(l)

    cols["dist_swing_high_atr"] = (swing_high_20 - c) / safe_atr14
    cols["dist_swing_low_atr"] = (c - swing_low_20) / safe_atr14
    cols["resistance_zone_dist_atr"] = (h.rolling(50, min_periods=1).max() - c) / safe_atr14
    cols["support_zone_dist_atr"] = (c - l.rolling(50, min_periods=1).min()) / safe_atr14
    cols["breakout_up"] = (c > prior_high_20).astype(float)
    cols["breakout_down"] = (c < prior_low_20).astype(float)
    cols["trend_strength"] = (cols["adx_14"] / 50.0) * np.sign(cols["ema_20_50_spread_atr"])

    prev_h = h.shift(1).fillna(h)
    prev_l = l.shift(1).fillna(l)
    cols["hh_ll_state"] = np.where((h > prev_h) & (l > prev_l), 1.0, np.where((h < prev_h) & (l < prev_l), -1.0, 0.0))

    # ── 6B. QuantEdge v16 Causal Order Flow, Heikin Ashi, Dual SuperTrend, StochRSI & OTE ──
    ofd_delta = pd.Series(np.where((h - l) > 1e-8, (c - l) / safe_range, 0.5), index=work.index, dtype=float)
    ofd_ema = ofd_delta.ewm(span=10, adjust=False).mean()
    cols["ofd_delta"] = ofd_delta
    cols["ofd_buy_press"] = ((ofd_delta > 0.60) & (ofd_delta > ofd_ema)).astype(float)
    cols["ofd_sell_press"] = ((ofd_delta < 0.40) & (ofd_delta < ofd_ema)).astype(float)
    vol_norm_s = vol_s / np.maximum(vol_ma20, 1e-8)
    cum_ofd_s = ((2.0 * ofd_delta - 1.0) * vol_norm_s).cumsum()
    cum_ofd_ema = cum_ofd_s.ewm(span=20, adjust=False).mean()
    cum_ofd_std = (cum_ofd_s - cum_ofd_ema).rolling(20, min_periods=1).std().fillna(1.0)
    cols["cum_ofd_zscore"] = ((cum_ofd_s - cum_ofd_ema) / np.maximum(cum_ofd_std, 1e-8)).clip(-4.0, 4.0)

    ha_c = (o + h + l + c) * 0.25
    ha_o_arr = np.zeros(n, dtype=float)
    o_np = o.to_numpy(dtype=float)
    c_np = c.to_numpy(dtype=float)
    ha_c_np = ha_c.to_numpy(dtype=float)
    ha_o_arr[0] = (o_np[0] + c_np[0]) * 0.5
    for i in range(1, n):
        ha_o_arr[i] = (ha_o_arr[i - 1] + ha_c_np[i - 1]) * 0.5
    cols["ha_dir"] = np.where(ha_c_np > ha_o_arr, 1.0, np.where(ha_c_np < ha_o_arr, -1.0, 0.0))

    cols["supertrend_fast_dir"] = compute_supertrend(h, l, c, tr.ewm(alpha=1.0 / 10.0, adjust=False).mean(), multiplier=2.0)

    r14 = cols["rsi_14"]
    r_min = r14.rolling(14, min_periods=1).min()
    r_max = r14.rolling(14, min_periods=1).max()
    srsi_k = (((r14 - r_min) / np.maximum(r_max - r_min, 1e-8)) * 100.0).rolling(3, min_periods=1).mean()
    srsi_d = srsi_k.rolling(3, min_periods=1).mean()
    cols["stoch_rsi_k"] = srsi_k / 100.0
    cols["stoch_rsi_spread"] = (srsi_k - srsi_d) / 100.0

    fib_rng20 = np.maximum(swing_high_20 - swing_low_20, 1e-8)
    fib_pos20 = (c - swing_low_20) / fib_rng20
    cols["fib_pos_20"] = fib_pos20
    cols["in_ote_bull"] = ((fib_pos20 >= 0.214) & (fib_pos20 <= 0.382)).astype(float)
    cols["in_ote_bear"] = ((fib_pos20 >= 0.618) & (fib_pos20 <= 0.786)).astype(float)

    # ── 7. Market Context Features ──
    if "timestamp" in work.columns:
        ts_utc = pd.to_datetime(work["timestamp"], utc=True, errors="coerce")
        hour = ts_utc.dt.hour.fillna(0).astype(float)
        dow = ts_utc.dt.dayofweek.fillna(0).astype(float)
    else:
        hour = pd.Series(0.0, index=work.index)
        dow = pd.Series(0.0, index=work.index)

    cols["hour_utc"] = hour
    cols["hour_sin"] = np.sin(2.0 * np.pi * hour / 24.0)
    cols["hour_cos"] = np.cos(2.0 * np.pi * hour / 24.0)
    cols["day_of_week"] = dow
    # Session: 0=Asia (0-6), 1=London (7-12), 2=NY Overlap/US (13-20), 3=Late (21-23)
    cols["trading_session"] = np.where(hour < 7, 0.0, np.where(hour < 13, 1.0, np.where(hour < 21, 2.0, 3.0)))
    cols["in_kill_zone"] = (((hour >= 7) & (hour < 9)) | ((hour >= 12) & (hour < 14)) | ((hour >= 15) & (hour < 16))).astype(float)
    cols["in_silver_bullet"] = hour.isin([3.0, 10.0, 14.0]).astype(float)

    eff_spread = np.where(spread > 0, spread, safe_c * (default_spread_bps / 10000.0))
    cols["spread_bps"] = (eff_spread / safe_c) * 10000.0
    cols["spread_to_atr"] = eff_spread / safe_atr14
    cols["est_tx_cost_bps"] = cols["spread_bps"] + commission_bps

    feat_df = pd.DataFrame(cols, index=work.index)
    out = pd.concat([work, feat_df], axis=1)
    return out

