-- One definition of every metric: dashboard, notebooks and models all read these views.
CREATE OR REPLACE VIEW v_bar AS
SELECT d.symbol, b.event_ts AS bar_ts, b.available_at, b.symbol_key, b.date_key, b.time_key, b.regime_key, b.batch_key,
       r.label AS regime, t.hour, t.session, dd.date, dd.weekday, dd.weekday_name, dd.month,
       b.open, b.high, b.low, b.close, b.volume, b.quote_volume, b.trade_count, b.buy_volume, b.sell_volume, b.vwap, b.ofi,
       b.realized_var, b.ret_1m, b.spread_proxy, b.is_empty
FROM fact_bar_1m b JOIN dim_symbol d USING (symbol_key) JOIN dim_time_of_day t USING (time_key)
JOIN dim_date dd USING (date_key) JOIN dim_liquidity_regime r USING (regime_key);

CREATE OR REPLACE VIEW v_funding AS
SELECT d.symbol, f.event_ts AS funding_ts, f.available_at, f.funding_rate, f.batch_key
FROM fact_funding_rate f JOIN dim_symbol d USING (symbol_key);

CREATE OR REPLACE VIEW v_hour_weekday AS
SELECT symbol, weekday, weekday_name, hour, sum(volume) volume, avg(realized_var) avg_rv, avg(spread_proxy) avg_spread,
       avg(trade_count) avg_trades
FROM v_bar GROUP BY ALL;

CREATE OR REPLACE VIEW v_dq_summary AS
SELECT b.batch_key, b.source, b.symbol, b.file_name, b.checksum_verified, b.rows_raw, b.rows_clean, b.rows_rejected, b.status,
       b.loaded_at FROM dim_data_batch b;

CREATE OR REPLACE VIEW v_rv_hourly AS
SELECT symbol, min(symbol_key) symbol_key, date_trunc('hour', bar_ts) hr, sum(ret_1m*ret_1m) rv, sum(volume) volume,
       avg(spread_proxy) avg_spread, avg(abs(ofi)) abs_ofi, min(batch_key) batch_key, min(regime_key) regime_key
FROM v_bar GROUP BY symbol, date_trunc('hour', bar_ts) HAVING count(*) = 60;
