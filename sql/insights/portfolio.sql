-- Five (or all configured) assets, equal weights restored at each day's opening price.
CREATE OR REPLACE TABLE portfolio_days AS
WITH daily AS (
    SELECT symbol,hr::DATE day_key,arg_max(close,hr)/arg_min(open,hr)-1 AS ret
    FROM fact_market_hour GROUP BY ALL HAVING sum(minutes)=1440 AND count(*)=24
), combined AS (
    SELECT day_key,avg(ret) AS portfolio_return,max(ret) FILTER(WHERE symbol='BTCUSDT') AS btc_return,
           count(*) AS assets FROM daily GROUP BY day_key
    HAVING count(*)=(SELECT count(DISTINCT symbol) FROM load_days)
), boundary AS (
    SELECT quantile_cont(btc_return,.1) AS btc_threshold FROM combined,split_dates WHERE day_key<validation_start
), classified AS (
    SELECT c.*,btc_threshold,btc_return<=btc_threshold AS btc_stress,
           CASE WHEN day_key<validation_start THEN 'train' WHEN day_key<test_start THEN 'validation'
                ELSE 'test' END AS split FROM combined c,split_dates,boundary
), wealth AS (
    SELECT *,exp(sum(ln(1+portfolio_return)) OVER(PARTITION BY split ORDER BY day_key)) AS wealth
    FROM classified
)
SELECT *,wealth/greatest(1,max(wealth) OVER(PARTITION BY split ORDER BY day_key))-1 AS drawdown FROM wealth;
