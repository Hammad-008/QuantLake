-- Refresh exactly the changed symbol-days, including late corrections and removed days.
CREATE TEMP TABLE changed_minutes AS
SELECT b.* FROM bars b JOIN changed c ON c.symbol=b.symbol AND c.day=b.ts::DATE;
CREATE UNIQUE INDEX minute_grain ON changed_minutes(symbol,ts);
CREATE TEMP TABLE new_hours AS
SELECT symbol, date_trunc('hour',ts) AS hr, max(available_at)+INTERVAL '1 second' AS decision_ts,
       count(*) AS minutes, count(ret_1m) AS returns_seen, count(*) FILTER(WHERE is_empty) AS empty_minutes,
       arg_min(open,ts) AS open, arg_max(close,ts) AS close, sum(quote_volume ORDER BY ts) AS turnover,
       sum(volume ORDER BY ts) AS base_volume,
       sum(trade_count) AS trades, sum(ret_1m*ret_1m) AS rv, avg(abs(ofi)) AS abs_pressure,
       first(ret_1m ORDER BY ts) AS first_return,
       list(ret_1m::FLOAT ORDER BY ts) AS minute_returns,
       list(ln(1+quote_volume)::FLOAT ORDER BY ts) AS minute_activity,
       list(ofi::FLOAT ORDER BY ts) AS minute_pressure,
       list_sort(list(DISTINCT batch_key)) AS trade_batches
FROM changed_minutes GROUP BY symbol,hr;
CREATE TABLE IF NOT EXISTS fact_market_hour AS SELECT * FROM new_hours WHERE false;
CREATE UNIQUE INDEX IF NOT EXISTS hour_grain ON fact_market_hour(symbol,hr);
DELETE FROM fact_market_hour f USING changed c WHERE f.symbol=c.symbol AND f.hr::DATE=c.day;
INSERT INTO fact_market_hour BY NAME SELECT * FROM new_hours;
DELETE FROM load_days;
INSERT INTO load_days SELECT * FROM inventory;
