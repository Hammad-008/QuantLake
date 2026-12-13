-- One revision captures exactly what was published at the end of the same transaction.
CREATE TEMP TABLE publication AS SELECT coalesce(max(run_id),0)+1 AS build_id FROM builds;
CREATE TABLE IF NOT EXISTS report_period_versions(
    build_id BIGINT, symbol VARCHAR, grain VARCHAR, period_start DATE, removed BOOLEAN,
    minutes BIGINT, trades HUGEINT, base_volume DOUBLE, quote_turnover DOUBLE,
    opening DOUBLE, closing DOUBLE, PRIMARY KEY(symbol, grain, period_start, build_id)
);
CREATE TEMP VIEW previous_periods AS
SELECT * FROM report_period_versions
QUALIFY row_number() OVER (PARTITION BY symbol,grain,period_start ORDER BY build_id DESC)=1;
CREATE TEMP VIEW published_periods AS
SELECT symbol, CASE WHEN monthly=1 THEN 'month' ELSE 'day' END AS grain,
       coalesce(day,month) AS period_start, minutes,trades,base_volume,quote_turnover,opening,closing
FROM activity_rollup;
INSERT INTO report_period_versions
SELECT (SELECT build_id FROM publication), symbol,grain,period_start, n.symbol IS NULL,
       n.minutes,n.trades,n.base_volume,n.quote_turnover,n.opening,n.closing
FROM published_periods n FULL JOIN (SELECT * FROM previous_periods WHERE NOT removed) p
USING(symbol,grain,period_start)
WHERE n.symbol IS NULL OR p.symbol IS NULL OR
      (n.minutes,n.trades,n.base_volume,n.quote_turnover,n.opening,n.closing)
      IS DISTINCT FROM (p.minutes,p.trades,p.base_volume,p.quote_turnover,p.opening,p.closing);

-- Apply tombstones only AFTER selecting the latest revision visible at the requested build.
CREATE OR REPLACE MACRO report_as_of(requested_build) AS TABLE
SELECT * EXCLUDE(removed), quote_turnover/nullif(base_volume,0) AS vwap FROM (
    SELECT * FROM report_period_versions WHERE build_id<=requested_build
    QUALIFY row_number() OVER (PARTITION BY symbol,grain,period_start ORDER BY build_id DESC)=1
) visible WHERE NOT removed;

CREATE TEMP TABLE day_evidence AS
WITH batches AS (
    SELECT DISTINCT symbol, hr::DATE AS day, unnest(trade_batches) AS batch_key FROM fact_market_hour
), files AS (
    SELECT b.symbol,b.day,to_json(list(struct_pack(batch_key := b.batch_key,
        file_name := m.file_name, checksum := m.checksum, verified := m.checksum_verified)
        ORDER BY b.batch_key))::VARCHAR AS archives
    FROM batches b JOIN batch_manifest m USING(batch_key) GROUP BY b.symbol,b.day
)
SELECT i.*,f.archives FROM inventory i LEFT JOIN files f USING(symbol,day);
CREATE TABLE IF NOT EXISTS report_source_state AS SELECT * FROM day_evidence WHERE false;
CREATE TABLE IF NOT EXISTS report_source_changes(
    build_id BIGINT, symbol VARCHAR, day DATE, change_kind VARCHAR, old_fingerprint UBIGINT,
    new_fingerprint UBIGINT, old_minutes BIGINT, new_minutes BIGINT, old_archives VARCHAR,
    new_archives VARCHAR, PRIMARY KEY(symbol, day, build_id)
);
INSERT INTO report_source_changes
SELECT (SELECT build_id FROM publication),symbol,day,CASE
    WHEN NOT EXISTS (SELECT 1 FROM report_source_changes) THEN 'baseline'
    WHEN p.symbol IS NULL THEN 'added' WHEN n.symbol IS NULL THEN 'removed'
    WHEN n.fingerprint IS DISTINCT FROM p.fingerprint OR n.minutes IS DISTINCT FROM p.minutes THEN 'bars changed'
    ELSE 'archive metadata changed' END,
    p.fingerprint,n.fingerprint,p.minutes,n.minutes,p.archives,n.archives
FROM day_evidence n FULL JOIN report_source_state p USING(symbol,day)
WHERE (n.minutes,n.fingerprint,n.archives) IS DISTINCT FROM (p.minutes,p.fingerprint,p.archives);
CREATE OR REPLACE TABLE report_source_state AS SELECT * FROM day_evidence;
