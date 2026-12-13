CREATE TEMP TABLE study_bars AS
SELECT s.symbol, b.event_ts AS ts, b.available_at + INTERVAL '1 second' AS usable,
       b.open, b.high, b.low, b.close, b.volume, b.ofi, b.is_empty, b.batch_key
FROM source.main.fact_bar_1m b JOIN source.main.dim_symbol s USING (symbol_key)
WHERE s.symbol = (SELECT symbol FROM current_symbol);

-- Fail the build on duplicate bar keys. A duplicate would multiply targets and joins.
CREATE UNIQUE INDEX minute_key ON study_bars(ts);
