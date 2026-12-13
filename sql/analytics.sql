-- Analytical SQL library (DuckDB). Each block starts with "-- name: <id> | <business question>".
-- name: q01_hour_weekday_heatmap | Q1 volume, volatility, spread by hour and weekday
SELECT symbol, weekday_name, weekday, hour, sum(volume) volume, avg(realized_var) avg_tick_rv, avg(spread_proxy) avg_spread
FROM v_bar GROUP BY symbol, weekday_name, weekday, hour ORDER BY symbol, weekday, hour;
-- name: q02_rollup_time | OLAP roll-up month > date > hour (ROLLUP)
SELECT symbol, month, date, hour, sum(volume) volume, sum(trade_count) trades, grouping(date, hour) lvl
FROM v_bar GROUP BY symbol, ROLLUP (month, date, hour) ORDER BY 1, 2, 3, 4;
-- name: q03_cube_symbol_session_regime | dice by session and regime (CUBE)
SELECT symbol, session, regime, avg(sqrt(realized_var)) avg_tick_vol, avg(spread_proxy) avg_spread, count(*) n_minutes
FROM v_bar WHERE regime <> 'unclassified' GROUP BY CUBE (symbol, session, regime) ORDER BY 1, 2, 3;
-- name: q04_grouping_sets | volume by (symbol,session) and (symbol,weekday) in one scan (GROUPING SETS)
SELECT symbol, session, weekday_name, sum(volume) volume FROM v_bar
GROUP BY GROUPING SETS ((symbol, session), (symbol, weekday_name)) ORDER BY 1, 2, 3;
-- name: q05_rolling_realized_vol | rolling 60-minute realized volatility (window)
SELECT symbol, bar_ts, sqrt(sum(ret_1m*ret_1m) OVER w) AS rv_60m FROM v_bar
WINDOW w AS (PARTITION BY symbol ORDER BY bar_ts ROWS BETWEEN 59 PRECEDING AND CURRENT ROW) QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY bar_ts) % 60 = 0;
-- name: q06_rolling_imbalance | rolling 30-minute order-flow imbalance (window)
SELECT symbol, bar_ts, sum(buy_volume - sell_volume) OVER w / nullif(sum(volume) OVER w, 0) AS ofi_30m FROM v_bar
WINDOW w AS (PARTITION BY symbol ORDER BY bar_ts ROWS BETWEEN 29 PRECEDING AND CURRENT ROW) QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY bar_ts) % 30 = 0;
-- name: q07_volume_spikes | Q2 top-20 volume spikes versus the symbol's median minute (RANK)
SELECT * FROM (SELECT symbol, bar_ts, volume, volume / median(volume) OVER (PARTITION BY symbol) AS x_median,
  rank() OVER (PARTITION BY symbol ORDER BY volume DESC) rk FROM v_bar WHERE NOT is_empty) WHERE rk <= 20 ORDER BY symbol, rk;
-- name: q08_daily_ohlc_return | daily VWAP and close-to-close return (LAG)
WITH d AS (SELECT symbol, date, sum(quote_volume)/nullif(sum(volume),0) vwap, arg_max(close, bar_ts) close, sum(volume) volume
           FROM v_bar GROUP BY symbol, date)
SELECT *, ln(close / lag(close) OVER (PARTITION BY symbol ORDER BY date)) AS daily_ret FROM d ORDER BY symbol, date;
-- name: q09_drawdown | running drawdown of daily close (running max)
WITH d AS (SELECT symbol, date, arg_max(close, bar_ts) close FROM v_bar GROUP BY symbol, date)
SELECT symbol, date, close, close / max(close) OVER (PARTITION BY symbol ORDER BY date) - 1 AS drawdown FROM d ORDER BY symbol, date;
-- name: q10_asof_funding | point-in-time funding rate for each bar (ASOF JOIN on availability time)
SELECT b.symbol, b.bar_ts, f.funding_ts, f.funding_rate FROM v_bar b
ASOF LEFT JOIN v_funding f ON f.symbol = b.symbol AND b.available_at >= f.available_at
QUALIFY row_number() OVER (PARTITION BY b.symbol ORDER BY b.bar_ts) % 240 = 0;
-- name: q11_funding_event_window | Q4 volatility in the 60 min before vs after extreme funding prints
WITH ext AS (SELECT symbol, funding_ts, funding_rate FROM v_funding QUALIFY funding_rate >= quantile_cont(funding_rate, .9) OVER (PARTITION BY symbol)),
w AS (SELECT e.symbol, e.funding_ts, b.bar_ts, b.ret_1m, CASE WHEN b.bar_ts < e.funding_ts THEN 'before' ELSE 'after' END side
      FROM ext e JOIN v_bar b ON b.symbol = e.symbol AND b.bar_ts >= e.funding_ts - INTERVAL 60 MINUTE AND b.bar_ts < e.funding_ts + INTERVAL 60 MINUTE)
SELECT symbol, side, count(DISTINCT funding_ts) events, sqrt(avg(ret_1m*ret_1m)) AS minute_vol FROM w GROUP BY ALL ORDER BY 1, 2;
-- name: q12_regime_transitions | Q5 regime transition counts (LAG)
WITH r AS (SELECT symbol, regime, lag(regime) OVER (PARTITION BY symbol ORDER BY bar_ts) prev FROM v_bar WHERE regime <> 'unclassified')
SELECT symbol, prev AS from_regime, regime AS to_regime, count(*) n FROM r WHERE prev IS NOT NULL AND prev <> regime GROUP BY ALL ORDER BY 1, 4 DESC;
-- name: q13_return_by_regime | forward 5-minute return by regime and OFI sign
WITH x AS (SELECT symbol, regime, ofi, ln(lead(close, 6) OVER w / lead(close, 1) OVER w) fwd FROM v_bar WINDOW w AS (PARTITION BY symbol ORDER BY bar_ts))
SELECT symbol, regime, ofi > 0 AS ofi_positive, avg(fwd) mean_fwd_ret, count(*) n FROM x WHERE fwd IS NOT NULL AND regime <> 'unclassified' GROUP BY ALL ORDER BY 1, 2, 3;
-- name: q14_return_correlation | daily return correlation across symbols (PIVOT + corr)
WITH d AS (SELECT symbol, date, ln(arg_max(close, bar_ts) / arg_min(open, bar_ts)) r FROM v_bar GROUP BY symbol, date)
SELECT a.symbol sym_a, b.symbol sym_b, corr(a.r, b.r) rho FROM d a JOIN d b USING (date) GROUP BY ALL ORDER BY 1, 2;
-- name: q15_session_liquidity_rank | which session is most liquid per symbol (RANK)
SELECT symbol, session, avg(spread_proxy) avg_spread, avg(volume) avg_volume, rank() OVER (PARTITION BY symbol ORDER BY avg(spread_proxy)) spread_rank
FROM v_bar GROUP BY symbol, session ORDER BY 1, 5;
-- name: q16_completeness | data completeness: share of non-empty minutes per symbol and day
SELECT symbol, date, 1 - avg(is_empty::int) AS completeness, sum(trade_count) trades FROM v_bar GROUP BY ALL ORDER BY 1, 2;
-- name: q17_drill_to_trades | lowest OLAP level: trades inside the busiest minute of each symbol
WITH top AS (SELECT symbol, bar_ts FROM v_bar QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY volume DESC) = 1)
SELECT d.symbol, f.event_ts, f.trade_id, f.price, f.qty, f.signed_qty FROM top t JOIN dim_symbol d ON d.symbol = t.symbol
JOIN fact_trade f ON f.symbol_key = d.symbol_key AND date_trunc('minute', f.event_ts) = t.bar_ts ORDER BY 1, 2 LIMIT 200;
-- name: q18_lineage | Q8 trace a bar back to its source file and load run
SELECT symbol, bar_ts, batch_key, file_name, checksum, loaded_at FROM v_lineage QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY bar_ts DESC) <= 3;
-- name: q19_anomaly_summary | Q2 anomaly events by symbol and detection method
SELECT symbol, method, count(*) events, avg(duration_min) avg_duration, max(severity) max_severity FROM v_anomaly GROUP BY ALL ORDER BY 1, 2;
-- name: q20_leakage_inflation | Q6 apparent performance: naive vs point-in-time
SELECT * FROM v_leakage ORDER BY algorithm, pipeline;
