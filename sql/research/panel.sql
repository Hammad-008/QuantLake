-- One row per symbol, scheduled UTC entry, and horizon. All timing rules share that row.
-- study_bars contains one symbol at a time, with a unique index on ts.
CREATE TEMP TABLE candidate AS
WITH buckets AS (
    SELECT *, time_bucket(INTERVAL '15 minutes', ts) AS entry_ts FROM study_bars
), targets AS (
    SELECT symbol, entry_ts, h.minutes AS horizon_min,
           count(*) AS observed, count(*) FILTER (WHERE is_empty) AS empty_bars,
           arg_min(open, ts) AS entry_price, arg_max(close, ts) AS exit_price,
           bool_and(coalesce(isfinite(open) AND open > 0 AND isfinite(close) AND close > 0, false)) AS valid_prices
    FROM buckets CROSS JOIN (VALUES (1), (5), (15)) h(minutes)
    WHERE ts < entry_ts + h.minutes * INTERVAL '1 minute'
    GROUP BY symbol, entry_ts, h.minutes
), anchors AS (
    SELECT DISTINCT symbol, entry_ts FROM buckets
)
SELECT a.symbol, a.entry_ts, h.minutes AS horizon_min,
       a.entry_ts - INTERVAL '1 second' AS decision_ts,
       a.entry_ts + h.minutes * INTERVAL '1 minute' AS exit_ts,
       t.entry_price, t.exit_price,
       p.ofi AS available_score, near_bar.ofi AS early_score, inside_bar.ofi AS overlap_score,
       p.usable AS available_ts, near_bar.usable AS early_ts, inside_bar.usable AS overlap_ts,
       CASE
           WHEN coalesce(t.observed, 0) <> h.minutes THEN 'missing target minutes'
           WHEN t.empty_bars > 0 OR NOT t.valid_prices THEN 'empty or invalid target'
           WHEN p.ts IS NULL OR near_bar.ts IS NULL OR inside_bar.ts IS NULL
                OR p.is_empty OR near_bar.is_empty OR inside_bar.is_empty THEN 'missing or empty signal'
           WHEN NOT coalesce(isfinite(p.ofi) AND isfinite(near_bar.ofi) AND isfinite(inside_bar.ofi), false)
                THEN 'invalid signal'
           WHEN NOT coalesce(p.usable <= decision_ts AND near_bar.usable > decision_ts
                AND inside_bar.usable > decision_ts, false) THEN 'unexpected availability'
           WHEN t.exit_price = t.entry_price THEN 'flat return'
           ELSE 'scored' END AS status
FROM anchors a CROSS JOIN (VALUES (1), (5), (15)) h(minutes)
LEFT JOIN targets t ON t.entry_ts = a.entry_ts AND t.symbol = a.symbol AND t.horizon_min = h.minutes
LEFT JOIN study_bars p ON p.ts = a.entry_ts - INTERVAL '2 minutes'
LEFT JOIN study_bars near_bar ON near_bar.ts = a.entry_ts - INTERVAL '1 minute'
LEFT JOIN study_bars inside_bar ON inside_bar.ts = a.entry_ts;
