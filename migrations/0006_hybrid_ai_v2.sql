-- Non-destructive additive migration for HTC Hybrid AI Prediction Engine V2
CREATE TABLE IF NOT EXISTS market_candles (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  market varchar(24) NOT NULL,
  timeframe varchar(12) NOT NULL,
  timestamp timestamptz NOT NULL,
  open numeric(18,6) NOT NULL,
  high numeric(18,6) NOT NULL,
  low numeric(18,6) NOT NULL,
  close numeric(18,6) NOT NULL,
  tick_volume numeric(18,4) NOT NULL DEFAULT '0',
  volume numeric(18,6) NOT NULL DEFAULT '0',
  spread numeric(18,6) NOT NULL DEFAULT '0',
  source varchar(64) NOT NULL,
  data_quality_status varchar(32) NOT NULL DEFAULT 'OK',
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT market_candles_sym_tf_ts_unique UNIQUE(symbol, timeframe, timestamp)
);
CREATE INDEX IF NOT EXISTS market_candles_sym_tf_idx ON market_candles(symbol, timeframe);
CREATE INDEX IF NOT EXISTS market_candles_ts_idx ON market_candles(timestamp);

CREATE TABLE IF NOT EXISTS market_ticks (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  bid numeric(18,6) NOT NULL,
  ask numeric(18,6) NOT NULL,
  spread numeric(18,6) NOT NULL,
  volume numeric(18,6) DEFAULT '0',
  source varchar(64) NOT NULL,
  timestamp timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS market_ticks_sym_ts_idx ON market_ticks(symbol, timestamp);

CREATE TABLE IF NOT EXISTS market_features (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  timestamp timestamptz NOT NULL,
  feature_version varchar(24) NOT NULL DEFAULT 'v2',
  market_regime varchar(32) NOT NULL,
  features_json jsonb NOT NULL,
  CONSTRAINT market_features_sym_tf_ts_ver_unique UNIQUE(symbol, timeframe, timestamp, feature_version)
);

CREATE TABLE IF NOT EXISTS model_registry (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  model_version varchar(64) NOT NULL,
  status varchar(24) NOT NULL DEFAULT 'CANDIDATE',
  calibration_method varchar(24) NOT NULL,
  frozen_threshold numeric(6,4) NOT NULL,
  artifact_path text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS model_registry_sym_tf_idx ON model_registry(symbol, timeframe);
CREATE INDEX IF NOT EXISTS model_registry_version_idx ON model_registry(model_version);
CREATE INDEX IF NOT EXISTS model_registry_status_idx ON model_registry(status);

CREATE TABLE IF NOT EXISTS model_training_runs (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  model_version varchar(64) NOT NULL,
  train_rows integer NOT NULL,
  val_rows integer NOT NULL,
  test_rows integer NOT NULL,
  hyperparams_json jsonb NOT NULL,
  status varchar(24) NOT NULL DEFAULT 'COMPLETED',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS model_training_runs_version_idx ON model_training_runs(model_version);

CREATE TABLE IF NOT EXISTS model_metrics (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  model_version varchar(64) NOT NULL,
  split_name varchar(24) NOT NULL DEFAULT 'test',
  overall_accuracy numeric(8,4) NOT NULL,
  selected_accuracy numeric(8,4) NOT NULL,
  signal_coverage numeric(8,4) NOT NULL,
  profit_factor numeric(10,4) NOT NULL,
  net_profit_after_costs numeric(18,2) NOT NULL,
  max_drawdown numeric(8,4) NOT NULL,
  sharpe_ratio numeric(8,4) NOT NULL,
  metrics_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS model_metrics_sym_tf_idx ON model_metrics(symbol, timeframe);
CREATE INDEX IF NOT EXISTS model_metrics_version_idx ON model_metrics(model_version);

CREATE TABLE IF NOT EXISTS prediction_signals (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  signal varchar(16) NOT NULL,
  prob_buy numeric(8,4) NOT NULL,
  prob_sell numeric(8,4) NOT NULL,
  prob_no_trade numeric(8,4) NOT NULL,
  market_regime varchar(32) NOT NULL,
  entry_price numeric(18,6),
  stop_loss numeric(18,6),
  take_profit numeric(18,6),
  spread numeric(18,6),
  model_version varchar(64) NOT NULL,
  status varchar(24) NOT NULL DEFAULT 'GENERATED',
  reason_json jsonb NOT NULL,
  timestamp timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS prediction_signals_sym_tf_ts_idx ON prediction_signals(symbol, timeframe, timestamp);
CREATE INDEX IF NOT EXISTS prediction_signals_status_idx ON prediction_signals(status);
CREATE INDEX IF NOT EXISTS prediction_signals_version_idx ON prediction_signals(model_version);

CREATE TABLE IF NOT EXISTS prediction_outcomes (
  id serial PRIMARY KEY,
  signal_id integer REFERENCES prediction_signals(id) ON DELETE CASCADE,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  exit_price numeric(18,6) NOT NULL,
  realized_net_pnl numeric(18,2) NOT NULL,
  is_win boolean NOT NULL,
  exit_reason varchar(24) NOT NULL,
  settled_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS backtest_runs (
  id serial PRIMARY KEY,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  model_version varchar(64) NOT NULL,
  total_trades integer NOT NULL,
  win_rate numeric(8,4) NOT NULL,
  profit_factor numeric(10,4) NOT NULL,
  net_profit numeric(18,2) NOT NULL,
  max_drawdown numeric(8,4) NOT NULL,
  sharpe_ratio numeric(8,4) NOT NULL,
  metrics_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS backtest_trades (
  id serial PRIMARY KEY,
  run_id integer NOT NULL REFERENCES backtest_runs(id) ON DELETE CASCADE,
  symbol varchar(32) NOT NULL,
  timeframe varchar(12) NOT NULL,
  side varchar(8) NOT NULL,
  entry_price numeric(18,6) NOT NULL,
  exit_price numeric(18,6) NOT NULL,
  net_pnl_usd numeric(18,2) NOT NULL,
  exit_reason varchar(24) NOT NULL,
  entry_time timestamptz NOT NULL,
  exit_time timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_trading_sessions (
  id serial PRIMARY KEY,
  session_key varchar(64) NOT NULL,
  symbol varchar(32) NOT NULL,
  initial_capital numeric(18,2) NOT NULL DEFAULT '10000.00',
  current_equity numeric(18,2) NOT NULL DEFAULT '10000.00',
  realized_pnl numeric(18,2) NOT NULL DEFAULT '0.00',
  status varchar(24) NOT NULL DEFAULT 'ACTIVE',
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT paper_trading_sessions_key_unique UNIQUE(session_key)
);

