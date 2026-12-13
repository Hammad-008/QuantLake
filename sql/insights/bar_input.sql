-- Resolve SCD keys before aggregating at the business grain (symbol, UTC minute).
CREATE TEMP VIEW bars AS
SELECT d.symbol, b.event_ts ts, b.available_at, b.batch_key, b.open, b.high, b.low, b.close,
       b.quote_volume, b.volume, b.trade_count, b.ofi, b.ret_1m, b.is_empty
FROM src.main.fact_bar_1m b JOIN src.main.dim_symbol d USING(symbol_key);
CREATE TEMP VIEW source_day_inventory AS
SELECT symbol, ts::DATE AS day, count(*) AS minutes,
       bit_xor(hash(ts,available_at,batch_key,open,high,low,close,quote_volume,
                    volume,trade_count,ofi,ret_1m,is_empty)) AS fingerprint
FROM bars GROUP BY ALL;
