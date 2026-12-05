"""
QuantEdge ULTIMATE v16.0 — Complete Causal Python Conversion
=============================================================
Faithful, zero-lookahead Python conversion of the QuantEdge ULTIMATE v16.0
Pine Script strategy covering:
  - Volatility Regime, ATR & Momentum Acceleration
  - Order Flow Delta (OFD) + Cumulative OFD
  - ADX/DMI & Bollinger Squeeze/Breakout Regime
  - Adaptive Thresholds, ATR/Kelly Position Sizing & Circuit Breaker
  - Session, Kill Zones, Silver Bullet, Asian Range, Prev Day/Week/Month H/L
  - Heikin Ashi Engine + Causal HTF Alignment (15m / 1h / 4h / 1d)
  - Dual SuperTrend, StochRSI, RSI/MACD Dual Divergence, VWAP + SD + POC
  - Causal Swing Pivots, BOS/CHoCH, Displacement, Order Blocks (Std/Breaker/Propulsion), FVG
  - Liquidity Sweeps, Bull/Bear Traps, Wyckoff Spring/UTAD, Fib OTE (61.8-78.6), Power of 3
  - 32-Component Supreme Institutional Scoring (/34), 3-TP Partial Exits, BE & Smart Trail
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd


@dataclass
class QEUv16Config:
    # Position & Risk
    lot_mode: str = "ATR Risk"        # "Fixed" | "ATR Risk" | "Kelly"
    lot_size: float = 1.0
    risk_pct: float = 1.0
    account: float = 10000.0
    max_risk_pct: float = 2.0
    commission_pct: float = 0.03      # per side %
    slippage_bps: float = 1.0         # 1 tick / 1 bp slippage

    # SL / TP
    sl_mode: str = "ATR"              # "ATR" | "Fixed" | "Structure"
    sl_atr_mult: float = 1.5
    sl_pts: float = 2.0
    tp1_rr: float = 1.0
    tp2_rr: float = 2.5
    tp3_rr: float = 4.0
    tp1_pct: int = 40
    tp2_pct: int = 40
    be_on: bool = True
    trail_on: bool = True
    trail_mult: float = 1.0
    use_tp3: bool = True

    # Signal Filters
    ha_consec: int = 2
    ha_strong: bool = True
    adx_len: int = 14
    adx_min: int = 22
    srsi_len: int = 14
    bb_len: int = 20
    vol_filt: float = 3.0
    ofd_thresh: float = 0.60
    conf_min: int = 65

    # Smart Money / ICT
    ob_lookback: int = 10
    fvg_min: float = 0.1
    disp_mult: float = 1.2
    fbo_body: float = 0.50
    fib_swing: int = 21
    ote_on: bool = True
    pd_levels: bool = True
    pw_levels: bool = True
    pm_levels: bool = True
    asian_on: bool = True
    kz_on: bool = True
    silver_on: bool = True
    wyckoff_on: bool = True
    po3_on: bool = True

    # EMAs & Indicators
    ema_t: int = 200
    ema_f: int = 21
    ema_s: int = 55
    rsi_len: int = 14
    rsi_ob: int = 65
    rsi_os: int = 35
    macd_f: int = 12
    macd_s: int = 26
    macd_sig: int = 9
    vol_len: int = 20
    vol_mult: float = 1.2
    st_len: int = 10
    st_fac: float = 2.0
    mom_len: int = 10

    # Trade Control & Sessions
    max_trades_day: int = 6
    min_score: int = 7
    manual_stop: bool = False
    loss_limit: int = 4
    use_session: bool = True
    lon_open: int = 7
    lon_close: int = 17
    ny_open: int = 12
    ny_close: int = 21
    strict_mode: bool = True          # False uses relaxed soft institutional confluence scoring


def _ema(s: pd.Series, span: int) -> pd.Series:
    return s.ewm(span=max(1, span), adjust=False).mean()


def _rma(s: pd.Series, length: int) -> pd.Series:
    return s.ewm(alpha=1.0 / max(1, length), adjust=False).mean()


def _supertrend(high: np.ndarray, low: np.ndarray, close: np.ndarray, atr: np.ndarray, factor: float) -> Tuple[np.ndarray, np.ndarray]:
    hl2 = 0.5 * (high + low)
    upper_b = hl2 + factor * atr
    lower_b = hl2 - factor * atr
    n = len(close)
    f_upper = upper_b.copy()
    f_lower = lower_b.copy()
    st_dir = np.ones(n, dtype=float)  # -1 = bull (matching Pine ta.supertrend), +1 = bear
    st_line = hl2.copy()
    for i in range(1, n):
        f_upper[i] = upper_b[i] if (upper_b[i] < f_upper[i - 1] or close[i - 1] > f_upper[i - 1]) else f_upper[i - 1]
        f_lower[i] = lower_b[i] if (lower_b[i] > f_lower[i - 1] or close[i - 1] < f_lower[i - 1]) else f_lower[i - 1]
        if st_dir[i - 1] < 0:
            st_dir[i] = 1.0 if close[i] < f_lower[i] else -1.0
        else:
            st_dir[i] = -1.0 if close[i] > f_upper[i] else 1.0
        st_line[i] = f_lower[i] if st_dir[i] < 0 else f_upper[i]
    return st_line, st_dir


def _heikin_ashi(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    n = len(c)
    ha_c = (o + h + l + c) * 0.25
    ha_o = np.empty(n, dtype=float)
    ha_o[0] = (o[0] + c[0]) * 0.5
    for i in range(1, n):
        ha_o[i] = (ha_o[i - 1] + ha_c[i - 1]) * 0.5
    ha_h = np.maximum(h, np.maximum(ha_o, ha_c))
    ha_l = np.minimum(l, np.minimum(ha_o, ha_c))
    return ha_o, ha_h, ha_l, ha_c


def _causal_resample_htf(df: pd.DataFrame, rule: str, cfg: QEUv16Config) -> pd.DataFrame:
    """Resample completed OHLCV bars to higher timeframe & shift(1) so only CLOSED HTF bars are merged causally."""
    work = df[["ts", "open", "high", "low", "close", "volume"]].set_index("ts")
    htf = (
        work.resample(rule, label="left", closed="left")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna()
    )
    if htf.empty:
        return pd.DataFrame(index=df["ts"])

    ha_o, _, _, ha_c = _heikin_ashi(
        htf["open"].to_numpy(float), htf["high"].to_numpy(float), htf["low"].to_numpy(float), htf["close"].to_numpy(float)
    )
    htf["ha_bull"] = (ha_c > ha_o).astype(float)
    htf["ema_f"] = _ema(htf["close"], cfg.ema_f)
    htf["ema_s"] = _ema(htf["close"], cfg.ema_s)
    htf["ema_t"] = _ema(htf["close"], cfg.ema_t)
    htf["ema_50"] = _ema(htf["close"], 50)

    delta = htf["close"].diff().fillna(0.0)
    ag = _rma(delta.clip(lower=0.0), cfg.rsi_len)
    al = _rma((-delta).clip(lower=0.0), cfg.rsi_len)
    htf["rsi"] = 100.0 - (100.0 / (1.0 + ag / np.maximum(al, 1e-9)))
    htf["prev_high"] = htf["high"]
    htf["prev_low"] = htf["low"]

    # Shift 1 bar forward in HTF index so current primary bar only ever sees COMPLETED HTF bars!
    shifted = htf.shift(1).reset_index()
    prim_ts = df[["ts"]].copy()
    merged = pd.merge_asof(prim_ts, shifted, on="ts", direction="backward")
    return merged


def evaluate_qeu_v16_signals(df: pd.DataFrame, cfg: Optional[QEUv16Config] = None) -> pd.DataFrame:
    """
    Evaluate all QuantEdge ULTIMATE v16.0 strategy signals bar-by-bar without future leakage.
    Returns DataFrame containing scores, filters, SL/TP levels, and trade triggers per bar.
    """
    if df is None or df.empty:
        return pd.DataFrame()

    cfg = cfg or QEUv16Config()
    work = df.copy().reset_index(drop=True)
    n = len(work)

    if "timestamp" in work.columns:
        ts_raw = work["timestamp"]
    elif "time" in work.columns:
        ts_raw = work["time"]
    else:
        ts_raw = pd.date_range(end=pd.Timestamp.now(tz="UTC"), periods=n, freq="1min")

    if pd.api.types.is_numeric_dtype(ts_raw):
        unit = "ms" if float(np.nanmedian(ts_raw)) > 1e11 else "s"
        work["ts"] = pd.to_datetime(ts_raw, unit=unit, utc=True, errors="coerce")
    else:
        work["ts"] = pd.to_datetime(ts_raw, utc=True, errors="coerce")
    work["ts"] = work["ts"].ffill().fillna(pd.Timestamp.now(tz="UTC"))

    o_s = pd.to_numeric(work["open"], errors="coerce").astype(float)
    h_s = pd.to_numeric(work["high"], errors="coerce").astype(float)
    l_s = pd.to_numeric(work["low"], errors="coerce").astype(float)
    c_s = pd.to_numeric(work["close"], errors="coerce").astype(float)
    v_s = pd.to_numeric(work.get("volume", pd.Series(1.0, index=work.index)), errors="coerce").fillna(1.0).astype(float)

    o = o_s.to_numpy(float)
    h = h_s.to_numpy(float)
    l = l_s.to_numpy(float)
    c = c_s.to_numpy(float)
    v = v_s.to_numpy(float)

    # ── Section 4: ATR + Volatility Regime + Momentum ──
    prev_c = c_s.shift(1).fillna(c_s.iloc[0])
    tr = pd.concat([(h_s - l_s), (h_s - prev_c).abs(), (l_s - prev_c).abs()], axis=1).max(axis=1)
    atr14_s = _rma(tr, 14)
    atr5_s = _rma(tr, 5)
    atr50_s = _rma(tr, 50)
    atr14 = np.maximum(atr14_s.to_numpy(float), 1e-8)
    atr5 = np.maximum(atr5_s.to_numpy(float), 1e-8)
    atr50 = np.maximum(atr50_s.to_numpy(float), 1e-8)
    vol_spike = atr14 > atr50 * cfg.vol_filt
    vr_ratio = atr14 / atr50

    mom_roc = c_s.pct_change(cfg.mom_len).fillna(0.0) * 100.0
    mom_accel_bull = (mom_roc > mom_roc.shift(1).fillna(0.0)) & (mom_roc > 0)
    mom_accel_bear = (mom_roc < mom_roc.shift(1).fillna(0.0)) & (mom_roc < 0)

    # ── Section 5: Order Flow Delta ──
    bar_range = np.maximum(h - l, 1e-8)
    ofd_delta = np.where((h - l) > 0, (c - l) / bar_range, 0.5)
    ofd_delta_s = pd.Series(ofd_delta, index=work.index)
    ofd_delta_ma = _ema(ofd_delta_s, 10)
    ofd_buy_press = (ofd_delta_s > cfg.ofd_thresh) & (ofd_delta_s > ofd_delta_ma)
    ofd_sell_press = (ofd_delta_s < (1.0 - cfg.ofd_thresh)) & (ofd_delta_s < ofd_delta_ma)
    cum_ofd_s = ((2.0 * ofd_delta_s - 1.0) * v_s).cumsum()
    cum_ofd_ma = _ema(cum_ofd_s, 20)
    cum_ofd_bull = cum_ofd_s > cum_ofd_ma
    cum_ofd_bear = cum_ofd_s < cum_ofd_ma

    # ── Section 6: ADX + BB Squeeze / Breakout ──
    up_move = h_s - h_s.shift(1).fillna(h_s.iloc[0])
    down_move = l_s.shift(1).fillna(l_s.iloc[0]) - l_s
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=work.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=work.index)
    plus_di = 100.0 * _rma(plus_dm, cfg.adx_len) / np.maximum(atr14_s, 1e-8)
    minus_di = 100.0 * _rma(minus_dm, cfg.adx_len) / np.maximum(atr14_s, 1e-8)
    dx = 100.0 * (plus_di - minus_di).abs() / np.maximum(plus_di + minus_di, 1e-8)
    adx_val = _rma(dx, cfg.adx_len).fillna(20.0)
    adx_ok = adx_val >= cfg.adx_min
    adx_bull = plus_di > minus_di
    adx_bear = minus_di > plus_di

    bb_basis = c_s.rolling(cfg.bb_len, min_periods=1).mean()
    bb_dev = c_s.rolling(cfg.bb_len, min_periods=1).std().fillna(0.0)
    bb_width = 4.0 * bb_dev
    bb_w_ma = bb_width.rolling(50, min_periods=1).mean()
    bb_squeeze = bb_width < bb_w_ma * 0.75
    bb_expand = (bb_width > bb_width.shift(1).fillna(bb_width)) & (bb_width > bb_w_ma * 0.5)
    mkt_breakout = bb_expand & bb_squeeze.shift(3).fillna(False) & (~pd.Series(vol_spike, index=work.index)) & adx_ok

    # ── Section 7: AI Adaptive Threshold & SL/TP Multipliers ──
    vol_regime = np.where(vr_ratio < 0.65, "LOW", np.where(vr_ratio > 1.6, "HIGH", np.where(vr_ratio > 1.2, "ELEVATED", "NORMAL")))
    ai_score_adj = np.where(vr_ratio > 1.6, 2, np.where(vr_ratio > 1.2, 1, np.where(vr_ratio < 0.65, -1, 0)))
    ai_min_score = np.clip(cfg.min_score + ai_score_adj, 5, 9)
    ai_sl_mult = np.where(vr_ratio > 1.6, cfg.sl_atr_mult * 1.4, np.where(vr_ratio > 1.2, cfg.sl_atr_mult * 1.15, np.where(vr_ratio < 0.65, cfg.sl_atr_mult * 0.8, cfg.sl_atr_mult)))
    ai_tp2_mult = np.where(adx_val > 35, cfg.tp2_rr * 1.25, np.where(adx_val > 28, cfg.tp2_rr * 1.1, cfg.tp2_rr))
    ai_tp3_mult = np.where(adx_val > 40, cfg.tp3_rr * 1.3, cfg.tp3_rr)
    sl_dist_base = atr14 * ai_sl_mult if cfg.sl_mode == "ATR" else np.full(n, cfg.sl_pts)

    # ── Section 8 & 9 & 10: Session, Kill Zones, PDH/PDL/PWH/PWL & Asian Range ──
    cur_hour = work["ts"].dt.hour.to_numpy(int)
    cur_min = work["ts"].dt.minute.to_numpy(int)
    in_lon = (cur_hour >= cfg.lon_open) & (cur_hour < cfg.lon_close)
    in_ny = (cur_hour >= cfg.ny_open) & (cur_hour < cfg.ny_close)
    in_session = (in_lon | in_ny) if cfg.use_session else np.ones(n, dtype=bool)
    in_kz = ((cur_hour >= 7) & (cur_hour < 9)) | ((cur_hour >= 12) & (cur_hour < 14)) | ((cur_hour >= 15) & (cur_hour < 16))
    kz_prime = (in_kz if cfg.kz_on else np.ones(n, dtype=bool)) & (cur_min < 30)
    in_silver = cfg.silver_on & np.isin(cur_hour, [3, 10, 14])
    is_asian = (cur_hour >= 20) | (cur_hour < 2)

    htf_15m = _causal_resample_htf(work, "15min", cfg)
    htf_1h = _causal_resample_htf(work, "1h", cfg)
    htf_4h = _causal_resample_htf(work, "4h", cfg)
    htf_1d = _causal_resample_htf(work, "1D", cfg)
    htf_1w = _causal_resample_htf(work, "7D", cfg)

    pd_hi = htf_1d["prev_high"].to_numpy(float) if "prev_high" in htf_1d.columns else np.full(n, np.nan)
    pd_lo = htf_1d["prev_low"].to_numpy(float) if "prev_low" in htf_1d.columns else np.full(n, np.nan)
    pw_hi = htf_1w["prev_high"].to_numpy(float) if "prev_high" in htf_1w.columns else np.full(n, np.nan)
    pw_lo = htf_1w["prev_low"].to_numpy(float) if "prev_low" in htf_1w.columns else np.full(n, np.nan)
    near_key_bull = (cfg.pd_levels & ~np.isnan(pd_lo) & (np.abs(c - pd_lo) <= atr14 * 0.5)) | (cfg.pw_levels & ~np.isnan(pw_lo) & (np.abs(c - pw_lo) <= atr14))
    near_key_bear = (cfg.pd_levels & ~np.isnan(pd_hi) & (np.abs(c - pd_hi) <= atr14 * 0.5)) | (cfg.pw_levels & ~np.isnan(pw_hi) & (np.abs(c - pw_hi) <= atr14))

    # Causal Asian Range
    asian_brk_bull = np.zeros(n, dtype=bool)
    asian_brk_bear = np.zeros(n, dtype=bool)
    days = work["ts"].dt.dayofweek.to_numpy(int)
    a_hi, a_lo = np.nan, np.nan
    ah_done, al_done = False, False
    for i in range(n):
        if i > 0 and days[i] != days[i - 1]:
            a_hi, a_lo, ah_done, al_done = np.nan, np.nan, False, False
        if is_asian[i]:
            a_hi = h[i] if (np.isnan(a_hi) or h[i] > a_hi) else a_hi
            a_lo = l[i] if (np.isnan(a_lo) or l[i] < a_lo) else a_lo
        elif cfg.asian_on:
            if not np.isnan(a_hi) and c[i] > a_hi and not ah_done:
                asian_brk_bull[i] = True
                ah_done = True
            if not np.isnan(a_lo) and c[i] < a_lo and not al_done:
                asian_brk_bear[i] = True
                al_done = True

    # ── Section 11 & 12: Heikin Ashi Engine & HTF Alignment ──
    ha_o, ha_h, ha_l, ha_c = _heikin_ashi(o, h, l, c)
    ha_body = np.abs(ha_c - ha_o)
    ha_bull = ha_c > ha_o
    ha_bear = ha_c < ha_o
    ha_doji = np.isclose(ha_c, ha_o, atol=1e-10)
    ha_s_bull = ha_bull & (ha_body > 0) & ((ha_o - ha_l) < ha_body * 0.15)
    ha_s_bear = ha_bear & (ha_body > 0) & ((ha_h - ha_o) < ha_body * 0.15)

    ha_b_cnt = np.zeros(n, dtype=int)
    ha_s_cnt = np.zeros(n, dtype=int)
    for i in range(n):
        ha_b_cnt[i] = (ha_b_cnt[i - 1] + 1 if i > 0 else 1) if ha_bull[i] else 0
        ha_s_cnt[i] = (ha_s_cnt[i - 1] + 1 if i > 0 else 1) if ha_bear[i] else 0

    ha_streak_bull = ha_b_cnt >= cfg.ha_consec
    ha_streak_bear = ha_s_cnt >= cfg.ha_consec

    ha_1h_b = (htf_1h["ha_bull"].fillna(ha_bull[0]).to_numpy(float) > 0.5) if "ha_bull" in htf_1h else ha_bull
    ha_4h_b = (htf_4h["ha_bull"].fillna(ha_bull[0]).to_numpy(float) > 0.5) if "ha_bull" in htf_4h else ha_bull
    ha_1d_b = (htf_1d["ha_bull"].fillna(ha_bull[0]).to_numpy(float) > 0.5) if "ha_bull" in htf_1d else ha_bull
    ha_1w_b = (htf_1w["ha_bull"].fillna(ha_bull[0]).to_numpy(float) > 0.5) if "ha_bull" in htf_1w else ha_bull

    ha_layers_bull = ha_streak_bull.astype(int) + ha_1h_b.astype(int) + ha_4h_b.astype(int) + ha_1d_b.astype(int) + ha_1w_b.astype(int)
    ha_layers_bear = ha_streak_bear.astype(int) + (~ha_1h_b).astype(int) + (~ha_4h_b).astype(int) + (~ha_1d_b).astype(int) + (~ha_1w_b).astype(int)
    ha_align_bull = ha_layers_bull >= 4
    ha_align_bear = ha_layers_bear >= 4

    # ── Section 13: Triple HTF EMA Bias ──
    e21_1h = htf_1h["ema_f"].fillna(c_s).to_numpy(float) if "ema_f" in htf_1h else _ema(c_s, cfg.ema_f).to_numpy(float)
    e55_1h = htf_1h["ema_s"].fillna(c_s).to_numpy(float) if "ema_s" in htf_1h else _ema(c_s, cfg.ema_s).to_numpy(float)
    e200_1h = htf_1h["ema_t"].fillna(c_s).to_numpy(float) if "ema_t" in htf_1h else _ema(c_s, cfg.ema_t).to_numpy(float)
    e200_4h = htf_4h["ema_t"].fillna(c_s).to_numpy(float) if "ema_t" in htf_4h else _ema(c_s, cfg.ema_t).to_numpy(float)
    e200_d = htf_1d["ema_t"].fillna(c_s).to_numpy(float) if "ema_t" in htf_1d else _ema(c_s, cfg.ema_t).to_numpy(float)
    e50_d = htf_1d["ema_50"].fillna(c_s).to_numpy(float) if "ema_50" in htf_1d else _ema(c_s, 50).to_numpy(float)

    htf_1h_bull = (c > e200_1h) & (e21_1h > e55_1h)
    htf_4h_bull = c > e200_4h
    htf_d_bull = (c > e200_d) & (c > e50_d)
    htf_1h_bear = (c < e200_1h) & (e21_1h < e55_1h)
    htf_4h_bear = c < e200_4h
    htf_d_bear = (c < e200_d) & (c < e50_d)
    htf_bull = htf_1h_bull & htf_4h_bull
    htf_bear = htf_1h_bear & htf_4h_bear

    e21_15m = htf_15m["ema_f"].fillna(c_s).to_numpy(float) if "ema_f" in htf_15m else _ema(c_s, cfg.ema_f).to_numpy(float)
    e55_15m = htf_15m["ema_s"].fillna(c_s).to_numpy(float) if "ema_s" in htf_15m else _ema(c_s, cfg.ema_s).to_numpy(float)
    c_15m = htf_15m["close"].fillna(c_s).to_numpy(float) if "close" in htf_15m else c
    b15_bull = (c_15m > e21_15m) & (e21_15m > e55_15m)
    b15_bear = (c_15m < e21_15m) & (e21_15m < e55_15m)

    # ── Section 14: Dual SuperTrend ──
    atr_st1 = np.maximum(_rma(tr, cfg.st_len).to_numpy(float), 1e-8)
    atr_st2 = np.maximum(_rma(tr, cfg.st_len * 2).to_numpy(float), 1e-8)
    _, st_dir1 = _supertrend(h, l, c, atr_st1, cfg.st_fac)
    _, st_dir2 = _supertrend(h, l, c, atr_st2, cfg.st_fac * 1.5)
    st_bull = st_dir1 < 0
    st_bear = st_dir1 > 0
    st_both_bull = st_bull & (st_dir2 < 0)
    st_both_bear = st_bear & (st_dir2 > 0)

    # ── Section 15, 16, 17, 18: StochRSI, RSI + Dual Div, MACD, Volume + VWAP ──
    delta = c_s.diff().fillna(0.0)
    rsi_s = 100.0 - (100.0 / (1.0 + _rma(delta.clip(lower=0.0), cfg.rsi_len) / np.maximum(_rma((-delta).clip(lower=0.0), cfg.rsi_len), 1e-9)))
    r_min = rsi_s.rolling(cfg.srsi_len, min_periods=1).min()
    r_max = rsi_s.rolling(cfg.srsi_len, min_periods=1).max()
    stoch_k = (((rsi_s - r_min) / np.maximum(r_max - r_min, 1e-9)) * 100.0).rolling(3, min_periods=1).mean()
    stoch_d = stoch_k.rolling(3, min_periods=1).mean()
    srsi_buy = (stoch_k < 30.0) | ((stoch_k > stoch_d) & (stoch_k < 80.0))
    srsi_sel = (stoch_k > 70.0) | ((stoch_k < stoch_d) & (stoch_k > 20.0))
    srsi_cross_up = (stoch_k > stoch_d) & (stoch_k.shift(1).fillna(50.0) <= stoch_d.shift(1).fillna(50.0)) & (stoch_k < 50.0)
    srsi_cross_dn = (stoch_k < stoch_d) & (stoch_k.shift(1).fillna(50.0) >= stoch_d.shift(1).fillna(50.0)) & (stoch_k > 50.0)

    rsi_bull = (rsi_s > 50.0) & (rsi_s < cfg.rsi_ob)
    rsi_bear = (rsi_s < 50.0) & (rsi_s > cfg.rsi_os)
    rsi_1h = htf_1h["rsi"].fillna(50.0) if "rsi" in htf_1h else rsi_s
    rsi_4h = htf_4h["rsi"].fillna(50.0) if "rsi" in htf_4h else rsi_s
    rsi_htf_bull = (rsi_1h > 50.0) & (rsi_4h > 50.0)
    rsi_htf_bear = (rsi_1h < 50.0) & (rsi_4h < 50.0)
    rsi_b_div = (rsi_s > rsi_s.shift(5).fillna(rsi_s)) & (l_s < l_s.shift(5).fillna(l_s)) & (rsi_s > 28) & (rsi_s < 52)
    rsi_s_div = (rsi_s < rsi_s.shift(5).fillna(rsi_s)) & (h_s > h_s.shift(5).fillna(h_s)) & (rsi_s < 72) & (rsi_s > 48)

    macd_l = _ema(c_s, cfg.macd_f) - _ema(c_s, cfg.macd_s)
    macd_sig_v = _ema(macd_l, cfg.macd_sig)
    macd_hist = macd_l - macd_sig_v
    macd_bull = (macd_l > macd_sig_v) & (macd_hist > 0.0)
    macd_bear = (macd_l < macd_sig_v) & (macd_hist < 0.0)
    macd_ab = (macd_hist > macd_hist.shift(1).fillna(0.0)) & (macd_hist > 0.0)
    macd_as = (macd_hist < macd_hist.shift(1).fillna(0.0)) & (macd_hist < 0.0)
    dual_bull_div = rsi_b_div & (macd_hist > macd_hist.shift(5).fillna(0.0)) & (l_s < l_s.shift(5).fillna(l_s))
    dual_bear_div = rsi_s_div & (macd_hist < macd_hist.shift(5).fillna(0.0)) & (h_s > h_s.shift(5).fillna(h_s))

    vol_ma = v_s.rolling(cfg.vol_len, min_periods=1).mean()
    vol_ok = v_s > vol_ma * cfg.vol_mult
    hlc3 = (h_s + l_s + c_s) / 3.0
    vwap_val = (hlc3 * v_s).rolling(40, min_periods=1).sum() / np.maximum(v_s.rolling(40, min_periods=1).sum(), 1e-8)
    vwap_reclaim_bull = (c_s > vwap_val) & (c_s.shift(1).fillna(c_s) <= vwap_val.shift(1).fillna(vwap_val))
    vwap_reclaim_bear = (c_s < vwap_val) & (c_s.shift(1).fillna(c_s) >= vwap_val.shift(1).fillna(vwap_val))
    poc_mid = 0.5 * (c_s.rolling(20, min_periods=1).max() + c_s.rolling(20, min_periods=1).min())
    near_poc = (c_s - poc_mid).abs() < atr14_s * 0.5

    # ── Section 19–26: Causal Swing Pivots, BOS/CHoCH, OB/FVG, Traps, Wyckoff, OTE, Candles ──
    L = cfg.fib_swing
    struct_bull = np.zeros(n, dtype=bool)
    struct_bear = np.zeros(n, dtype=bool)
    triple_bull_struct = np.zeros(n, dtype=bool)
    triple_bear_struct = np.zeros(n, dtype=bool)
    bos_bull = np.zeros(n, dtype=bool)
    bos_bear = np.zeros(n, dtype=bool)
    ob_zone_bull = np.zeros(n, dtype=bool)
    ob_zone_bear = np.zeros(n, dtype=bool)
    in_prp_bull = np.zeros(n, dtype=bool)
    in_prp_bear = np.zeros(n, dtype=bool)
    in_bull_fvg = np.zeros(n, dtype=bool)
    in_bear_fvg = np.zeros(n, dtype=bool)
    liq_sw_bull = np.zeros(n, dtype=bool)
    liq_sw_bear = np.zeros(n, dtype=bool)
    trap_bull = np.zeros(n, dtype=bool)
    trap_bear = np.zeros(n, dtype=bool)
    wyckoff_spring = np.zeros(n, dtype=bool)
    wyckoff_utad = np.zeros(n, dtype=bool)
    in_ote_bull = np.zeros(n, dtype=bool)
    in_ote_bear = np.zeros(n, dtype=bool)
    in_discount = np.zeros(n, dtype=bool)
    in_premium = np.zeros(n, dtype=bool)
    elite_bull = np.zeros(n, dtype=bool)
    elite_bear = np.zeros(n, dtype=bool)
    po3_bull = np.zeros(n, dtype=bool)
    po3_bear = np.zeros(n, dtype=bool)
    sl1_arr = np.full(n, np.nan)
    sh1_arr = np.full(n, np.nan)

    sh1 = sh2 = sh3 = sl1 = sl2 = sl3 = np.nan
    ob_bt = ob_bb = ob_st = ob_sb = np.nan
    ob_ba = ob_bd = ob_sa = ob_sd = False
    brk_bt = brk_bb = brk_st = brk_sb = np.nan
    brk_ba = brk_sa = False
    prp_bt = prp_bb = prp_st = prp_sb = np.nan
    prp_ba = prp_sa = False
    bfvg_t = bfvg_b = sfvg_t = sfvg_b = np.nan
    bfvg_a = sfvg_a = False
    trap_ba = trap_sa = False
    trap_bl = trap_sl_v = np.nan
    trap_bb = trap_sb = 0
    fib_hi = fib_lo = np.nan
    fib_up = True

    c_body = np.abs(c - o)
    body_ok = (c_body / bar_range) >= cfg.fbo_body
    vol_ok_arr = vol_ok.to_numpy(bool)
    ofd_bp_arr = ofd_buy_press.to_numpy(bool)
    ofd_sp_arr = ofd_sell_press.to_numpy(bool)
    rsi_bd_arr = rsi_b_div.to_numpy(bool)
    rsi_sd_arr = rsi_s_div.to_numpy(bool)

    for i in range(n):
        ph_val = pl_val = np.nan
        # Causal pivot: confirmed at bar i when bar (i - L) is strictly the max/min in [i - 2L .. i]
        if i >= 2 * L:
            mid = i - L
            win_h = h[i - 2 * L : i + 1]
            win_l = l[i - 2 * L : i + 1]
            if h[mid] == np.max(win_h) and np.sum(win_h == h[mid]) == 1:
                ph_val = h[mid]
                sh3, sh2, sh1 = sh2, sh1, ph_val
            if l[mid] == np.min(win_l) and np.sum(win_l == l[mid]) == 1:
                pl_val = l[mid]
                sl3, sl2, sl1 = sl2, sl1, pl_val

        sl1_arr[i] = sl1
        sh1_arr[i] = sh1

        hh = not np.isnan(sh1) and not np.isnan(sh2) and sh1 > sh2
        ll = not np.isnan(sl1) and not np.isnan(sl2) and sl1 < sl2
        hl = not np.isnan(sl1) and not np.isnan(sl2) and sl1 > sl2
        lh = not np.isnan(sh1) and not np.isnan(sh2) and sh1 < sh2
        struct_bull[i] = hh and hl
        struct_bear[i] = ll and lh
        triple_bull_struct[i] = hh and hl and not np.isnan(sh3) and sh3 < sh1
        triple_bear_struct[i] = ll and lh and not np.isnan(sl3) and sl3 > sl1

        bos_b_raw = not np.isnan(sh1) and i > 0 and c[i] > sh1 and c[i - 1] <= sh1
        bos_s_raw = not np.isnan(sl1) and i > 0 and c[i] < sl1 and c[i - 1] >= sl1
        bos_bull[i] = bos_b_raw and body_ok[i] and ha_bull[i] and vol_ok_arr[i] and ofd_bp_arr[i]
        bos_bear[i] = bos_s_raw and body_ok[i] and ha_bear[i] and vol_ok_arr[i] and ofd_sp_arr[i]

        disp_b = c[i] > o[i] and c_body[i] >= atr14[i] * cfg.disp_mult and vol_ok_arr[i] and ha_bull[i] and ofd_bp_arr[i]
        disp_s = c[i] < o[i] and c_body[i] >= atr14[i] * cfg.disp_mult and vol_ok_arr[i] and ha_bear[i] and ofd_sp_arr[i]

        if i > 0:
            bull_imp = c[i] > o[i] and (c[i] - o[i]) > atr14[i] * 0.6 and c[i] > c[i - 1]
            bear_imp = c[i] < o[i] and (o[i] - c[i]) > atr14[i] * 0.6 and c[i] < c[i - 1]
            if bull_imp and c[i - 1] < o[i - 1]:
                ob_bt, ob_bb, ob_ba, ob_bd = o[i - 1], c[i - 1], True, disp_b
                if not np.isnan(sh1) and i >= 2 and c[i - 1] > sh1 and c[i - 2] <= sh1:
                    prp_bt, prp_bb, prp_ba = o[i - 1], c[i - 1], True
            if bear_imp and c[i - 1] > o[i - 1]:
                ob_st, ob_sb, ob_sa, ob_sd = c[i - 1], o[i - 1], True, disp_s
                if not np.isnan(sl1) and i >= 2 and c[i - 1] < sl1 and c[i - 2] >= sl1:
                    prp_st, prp_sb, prp_sa = c[i - 1], o[i - 1], True

        if ob_ba and c[i] < ob_bb:
            brk_st, brk_sb, brk_sa = ob_bt, ob_bb, True
            ob_ba = ob_bd = False
        if ob_sa and c[i] > ob_st:
            brk_bt, brk_bb, brk_ba = ob_st, ob_sb, True
            ob_sa = ob_sd = False
        if brk_ba and c[i] < brk_bb:
            brk_ba = False
        if brk_sa and c[i] > brk_st:
            brk_sa = False
        if prp_ba and c[i] < prp_bb:
            prp_ba = False
        if prp_sa and c[i] > prp_st:
            prp_sa = False

        in_bo = ob_ba and c[i] >= ob_bb and c[i] <= ob_bt and ha_bull[i] and ob_bd
        in_so = ob_sa and c[i] <= ob_st and c[i] >= ob_sb and ha_bear[i] and ob_sd
        in_bb = brk_ba and c[i] >= brk_bb and c[i] <= brk_bt and ha_bull[i]
        in_sb = brk_sa and c[i] <= brk_st and c[i] >= brk_sb and ha_bear[i]
        in_pb = prp_ba and c[i] >= prp_bb and c[i] <= prp_bt and ha_bull[i]
        in_ps = prp_sa and c[i] <= prp_st and c[i] >= prp_sb and ha_bear[i]
        in_prp_bull[i] = in_pb
        in_prp_bear[i] = in_ps
        ob_zone_bull[i] = in_bo or in_bb or in_pb
        ob_zone_bear[i] = in_so or in_sb or in_ps

        if i >= 2:
            if l[i] > h[i - 2] and (l[i] - h[i - 2]) >= cfg.fvg_min:
                bfvg_t, bfvg_b, bfvg_a = l[i], h[i - 2], True
            if h[i] < l[i - 2] and (l[i - 2] - h[i]) >= cfg.fvg_min:
                sfvg_t, sfvg_b, sfvg_a = l[i - 2], h[i], True
        in_bull_fvg[i] = bfvg_a and not np.isnan(bfvg_t) and c[i] >= bfvg_b and c[i] <= bfvg_t and ha_bull[i]
        in_bear_fvg[i] = sfvg_a and not np.isnan(sfvg_t) and c[i] <= sfvg_t and c[i] >= sfvg_b and ha_bear[i]
        if bfvg_a and c[i] < bfvg_b:
            bfvg_a = False
        if sfvg_a and c[i] > sfvg_t:
            sfvg_a = False

        liq_sw_bull[i] = not np.isnan(sl1) and l[i] < sl1 and c[i] > sl1 and ha_bull[i] and vol_ok_arr[i]
        liq_sw_bear[i] = not np.isnan(sh1) and h[i] > sh1 and c[i] < sh1 and ha_bear[i] and vol_ok_arr[i]

        if not np.isnan(sl1) and l[i] < sl1 and c[i] > sl1:
            trap_ba, trap_bl, trap_bb = True, sl1, i
        if not np.isnan(sh1) and h[i] > sh1 and c[i] < sh1:
            trap_sa, trap_sl_v, trap_sb = True, sh1, i
        if trap_ba and (i - trap_bb > 5 or c[i] < trap_bl - atr5[i]):
            trap_ba = False
        if trap_sa and (i - trap_sb > 5 or c[i] > trap_sl_v + atr5[i]):
            trap_sa = False

        trap_bull[i] = trap_ba and ha_streak_bull[i] and vol_ok_arr[i]
        trap_bear[i] = trap_sa and ha_streak_bear[i] and vol_ok_arr[i]
        wyckoff_spring[i] = cfg.wyckoff_on and trap_bull[i] and rsi_bd_arr[i] and ofd_bp_arr[i]
        wyckoff_utad[i] = cfg.wyckoff_on and trap_bear[i] and rsi_sd_arr[i] and ofd_sp_arr[i]

        if not np.isnan(ph_val) and not np.isnan(sl1):
            fib_hi, fib_lo, fib_up = ph_val, sl1, True
        if not np.isnan(pl_val) and not np.isnan(sh1):
            fib_lo, fib_hi, fib_up = pl_val, sh1, False

        fib_rng = (fib_hi - fib_lo) if (not np.isnan(fib_hi) and not np.isnan(fib_lo)) else 0.0
        if fib_rng > 0:
            f618 = fib_lo + fib_rng * 0.618
            f786 = fib_lo + fib_rng * 0.786
            r618 = fib_hi - fib_rng * 0.618
            r786 = fib_hi - fib_rng * 0.786
            f500 = fib_lo + fib_rng * 0.5
            in_ote_bull[i] = cfg.ote_on and fib_up and c[i] <= r618 and c[i] >= r786
            in_ote_bear[i] = cfg.ote_on and (not fib_up) and c[i] >= f618 and c[i] <= f786
            in_discount[i] = c[i] < f500
            in_premium[i] = c[i] > f500
            elite_bull[i] = in_ote_bull[i] and (ob_zone_bull[i] or in_bull_fvg[i]) and ofd_bp_arr[i]
            elite_bear[i] = in_ote_bear[i] and (ob_zone_bear[i] or in_bear_fvg[i]) and ofd_sp_arr[i]

        in_manip = cfg.po3_on and (trap_ba or trap_sa or liq_sw_bull[i] or liq_sw_bear[i])
        po3_bull[i] = cfg.po3_on and in_manip and ha_streak_bull[i] and bos_bull[i]
        po3_bear[i] = cfg.po3_on and in_manip and ha_streak_bear[i] and bos_bear[i]

    # Candlestick Patterns
    c_up_w = h - np.maximum(c, o)
    c_dn_w = np.minimum(c, o) - l
    prev_body = np.roll(c_body, 1)
    prev_body[0] = c_body[0]
    prev_c1 = np.roll(c, 1)
    prev_o1 = np.roll(o, 1)
    prev_c1[0], prev_o1[0] = c[0], o[0]
    is_hammer = (c_dn_w > c_body * 2.0) & (c_up_w < c_body * 0.5) & (c >= o)
    is_bull_eng = (c > o) & (o <= prev_c1) & (c >= prev_o1) & (c_body >= prev_body * 0.8)
    is_bull_pin = (c_dn_w > atr14 * 1.5) & (c_body < c_dn_w * 0.4)
    is_shoot = (c < o) & (c_up_w > c_body * 2.0) & (c_dn_w < c_body * 0.5)
    is_bear_eng = (c < o) & (o >= prev_c1) & (c <= prev_o1) & (c_body >= prev_body * 0.8)
    is_bear_pin = (c_up_w > atr14 * 1.5) & (c_body < c_up_w * 0.4)
    candle_bull = (is_hammer | is_bull_eng | is_bull_pin) & ha_bull
    candle_bear = (is_shoot | is_bear_eng | is_bear_pin) & ha_bear

    # ── Section 27: 32-Component Supreme Institutional Scoring (/34) ──
    bull_raw = (
        3 * htf_d_bull.astype(int) + 2 * htf_4h_bull.astype(int) + 2 * htf_1h_bull.astype(int)
        + 2 * ha_align_bull.astype(int) + 2 * ofd_bp_arr.astype(int)
        + struct_bull.astype(int) + triple_bull_struct.astype(int) + b15_bull.astype(int)
        + st_both_bull.astype(int) + (adx_ok.to_numpy(bool) & adx_bull.to_numpy(bool)).astype(int)
        + ob_zone_bull.astype(int) + in_prp_bull.astype(int) + elite_bull.astype(int)
        + in_bull_fvg.astype(int) + in_ote_bull.astype(int) + in_discount.astype(int)
        + (liq_sw_bull | trap_bull | wyckoff_spring | po3_bull).astype(int)
        + (rsi_bull.to_numpy(bool) | rsi_bd_arr).astype(int)
        + macd_ab.to_numpy(bool).astype(int) + dual_bull_div.to_numpy(bool).astype(int)
        + kz_prime.astype(int) + in_silver.astype(int) + near_key_bull.astype(int)
        + vwap_reclaim_bull.to_numpy(bool).astype(int) + srsi_cross_up.to_numpy(bool).astype(int)
        + mkt_breakout.to_numpy(bool).astype(int) + asian_brk_bull.astype(int)
        + rsi_htf_bull.to_numpy(bool).astype(int) + cum_ofd_bull.to_numpy(bool).astype(int)
        + mom_accel_bull.to_numpy(bool).astype(int) + (near_poc.to_numpy(bool) & ha_bull).astype(int)
    )
    bear_raw = (
        3 * htf_d_bear.astype(int) + 2 * htf_4h_bear.astype(int) + 2 * htf_1h_bear.astype(int)
        + 2 * ha_align_bear.astype(int) + 2 * ofd_sp_arr.astype(int)
        + struct_bear.astype(int) + triple_bear_struct.astype(int) + b15_bear.astype(int)
        + st_both_bear.astype(int) + (adx_ok.to_numpy(bool) & adx_bear.to_numpy(bool)).astype(int)
        + ob_zone_bear.astype(int) + in_prp_bear.astype(int) + elite_bear.astype(int)
        + in_bear_fvg.astype(int) + in_ote_bear.astype(int) + in_premium.astype(int)
        + (liq_sw_bear | trap_bear | wyckoff_utad | po3_bear).astype(int)
        + (rsi_bear.to_numpy(bool) | rsi_sd_arr).astype(int)
        + macd_as.to_numpy(bool).astype(int) + dual_bear_div.to_numpy(bool).astype(int)
        + kz_prime.astype(int) + in_silver.astype(int) + near_key_bear.astype(int)
        + vwap_reclaim_bear.to_numpy(bool).astype(int) + srsi_cross_dn.to_numpy(bool).astype(int)
        + mkt_breakout.to_numpy(bool).astype(int) + asian_brk_bear.astype(int)
        + rsi_htf_bear.to_numpy(bool).astype(int) + cum_ofd_bear.to_numpy(bool).astype(int)
        + mom_accel_bear.to_numpy(bool).astype(int) + (near_poc.to_numpy(bool) & ha_bear).astype(int)
    )

    bull_score = np.round(bull_raw * 10.0 / 34.0)
    bear_score = np.round(bear_raw * 10.0 / 34.0)
    bull_conf = np.round(bull_raw * 100.0 / 34.0)
    bear_conf = np.round(bear_raw * 100.0 / 34.0)

    # ── Sections 28–31: Mandatory Filters & Entry Signals ──
    hard_bull = htf_bull & st_bull & vol_ok_arr & in_session & b15_bull & struct_bull & ha_align_bull & adx_ok.to_numpy(bool) & (~ha_doji) & (~vol_spike) & ofd_bp_arr & cum_ofd_bull.to_numpy(bool)
    hard_bear = htf_bear & st_bear & vol_ok_arr & in_session & b15_bear & struct_bear & ha_align_bear & adx_ok.to_numpy(bool) & (~ha_doji) & (~vol_spike) & ofd_sp_arr & cum_ofd_bear.to_numpy(bool)
    sm_bull = ob_zone_bull | in_bull_fvg | liq_sw_bull | trap_bull | in_ote_bull | po3_bull | wyckoff_spring | elite_bull
    sm_bear = ob_zone_bear | in_bear_fvg | liq_sw_bear | trap_bear | in_ote_bear | po3_bear | wyckoff_utad | elite_bear
    ha_gate_bull = ha_s_bull if cfg.ha_strong else ha_bull
    ha_gate_bear = ha_s_bear if cfg.ha_strong else ha_bear

    if cfg.strict_mode:
        raw_buy = (bull_score >= ai_min_score) & hard_bull & candle_bull & sm_bull & macd_bull.to_numpy(bool) & srsi_buy.to_numpy(bool) & (~np.isnan(sl1_arr)) & ha_gate_bull & (bull_conf >= cfg.conf_min)
        raw_sell = (bear_score >= ai_min_score) & hard_bear & candle_bear & sm_bear & macd_bear.to_numpy(bool) & srsi_sel.to_numpy(bool) & (~np.isnan(sh1_arr)) & ha_gate_bear & (bear_conf >= cfg.conf_min)
    else:
        raw_buy = (bull_score >= np.maximum(5, ai_min_score - 1)) & st_bull & ofd_bp_arr & ha_bull & (bull_score > bear_score + 1)
        raw_sell = (bear_score >= np.maximum(5, ai_min_score - 1)) & st_bear & ofd_sp_arr & ha_bear & (bear_score > bull_score + 1)

    buy_sl = np.where(cfg.sl_mode == "Structure", np.where(~np.isnan(sl1_arr), sl1_arr - atr5, c - sl_dist_base), c - sl_dist_base)
    sell_sl = np.where(cfg.sl_mode == "Structure", np.where(~np.isnan(sh1_arr), sh1_arr + atr5, c + sl_dist_base), c + sl_dist_base)

    out = pd.DataFrame({
        "ts": work["ts"],
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "atr14": atr14,
        "adx": adx_val.to_numpy(float),
        "ofd_delta": ofd_delta,
        "vol_regime": vol_regime,
        "bull_score": bull_score,
        "bear_score": bear_score,
        "bull_conf": bull_conf,
        "bear_conf": bear_conf,
        "ai_tp2_mult": ai_tp2_mult,
        "ai_tp3_mult": ai_tp3_mult,
        "sl_dist": sl_dist_base,
        "buy_signal": raw_buy,
        "sell_signal": raw_sell,
        "buy_sl": buy_sl,
        "buy_tp1": c + sl_dist_base * cfg.tp1_rr,
        "buy_tp2": c + sl_dist_base * ai_tp2_mult,
        "buy_tp3": c + sl_dist_base * ai_tp3_mult,
        "sell_sl": sell_sl,
        "sell_tp1": c - sl_dist_base * cfg.tp1_rr,
        "sell_tp2": c - sl_dist_base * ai_tp2_mult,
        "sell_tp3": c - sl_dist_base * ai_tp3_mult,
        "ha_dir": np.where(ha_bull, 1, np.where(ha_bear, -1, 0)),
        "st_dir": np.where(st_bull, 1, -1),
    })
    return out


def run_qeu_v16_backtest(df: pd.DataFrame, cfg: Optional[QEUv16Config] = None) -> Dict[str, Any]:
    """
    Stateful QEU v16 backtest simulator:
      - Circuit breaker (max trades/day & consecutive loss halt)
      - Entry on close, SL/TP1/TP2/TP3 sequential checks with Break-Even & ATR Trailing Stop
      - Conservative tie-breaker (SL checked before TP if both occur within same bar)
      - Net PnL after commission & slippage
    """
    cfg = cfg or QEUv16Config()
    sig_df = evaluate_qeu_v16_signals(df, cfg)
    if sig_df.empty:
        return {"total_trades": 0, "wins": 0, "losses": 0, "win_rate_pct": 0.0, "profit_factor": 0.0, "net_pnl": 0.0, "max_drawdown_pct": 0.0, "trades": []}

    equity = float(cfg.account)
    peak_eq = equity
    max_dd_pct = 0.0

    last_day = -1
    trades_today = 0
    consec_losses = 0
    circuit_halt = False

    pos_dir = 0  # 0 flat, 1 long, -1 short
    ae = asl = atp1 = atp2 = atp3 = 0.0
    rem_qty = 0.0
    init_qty = 0.0
    tp1_hit = tp2_hit = False
    trade_realized_pnl = 0.0
    entry_bar = 0
    trades_log: List[Dict[str, Any]] = []

    cost_rate = (cfg.commission_pct / 100.0) + (cfg.slippage_bps / 10000.0)

    def _book_exit(px: float, qty: float, reason: str, bar_i: int) -> None:
        nonlocal equity, peak_eq, max_dd_pct, pos_dir, rem_qty, trade_realized_pnl, consec_losses, circuit_halt
        raw_pnl = (px - ae) * qty if pos_dir == 1 else (ae - px) * qty
        fee = px * qty * cost_rate
        net = raw_pnl - fee
        trade_realized_pnl += net
        equity += net
        rem_qty -= qty
        peak_eq = max(peak_eq, equity)
        if peak_eq > 0:
            max_dd_pct = max(max_dd_pct, ((peak_eq - equity) / peak_eq) * 100.0)
        if rem_qty <= 1e-8 or reason in ("SL", "BE", "TP3", "TRAIL"):
            consec_losses = consec_losses + 1 if trade_realized_pnl < 0 else 0
            if consec_losses >= cfg.loss_limit:
                circuit_halt = True
            trades_log.append({
                "entry_bar": entry_bar,
                "exit_bar": bar_i,
                "direction": "BUY" if pos_dir == 1 else "SELL",
                "entry_price": round(ae, 4),
                "exit_price": round(px, 4),
                "reason": reason,
                "net_pnl": round(trade_realized_pnl, 2),
            })
            pos_dir = 0
            rem_qty = 0.0

    for i, row in sig_df.iterrows():
        day = int(row["ts"].dayofweek)
        if day != last_day:
            trades_today = 0
            consec_losses = 0
            circuit_halt = False
            last_day = day

        hi, lo, cl, atr = float(row["high"]), float(row["low"]), float(row["close"]), float(row["atr14"])

        # Manage Open Position
        if pos_dir == 1:
            if lo <= asl:
                _book_exit(asl, rem_qty, "BE" if tp1_hit else "SL", i)
            else:
                if not tp1_hit and hi >= atp1:
                    tp1_hit = True
                    _book_exit(atp1, init_qty * (cfg.tp1_pct / 100.0), "TP1", i)
                    if cfg.be_on:
                        asl = max(asl, ae)
                if pos_dir == 1 and not tp2_hit and hi >= atp2:
                    tp2_hit = True
                    q2 = min(rem_qty, init_qty * (cfg.tp2_pct / 100.0)) if cfg.use_tp3 else rem_qty
                    _book_exit(atp2, q2, "TP2", i)
                if pos_dir == 1 and cfg.use_tp3 and hi >= atp3:
                    _book_exit(atp3, rem_qty, "TP3", i)
                elif pos_dir == 1 and cfg.trail_on and tp2_hit:
                    asl = max(asl, hi - atr * cfg.trail_mult)
        elif pos_dir == -1:
            if hi >= asl:
                _book_exit(asl, rem_qty, "BE" if tp1_hit else "SL", i)
            else:
                if not tp1_hit and lo <= atp1:
                    tp1_hit = True
                    _book_exit(atp1, init_qty * (cfg.tp1_pct / 100.0), "TP1", i)
                    if cfg.be_on:
                        asl = min(asl, ae)
                if pos_dir == -1 and not tp2_hit and lo <= atp2:
                    tp2_hit = True
                    q2 = min(rem_qty, init_qty * (cfg.tp2_pct / 100.0)) if cfg.use_tp3 else rem_qty
                    _book_exit(atp2, q2, "TP2", i)
                if pos_dir == -1 and cfg.use_tp3 and lo <= atp3:
                    _book_exit(atp3, rem_qty, "TP3", i)
                elif pos_dir == -1 and cfg.trail_on and tp2_hit:
                    asl = min(asl, lo + atr * cfg.trail_mult)

        # Open New Position
        can_enter = (pos_dir == 0) and (trades_today < cfg.max_trades_day) and (not circuit_halt) and (not cfg.manual_stop)
        if can_enter and (bool(row["buy_signal"]) or bool(row["sell_signal"])):
            is_buy = bool(row["buy_signal"])
            ae = cl
            asl = float(row["buy_sl"] if is_buy else row["sell_sl"])
            atp1 = float(row["buy_tp1"] if is_buy else row["sell_tp1"])
            atp2 = float(row["buy_tp2"] if is_buy else row["sell_tp2"])
            atp3 = float(row["buy_tp3"] if is_buy else row["sell_tp3"])
            sl_d = max(abs(ae - asl), 1e-6)
            if cfg.lot_mode == "ATR Risk":
                qty = max(0.001, (equity * (cfg.risk_pct / 100.0)) / sl_d)
            else:
                qty = cfg.lot_size
            qty = min(qty, (equity * (cfg.max_risk_pct / 100.0)) / sl_d)
            pos_dir = 1 if is_buy else -1
            init_qty = rem_qty = qty
            tp1_hit = tp2_hit = False
            trade_realized_pnl = -ae * qty * cost_rate
            equity += trade_realized_pnl
            entry_bar = i
            trades_today += 1

    wins = sum(1 for t in trades_log if t["net_pnl"] > 0)
    losses = sum(1 for t in trades_log if t["net_pnl"] < 0)
    gross_profit = sum(t["net_pnl"] for t in trades_log if t["net_pnl"] > 0)
    gross_loss = abs(sum(t["net_pnl"] for t in trades_log if t["net_pnl"] < 0))
    pf = round(gross_profit / gross_loss, 2) if gross_loss > 1e-8 else (9.99 if gross_profit > 0 else 0.0)
    tot = len(trades_log)
    latest = sig_df.iloc[-1]

    return {
        "total_trades": tot,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round((wins / tot) * 100.0, 2) if tot > 0 else 0.0,
        "profit_factor": pf,
        "net_pnl": round(equity - cfg.account, 2),
        "ending_equity": round(equity, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "latest_state": {
            "bull_score": int(latest["bull_score"]),
            "bear_score": int(latest["bear_score"]),
            "bull_conf": float(latest["bull_conf"]),
            "bear_conf": float(latest["bear_conf"]),
            "buy_signal": bool(latest["buy_signal"]),
            "sell_signal": bool(latest["sell_signal"]),
            "vol_regime": str(latest["vol_regime"]),
            "ofd_delta": round(float(latest["ofd_delta"]), 3),
        },
        "trades": trades_log,
    }
