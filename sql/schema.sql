-- Dimensions -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_data_batch(
  batch_key INTEGER PRIMARY KEY, source VARCHAR, symbol VARCHAR, period_start DATE, period_end DATE,
  file_name VARCHAR, checksum VARCHAR, checksum_verified BOOLEAN, rows_raw BIGINT, rows_clean BIGINT,
  rows_rejected BIGINT, loaded_at TIMESTAMP, status VARCHAR);
CREATE TABLE IF NOT EXISTS dim_date(date_key INTEGER PRIMARY KEY, date DATE, year INT, month INT, day INT,
  weekday INT, weekday_name VARCHAR, is_weekend BOOLEAN);
CREATE TABLE IF NOT EXISTS dim_time_of_day(time_key INTEGER PRIMARY KEY, hour INT, minute INT, session VARCHAR);
CREATE TABLE IF NOT EXISTS dim_market(market_key INTEGER PRIMARY KEY, market VARCHAR);
CREATE TABLE IF NOT EXISTS dim_symbol(symbol_key INTEGER PRIMARY KEY, symbol VARCHAR, base_asset VARCHAR,
  quote_asset VARCHAR, tick_size DOUBLE, step_size DOUBLE, status VARCHAR, valid_from DATE, valid_to DATE,
  is_current BOOLEAN, spec_history_inferred BOOLEAN DEFAULT false);
ALTER TABLE dim_symbol ADD COLUMN IF NOT EXISTS spec_history_inferred BOOLEAN DEFAULT false;
CREATE TABLE IF NOT EXISTS dim_liquidity_regime(regime_key INTEGER PRIMARY KEY, label VARCHAR, thresholds VARCHAR);
CREATE TABLE IF NOT EXISTS dim_feature_set(feature_set_key INTEGER PRIMARY KEY, name VARCHAR, version INT,
  lookback_min INT, availability_lag_s INT, definition VARCHAR);
CREATE TABLE IF NOT EXISTS dim_model(model_key INTEGER PRIMARY KEY, name VARCHAR, algorithm VARCHAR, target VARCHAR,
  pipeline VARCHAR, hyperparameters VARCHAR, training_window VARCHAR);
-- Data-quality / reference tables ----------------------------------------
CREATE TABLE IF NOT EXISTS quarantine_trade(batch_key INT, symbol VARCHAR, trade_id BIGINT, ts TIMESTAMP,
  price DOUBLE, qty DOUBLE, is_buyer_maker BOOLEAN, reason VARCHAR);
CREATE TABLE IF NOT EXISTS dq_profile(batch_key INT, n_rows BIGINT, null_rows BIGINT, min_price DOUBLE,
  max_price DOUBLE, min_qty DOUBLE, max_qty DOUBLE, min_id BIGINT, max_id BIGINT, internal_id_gaps BIGINT,
  ts_precision VARCHAR);
CREATE TABLE IF NOT EXISTS stg_funding(batch_key INT, symbol VARCHAR, funding_ts TIMESTAMP, interval_h DOUBLE, rate DOUBLE);
CREATE TABLE IF NOT EXISTS ref_kline_1m(batch_key INT, symbol VARCHAR, open_time TIMESTAMP, open DOUBLE, high DOUBLE,
  low DOUBLE, close DOUBLE, volume DOUBLE, trades BIGINT, taker_buy_base DOUBLE);
