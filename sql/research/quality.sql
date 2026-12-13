-- Official and rebuilt candles have the same business key (symbol, UTC minute).
-- Collapse duplicate reference keys only to identify ambiguity. Never score an ambiguous match.
CREATE TEMP TABLE candle_check AS
WITH ref AS (
    SELECT open_time AS ts, count(*) AS copies, min(batch_key) AS ref_batch,
           min(open) AS o, min(high) AS h, min(low) AS l, min(close) AS c, min(volume) AS v
    FROM source.main.ref_kline_1m WHERE symbol = (SELECT symbol FROM current_symbol)
    GROUP BY open_time
)
SELECT (SELECT symbol FROM current_symbol) AS symbol, coalesce(b.ts, r.ts) AS ts,
       b.batch_key AS trade_batch, r.ref_batch, b.close AS built_close, r.c AS exchange_close,
       b.volume AS built_volume, r.v AS exchange_volume,
       CASE WHEN r.copies > 1 THEN 'duplicate reference'
            WHEN b.ts IS NULL THEN 'missing rebuilt candle'
            WHEN r.ts IS NULL THEN 'missing reference'
            WHEN NOT coalesce(isfinite(b.open) AND isfinite(b.high) AND isfinite(b.low)
                 AND isfinite(b.close) AND isfinite(b.volume) AND isfinite(r.o) AND isfinite(r.h)
                 AND isfinite(r.l) AND isfinite(r.c) AND isfinite(r.v), false) THEN 'invalid value'
            WHEN NOT (near_value(b.open,r.o) AND near_value(b.high,r.h)
                 AND near_value(b.low,r.l) AND near_value(b.close,r.c)) THEN 'price difference'
            WHEN NOT near_value(b.volume,r.v) THEN 'volume difference'
            ELSE 'match' END AS status,
       greatest(abs(b.open-r.o), abs(b.high-r.h), abs(b.low-r.l), abs(b.close-r.c)) AS max_price_error,
       abs(b.volume-r.v) AS volume_error
FROM study_bars b FULL OUTER JOIN ref r ON b.ts = r.ts;

-- Trace sample discrepancies to archives and measure how much quantity the outlier filter removed.
CREATE TEMP TABLE evidence AS
WITH sample AS (
    SELECT * FROM candle_check WHERE status <> 'match'
    QUALIFY row_number() OVER (PARTITION BY status ORDER BY ts) <= 5
), rejected AS (
    SELECT batch_key, date_trunc('minute', ts) AS minute,
           count(*) AS rejected_trades, sum(qty) AS rejected_qty
    FROM source.main.quarantine_trade
    WHERE reason='price_outlier' AND symbol=(SELECT symbol FROM current_symbol)
    GROUP BY ALL
)
SELECT s.*, trades.file_name AS trade_file, klines.file_name AS candle_file,
       coalesce(r.rejected_trades, 0) AS outlier_trades,
       coalesce(r.rejected_qty, 0) AS outlier_qty,
       exchange_volume - built_volume - coalesce(r.rejected_qty, 0) AS unexplained_qty
FROM sample s LEFT JOIN rejected r ON r.batch_key=s.trade_batch AND r.minute=s.ts
LEFT JOIN source_batches trades ON trades.batch_key=s.trade_batch
LEFT JOIN source_batches klines ON klines.batch_key=s.ref_batch;
