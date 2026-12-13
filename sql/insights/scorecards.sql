CREATE OR REPLACE VIEW forecast_scores AS
WITH loss AS (SELECT *,actual/prediction AS ratio FROM fact_hour_forecast)
SELECT symbol,split,model,count(*) AS forecasts,
       avg(ratio-ln(ratio)-1) AS qlike,
       avg(abs(sqrt(actual)-sqrt(prediction)))*10000 AS volatility_mae_bps
FROM loss GROUP BY ALL;

-- Fix the selected method on validation before reading the test comparison.
CREATE OR REPLACE VIEW validation_choices AS
WITH selected AS (SELECT * FROM forecast_scores WHERE split='validation'
    QUALIFY row_number() OVER(PARTITION BY symbol ORDER BY qlike,model)=1)
SELECT s.symbol,s.model,t.forecasts,s.qlike AS validation_loss,t.qlike AS test_loss,
       b.qlike AS persistence_loss,1-t.qlike/nullif(b.qlike,0) AS test_improvement
FROM selected s JOIN forecast_scores t ON t.symbol=s.symbol AND t.model=s.model AND t.split='test'
JOIN forecast_scores b ON b.symbol=s.symbol AND b.model='Last hour' AND b.split='test';

-- Additive volume and activity roll up. Prices use the first open and last close.
CREATE OR REPLACE TABLE activity_rollup AS
SELECT symbol,date_trunc('month',hr)::DATE AS month,hr::DATE AS day,
       grouping(hr::DATE) AS monthly,sum(turnover ORDER BY hr) AS quote_turnover,sum(trades) AS trades,
       sum(base_volume ORDER BY hr) AS base_volume,
       sum(minutes) AS minutes,arg_min(open,hr) AS opening,arg_max(close,hr) AS closing
FROM fact_market_hour GROUP BY GROUPING SETS
    ((symbol,date_trunc('month',hr)::DATE,hr::DATE),(symbol,date_trunc('month',hr)::DATE));
CREATE OR REPLACE VIEW hour_lineage AS
SELECT f.symbol,f.hr,f.trades,f.turnover,s.batch_key,s.file_name,s.checksum,s.checksum_verified
FROM fact_market_hour f CROSS JOIN unnest(f.trade_batches) ids(batch_key)
JOIN batch_manifest s ON s.batch_key=ids.batch_key;

CREATE OR REPLACE VIEW weekly_comparison AS
WITH losses AS (SELECT symbol,decision_ts,hr,model,
    actual/prediction-ln(actual/prediction)-1 AS loss FROM fact_hour_forecast WHERE split='test')
SELECT a.symbol,date_trunc('week',a.decision_ts)::DATE AS week_start,b.model AS comparator,
       count(*) AS paired_hours,avg(a.loss-b.loss) AS tcn_minus_comparator
FROM losses a JOIN losses b USING(symbol,hr)
WHERE a.model='TCN price + activity' AND b.model<>'TCN price + activity' GROUP BY ALL;

-- Pick a trading window from early history. Check its turnover share on later complete days.
CREATE OR REPLACE TABLE session_shares AS
WITH sessions AS (
    SELECT symbol,hr::DATE AS day,hour(hr)//8 AS session_id,sum(turnover) AS quote_turnover,
           sum(minutes) AS minutes FROM fact_market_hour GROUP BY ALL
), shares AS (
    SELECT *,quote_turnover/nullif(sum(quote_turnover) OVER w,0) AS share
    FROM sessions WINDOW w AS (PARTITION BY symbol,day) QUALIFY sum(minutes) OVER w=1440
)
SELECT symbol,day,session_id,share,CASE WHEN day<validation_start THEN 'train'
    WHEN day<test_start THEN 'validation' ELSE 'test' END AS split FROM shares,split_dates;
CREATE OR REPLACE VIEW busiest_session AS
WITH scores AS (SELECT symbol,session_id,split,count(share) AS days_seen,avg(share) AS mean_share
    FROM session_shares GROUP BY ALL),
ranked AS (SELECT *,rank() OVER(PARTITION BY symbol,split ORDER BY mean_share DESC) AS pos FROM scores)
SELECT a.symbol,a.session_id,a.mean_share AS train_share,b.mean_share AS test_share,
       b.pos AS test_rank,b.days_seen AS test_days
FROM ranked a JOIN ranked b USING(symbol,session_id) WHERE a.split='train' AND a.pos=1 AND b.split='test';
