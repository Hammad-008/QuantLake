CREATE TABLE study_symbols AS
SELECT DISTINCT s.symbol FROM source.main.fact_bar_1m b
JOIN source.main.dim_symbol s USING (symbol_key)
UNION SELECT DISTINCT symbol FROM source.main.ref_kline_1m;

CREATE TABLE source_batches AS
SELECT batch_key, source, symbol, file_name, checksum, checksum_verified, rows_raw, rows_clean
FROM source.main.dim_data_batch WHERE source IN ('aggTrades', 'klines');

CREATE TEMP TABLE current_symbol(symbol VARCHAR);
CREATE TEMP MACRO near_value(actual, reference) AS
    abs(actual - reference) <= 1e-8 + 1e-7 * abs(reference);
