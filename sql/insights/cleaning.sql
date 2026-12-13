-- Reintroduce only positive, price-outlier trades from the batch that supplied this candle.
-- High, low and volume can be reconstructed exactly without guessing trade ordering.
CREATE OR REPLACE TABLE cleaning_minutes AS
WITH rejected AS (
    SELECT symbol,batch_key,date_trunc('minute',ts) AS minute,count(*) AS restored_rows,
           min(price) lo,max(price) hi,sum(qty) AS qty
    FROM src.main.quarantine_trade WHERE reason='price_outlier' AND price>0 AND qty>0 GROUP BY ALL
), reference AS (
    SELECT k.symbol,k.open_time,min(k.low) AS lo,min(k.high) AS hi,min(k.volume) AS vol,
           min(k.batch_key) AS ref_batch,count(*) AS copies FROM src.main.ref_kline_1m k
    SEMI JOIN rejected r ON k.symbol=r.symbol AND k.open_time=r.minute GROUP BY ALL
)
SELECT b.symbol,b.ts,b.batch_key,r.restored_rows,r.qty AS restored_quantity,b.volume AS clean_volume,
       b.volume+r.qty AS restored_volume,b.high AS clean_high,b.low AS clean_low,
       CASE WHEN b.is_empty THEN r.hi ELSE greatest(b.high,r.hi) END AS restored_high,
       CASE WHEN b.is_empty THEN r.lo ELSE least(b.low,r.lo) END AS restored_low,
       k.ref_batch, k.copies AS reference_copies,
       CASE WHEN k.copies=1 THEN abs(restored_high-k.hi)<=1e-8+1e-7*abs(k.hi)
         AND abs(restored_low-k.lo)<=1e-8+1e-7*abs(k.lo)
         AND abs(restored_volume-k.vol)<=1e-8+1e-7*abs(k.vol) END AS restored_matches
FROM bars b JOIN rejected r ON b.symbol=r.symbol AND b.ts=r.minute AND b.batch_key=r.batch_key
LEFT JOIN reference k ON k.symbol=b.symbol AND k.open_time=b.ts;
CREATE OR REPLACE TABLE cleaning_hours AS
WITH affected AS (SELECT DISTINCT symbol,date_trunc('hour',ts) AS hr FROM cleaning_minutes),
loss AS (SELECT b.symbol,a.hr,count(*) AS minutes,sum(coalesce(m.restored_rows,0)) AS restored_rows,
    sum(ln(b.high/b.low)^2) AS clean_sum,
    sum(ln(coalesce(m.restored_high,b.high)/coalesce(m.restored_low,b.low))^2) AS restored_sum
    FROM bars b JOIN affected a ON a.symbol=b.symbol AND a.hr=date_trunc('hour',b.ts)
    LEFT JOIN cleaning_minutes m ON m.symbol=b.symbol AND m.ts=b.ts GROUP BY ALL)
SELECT symbol,hr,minutes,restored_rows,10000*sqrt(clean_sum/(4*ln(2))) AS clean_vol_bps,
       10000*sqrt(restored_sum/(4*ln(2))) AS restored_vol_bps,
       restored_vol_bps/nullif(clean_vol_bps,0)-1 AS relative_change FROM loss;

-- Exploratory third policy: relax the existing outlier filter after an unusually wide recent minute.
-- For each affected minute, compare the preceding 15 minutes to the seven days BEFORE that window.
CREATE OR REPLACE TABLE adaptive_cleaning AS
WITH history AS (
    SELECT m.symbol,m.ts,
       count(b.ts) FILTER (WHERE b.ts>=m.ts-INTERVAL '15 minutes') AS recent_n,
       count(b.ts) FILTER (WHERE b.ts<m.ts-INTERVAL '15 minutes') AS reference_n,
       max(ln(b.high/b.low)) FILTER (WHERE b.ts>=m.ts-INTERVAL '15 minutes') AS recent_range,
       quantile_cont(ln(b.high/b.low),.99) FILTER (WHERE b.ts<m.ts-INTERVAL '15 minutes') AS prior_p99
    FROM cleaning_minutes m LEFT JOIN bars b ON b.symbol=m.symbol AND b.ts<m.ts
      AND b.ts>=m.ts-INTERVAL '7 days'-INTERVAL '15 minutes' AND NOT b.is_empty
    GROUP BY m.symbol,m.ts
)
SELECT m.symbol,m.ts,recent_n,reference_n,recent_range,prior_p99,
       coalesce(recent_n=15 AND reference_n=10080 AND recent_range>prior_p99,false) AS relaxed,
       CASE WHEN relaxed THEN restored_volume ELSE clean_volume END AS adaptive_volume,
       CASE WHEN relaxed THEN restored_high ELSE clean_high END AS adaptive_high,
       CASE WHEN relaxed THEN restored_low ELSE clean_low END AS adaptive_low
FROM history JOIN cleaning_minutes m USING(symbol,ts);
ALTER TABLE cleaning_hours ADD COLUMN adaptive_vol_bps DOUBLE;
UPDATE cleaning_hours h SET adaptive_vol_bps=s.adaptive_vol_bps FROM (
    SELECT b.symbol,date_trunc('hour',b.ts) AS hr,
        10000*sqrt(sum(ln(coalesce(a.adaptive_high,b.high)/coalesce(a.adaptive_low,b.low))^2)/(4*ln(2))) AS adaptive_vol_bps
    FROM bars b JOIN cleaning_hours k ON k.symbol=b.symbol AND k.hr=date_trunc('hour',b.ts)
    LEFT JOIN adaptive_cleaning a ON a.symbol=b.symbol AND a.ts=b.ts GROUP BY ALL
) s WHERE h.symbol=s.symbol AND h.hr=s.hr;
