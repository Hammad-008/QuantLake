CREATE OR REPLACE TABLE split_dates AS
WITH bounds AS (SELECT min(day) first_day, max(day)+1 end_day FROM load_days)
SELECT *, first_day+floor((end_day-first_day)*0.6)::INT validation_start,
          first_day+floor((end_day-first_day)*0.8)::INT test_start FROM bounds;

-- Forecast at 11:00:01 using the 10:00 hour. Target uses closes from 11:01 to 12:01.
-- Squared returns of the 11:01 ... 12:00 minute bars span precisely that target.
CREATE OR REPLACE TABLE forecast_cohort AS
WITH valid AS (
    SELECT * FROM fact_market_hour WHERE minutes=60 AND returns_seen=60 AND empty_minutes=0
), history AS (
    SELECT *, avg(rv) OVER w4 AS rv4, avg(rv) OVER w24 AS rv24, count(*) OVER w24 AS history_hours
    FROM valid WINDOW w4 AS (PARTITION BY symbol ORDER BY hr RANGE BETWEEN INTERVAL '3 hours' PRECEDING AND CURRENT ROW),
                      w24 AS (PARTITION BY symbol ORDER BY hr RANGE BETWEEN INTERVAL '23 hours' PRECEDING AND CURRENT ROW)
), labels AS (
    SELECT h.symbol,h.hr,h.decision_ts,h.rv,h.rv4,h.rv24,h.turnover,h.trades,h.abs_pressure,
           ln(h.close/h.open) AS hour_return, n.hr+INTERVAL '1 minute' AS target_start,
           z.hr+INTERVAL '1 minute' AS target_end,
           n.rv - n.first_return*n.first_return + z.first_return*z.first_return AS actual
    FROM history h JOIN valid n ON n.symbol=h.symbol AND n.hr=h.hr+INTERVAL '1 hour'
    JOIN fact_market_hour z ON z.symbol=h.symbol AND z.hr=h.hr+INTERVAL '2 hours'
    JOIN bars first_bar ON first_bar.symbol=z.symbol AND first_bar.ts=z.hr
    WHERE h.history_hours=24 AND z.first_return IS NOT NULL AND NOT first_bar.is_empty
)
SELECT labels.*, CASE WHEN target_end<=validation_start THEN 'train'
    WHEN decision_ts>=validation_start AND target_end<=test_start THEN 'validation'
    WHEN decision_ts>=test_start THEN 'test' ELSE 'boundary' END AS split
FROM labels CROSS JOIN split_dates
WHERE decision_ts<=target_start AND actual>0 AND isfinite(actual) AND rv>0;
