import os
import shutil
from typing import Optional, Any
import pandas as pd
import numpy as np
from dataset import fetch_historical_data, load_cached_data, save_cached_data
from feature_engine import generate_features
from model import train_model

def prepare_target(df: pd.DataFrame, k_factor: float = 0.20, horizon_bars: int = 3) -> pd.DataFrame:
    """
    True Next-Candle Profit-Aligned Target Formulation:
    1 = BUY / CALL (Next candle closes GREEN / above open & current close)
    2 = SELL / PUT (Next candle closes RED / below open & current close)

    Uses genuine realized next-candle outcome (no trend-heuristic label corruption)
    with ATR-normalized body magnitude weighting so tiny doji noise has low weight
    and decisive directional expansions drive the decision boundary.
    """
    df = df.copy()
    curr_close = df['close']
    o1 = df['open'].shift(-1)
    c1 = df['close'].shift(-1)

    next_body = (c1 - o1) / np.maximum(o1, 1e-6)
    next_close_ret = (c1 - curr_close) / np.maximum(curr_close, 1e-6)

    atr = df['ATR'] if 'ATR' in df.columns else (df['high'] - df['low'])
    atr_pct = np.maximum(atr / np.maximum(curr_close, 1e-6), 1e-6)

    # Exact next-candle directional label matching real trade settlement
    is_green = c1 > o1
    target = np.where(is_green, 1, 2)

    df['target'] = target
    df['future_return'] = next_close_ret

    # Sample weights: emphasize clean directional candles, suppress tiny doji chop,
    # and apply strong recency weighting so current regime dominates.
    body_atr = np.abs(next_body) / atr_pct
    impulse_weight = np.clip(body_atr, 0.35, 3.0)
    flat_suppression = np.where(body_atr < max(0.08, k_factor * 0.4), 0.25, 1.25)
    recency_weight = np.linspace(0.75, 1.40, len(df))
    df['sample_weight'] = impulse_weight * flat_suppression * recency_weight

    # Drop last unobserved row AND exact flat ties (c1 == o1) which are refunds, not directional edges
    df = df.iloc[:-1]
    df = df[o1.iloc[:-1].to_numpy() != c1.iloc[:-1].to_numpy()].reset_index(drop=True)
    return df

def run_training(
    symbol: str,
    timeframe: str = '5m',
    limit: int = 6000,
    k_factor: float = 0.32,
    use_cache: bool = False
) -> Optional[Any]:
    print(f"\n=================================================================")
    print(f"  Training Calibrated AI Candle Model: {symbol} ({timeframe})")
    print(f"=================================================================")
    try:
        df = None
        if not use_cache:
            cached = load_cached_data(symbol, timeframe)
            if cached is not None and len(cached) >= int(limit * 0.9):
                newest_ts = pd.to_datetime(cached['timestamp'].max(), utc=True)
                if newest_ts >= pd.Timestamp.now(tz='UTC') - pd.Timedelta(hours=2):
                    df = cached.tail(limit).reset_index(drop=True)
        if df is None:
            df = fetch_historical_data(symbol, timeframe, limit=limit, use_cache=use_cache)
            if not df.empty and not use_cache:
                save_cached_data(symbol, timeframe, df)
    except Exception as err:
        print(f"[-] Could not fetch data for {symbol} ({timeframe}): {err}")
        return None

    if df.empty or len(df) < 150:
        print(f"[-] Insufficient real data for {symbol} ({timeframe}): {len(df)} candles.")
        return None

    print(f"[*] Fetched {len(df)} real market candles. Generating ATR-normalized features & regimes...")
    df_feat = generate_features(df, drop_warmup=True)
    df_prepared = prepare_target(df_feat, k_factor=k_factor)

    class_dist = df_prepared['target'].value_counts().to_dict()
    print(f"[*] Target distribution (1=BUY/GREEN, 2=SELL/RED): {class_dist}")

    model_name = f"{symbol}_{timeframe}"
    metadata_extra = {
        "symbol": symbol,
        "timeframe": timeframe,
        "k_factor": k_factor,
        "dataset_rows": len(df_prepared),
        "date_range": f"{str(df['timestamp'].min())[:19]} to {str(df['timestamp'].max())[:19]}"
    }

    model, acc, metadata = train_model(df_prepared, 'target', model_name, metadata_extra=metadata_extra)

    # Mirror canonical aliases (BTCUSDT -> BTCUSD, PAXGUSDT -> XAUUSD)
    alias_map = {"BTCUSDT": "BTCUSD", "PAXGUSDT": "XAUUSD"}
    alias_sym = alias_map.get(symbol.upper())
    if alias_sym:
        model_dir = os.path.join(os.path.dirname(__file__), "saved_models")
        for ext in [".pkl", "_features.pkl", "_metadata.json"]:
            src = os.path.join(model_dir, f"{model_name}{ext}")
            dst = os.path.join(model_dir, f"{alias_sym}_{timeframe}{ext}")
            if os.path.exists(src):
                shutil.copy2(src, dst)

    print(f"[+] Successfully trained & calibrated {model_name}. Unseen OOS accuracy: {acc * 100:.2f}%\n")
    return model

def train_four_timeframes(symbol: str = "BTCUSDT"):
    from model import load_model
    timeframes = ["1m", "5m", "15m"]
    results = []
    for tf in timeframes:
        run_training(symbol, tf, limit=35000, k_factor=0.25, use_cache=False)
        _, _, meta = load_model(f"{symbol}_{tf}")
        if meta:
            results.append({
                "timeframe": tf,
                "accuracy_pct": meta.get("out_of_sample_accuracy", 50.0),
                "profit_accuracy": meta.get("profit_accuracy", 50.0),
                "profit_ratio": meta.get("profit_ratio", 50.0),
                "buy_precision": meta.get("buy_precision", 50.0),
                "sell_precision": meta.get("sell_precision", 50.0),
                "profit_factor": meta.get("profit_factor", 1.0)
            })
    return results

if __name__ == "__main__":
    markets = ["BTCUSDT", "PAXGUSDT"]
    timeframes = ["1m", "5m", "15m"]

    for m in markets:
        for tf in timeframes:
            try:
                run_training(m, tf, limit=35000, k_factor=0.25, use_cache=False)
            except Exception as e:
                print(f"[-] Error training {m}_{tf}: {e}")

