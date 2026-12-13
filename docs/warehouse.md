# Warehouse design and reporting

[QuantLake](../README.md) / [Setup](setup.md) / [SQL timing study](sql-study.md)

## From source files to facts

Python schedules the stages and provides their file locations. DuckDB executes the transformations and analytics. The main database holds dimensions and derived facts alongside a view over trade files partitioned by symbol key.

| Step | Command | Module | Reads | Writes |
|---|---|---|---|---|
| Extract | `download` | `download.py` | data.binance.vision, exchange info API | `data/raw/*/*.zip` + `.sha256` sidecars, `raw/exchange_info/*.json` |
| Stage | `stage` | `stage.py` | raw zips | `dim_data_batch` (lineage), `dq_profile`, `quarantine_trade`, `ref_kline_1m`, `stg_funding`, `data/staging/trades/symbol=*/batch=*.parquet` |
| Warehouse | `warehouse` | `warehouse.py` | staging | dims (SCD2 `dim_symbol`), `fact_trade` (partitioned Parquet), `fact_bar_1m`, `fact_funding_rate`, `dq_trade_gap`, views (`sql/views.sql`) |
| Science layer | `ml` | `ml.py` | views | regimes, `fact_feature_1m` (bitemporal), `fact_anomaly_event`, `fact_prediction`, `fact_model_fold`, `dim_model`, views (`sql/views_ml.sql`) |
| Analytics | `queries` | `queries.py` + `sql/analytics.sql` | views | 20 named queries, CSVs in `data/warehouse/query_results/` |
| SQL research | `research`, `research-report` | `research.py`, `sql/research/` | minute facts, reference candles, batch and quarantine tables | separate research database with matched observations, audit and inference |
| Benchmark | `benchmark` | `benchmark.py` | `fact_trade` | `bench_result`, `bench_storage` (DuckDB/Parquet vs PostgreSQL or SQLite) |
| Historical findings | `insights` | [insights.py](../quantlake/insights.py), [SQL](../sql/insights) | minute facts and batch metadata | versioned hourly mart and forecasts in `insights.duckdb` |
| Warning study | `early-warning` | [study.py](../quantlake/early_warning/study.py) | published hourly snapshot | completed run folders with scores and model weights |
| Dashboard | `streamlit run dashboard/app.py` | `dashboard/app.py` | views, benchmark tables, research snapshots and completed run summaries | nothing (read-only) |

**Run `ml` after `warehouse`** because the warehouse step resets regimes and features. The `all` command runs both in order.

## Shared dimensions

The core warehouse is a **fact constellation**. Its seven facts describe different observations, from one trade to an entire validation fold. Eight dimensions connect them through **41 logical one-to-many relationships**. Every fact carries a trading pair, UTC date and source batch. The other keys depend on what each row measures.

[![QuantLake entity–relationship diagram showing all 41 joins between eight dimensions and seven core facts](assets/warehouse-erd.svg)](assets/warehouse-erd.svg)

[Open the full-size ER diagram](assets/warehouse-erd.svg). Each dot connects a dimension's primary key to the matching column on a fact. For example, `dim_market.market_key` identifies the market for six facts, including `fact_anomaly_event`. A model fold has no market key.

- **Storage.** `fact_trade` is a DuckDB view over partitioned Parquet. The other six facts are DuckDB tables. The hourly mart and five-coin warning runs have separate outputs.
- **Integrity.** The loader resolves dimension keys. The [referential integrity test](../tests/test_quantlake.py) checks all 41 joins for missing dimension rows. DuckDB does not enforce these joins with foreign key constraints.
- **Lineage.** A model fold can span several files. Its date and batch keys refer to the first validation observation.

<details>
<summary>Explore all 41 relationships in Mermaid</summary>

Each line names the column shared by the dimension on the left and the fact on the right.

```mermaid
erDiagram
    direction LR
    dim_symbol ||--o{ fact_trade : symbol_key
    dim_date ||--o{ fact_trade : date_key
    dim_data_batch ||--o{ fact_trade : batch_key
    dim_time_of_day ||--o{ fact_trade : time_key
    dim_market ||--o{ fact_trade : market_key

    dim_symbol ||--o{ fact_funding_rate : symbol_key
    dim_date ||--o{ fact_funding_rate : date_key
    dim_data_batch ||--o{ fact_funding_rate : batch_key
    dim_time_of_day ||--o{ fact_funding_rate : time_key
    dim_market ||--o{ fact_funding_rate : market_key

    dim_symbol ||--o{ fact_anomaly_event : symbol_key
    dim_date ||--o{ fact_anomaly_event : date_key
    dim_data_batch ||--o{ fact_anomaly_event : batch_key
    dim_time_of_day ||--o{ fact_anomaly_event : time_key
    dim_market ||--o{ fact_anomaly_event : market_key

    dim_symbol ||--o{ fact_bar_1m : symbol_key
    dim_date ||--o{ fact_bar_1m : date_key
    dim_data_batch ||--o{ fact_bar_1m : batch_key
    dim_time_of_day ||--o{ fact_bar_1m : time_key
    dim_market ||--o{ fact_bar_1m : market_key
    dim_liquidity_regime ||--o{ fact_bar_1m : regime_key

    dim_symbol ||--o{ fact_feature_1m : symbol_key
    dim_date ||--o{ fact_feature_1m : date_key
    dim_data_batch ||--o{ fact_feature_1m : batch_key
    dim_time_of_day ||--o{ fact_feature_1m : time_key
    dim_market ||--o{ fact_feature_1m : market_key
    dim_liquidity_regime ||--o{ fact_feature_1m : regime_key
    dim_feature_set ||--o{ fact_feature_1m : feature_set_key

    dim_symbol ||--o{ fact_prediction : symbol_key
    dim_date ||--o{ fact_prediction : date_key
    dim_data_batch ||--o{ fact_prediction : batch_key
    dim_time_of_day ||--o{ fact_prediction : time_key
    dim_market ||--o{ fact_prediction : market_key
    dim_liquidity_regime ||--o{ fact_prediction : regime_key
    dim_feature_set ||--o{ fact_prediction : feature_set_key
    dim_model ||--o{ fact_prediction : model_key

    dim_symbol ||--o{ fact_model_fold : symbol_key
    dim_date ||--o{ fact_model_fold : date_key
    dim_data_batch ||--o{ fact_model_fold : batch_key
    dim_feature_set ||--o{ fact_model_fold : feature_set_key
    dim_model ||--o{ fact_model_fold : model_key
```

</details>

See the [dimension definitions](../sql/schema.sql), [trade and candle construction](../quantlake/warehouse.py), [feature store](../sql/feature_store.sql) and [model facts](../quantlake/ml.py). The [early-warning experiment](../quantlake/early_warning/study.py) writes its predictions to Parquet in a run directory.

## Availability and lineage

Minute bars and their features distinguish the **event time** (`event_ts`) from **availability time** (`available_at`). The 10:00 candle closes at 10:01, and its completed features become usable at 10:01:01 under the assumed processing lag. The naive ML run stamps these values at bar open and measures its return from the open. The point-in-time ML run starts its return after a one-bar delay. Leakage Audit reports this combined difference. To compare signal alignment on an identical outcome, use SQL Research.

1. **Downloader to registry.** `download.fetch` verifies the published SHA-256 and writes a `.sha256` sidecar. `stage.register` re-hashes each zip, compares it to the sidecar and inserts one `dim_data_batch` row (`checksum_verified`). Rerunning skips files already registered.
2. **Stage to quarantine.** `stage_trades` types the CSV, normalises ms/us timestamps to UTC, rejects (with a reason code) null fields, duplicate IDs, non-positive values and bad ticks (price more than `Cfg.outlier_pct`, currently 5%, from the minute median), and writes clean Parquet. Counts per batch must satisfy `rows_raw = rows_clean + rows_rejected` (tested).
3. **Dimensions first, then facts.** `warehouse.run` builds dimensions, then `fact_trade` (SCD2 version resolved by event date, most specific archive selected per symbol and day), then the complete 1-minute grid (`bar_core`), then `fact_bar_1m` and `fact_funding_rate` with `batch_key` lineage.
4. **One definition of every metric.** `sql/views.sql` and `sql/views_ml.sql` are read by the dashboard, the models (`ml.dataset`) and the query library. A change to a shared view propagates to each consumer.
5. **The original ML pipeline writes back to the warehouse.** Predictions, folds and model metadata land in `fact_prediction`, `fact_model_fold`, `dim_model`, so they are queryable like any other fact.
6. **Dashboard** reads DuckDB tables and views. SQL Research reads the separately published research snapshot.

## Incremental publication

The source warehouse retains its fact constellation and versioned symbol dimension. The hourly mart resolves symbol keys against that dimension and reuses the UTC calendar and source batch keys. Additive measures such as turnover and trade count roll up across time. Opening and closing prices use the first and last observation. SQL grouping sets materialize daily and monthly totals. The hourly facts retain the ordered minute sequences used by the models and a bridge to their contributing trade batches.

The loader scans a typed fingerprint and row count per symbol-day. Additions, corrections and removed source days trigger replacement of affected hourly partitions. Source changes to quarantine, reference candles or the batch register also trigger downstream study refreshes. Changed study code or dependency versions invalidate the cached result. If inputs and study code match, a repeat run reuses the previous snapshot. Rolling features, mined rules and models are recomputed on changed builds because a historical correction can affect later periods. The partition fingerprints are change detectors. The published Binance checksums establish archive identity.

The loader checks minute-key uniqueness on refreshed partitions, reconciles minute counts to hourly facts, checks source batch references and verifies forecast timing and positive finite variances. It stages a complete replacement of the small analytical database and publishes it only on success. Tests exercise a late correction, a no-change run, roll-up balance, a failed refresh and preservation of the previous publication.

## One Bitcoin report at five levels of detail

From the project folder in PowerShell, use the existing warehouse.

```powershell
$env:QL_HOME = "data-binance"
.\.venv\Scripts\python.exe run_pipeline.py warehouse-query --symbol BTCUSDT --month 2025-02
.\.venv\Scripts\python.exe run_pipeline.py warehouse-query --symbol BTCUSDT --start 2025-02-01T10:23 --end 2025-02-01T10:38
.\.venv\Scripts\python.exe run_pipeline.py warehouse-proof --symbol BTCUSDT --month 2025-02
.\.venv\Scripts\python.exe run_pipeline.py warehouse-history --symbol BTCUSDT --month 2025-02
```

**Automatic aggregate navigation.** The first query uses one published monthly row. The second uses 15 minute candles. The report chooses the coarsest grain whose calendar boundaries cover the request exactly. Whole days use daily totals and whole hours use hourly totals. All intervals use UTC with an inclusive start and an exclusive end. The output includes the number of calendar minutes actually present. Minute reports check the relevant source-day fingerprints against the publication before reading live candles.

**Roll-up correctness.** The proof independently reads the accepted Binance aggregate-trade facts for one symbol and calendar month. It answers the same question from minute candles, hourly facts, daily totals and the monthly total. It requires a complete calendar month, compares record counts and the last traded price exactly, and compares coin quantity, USDT turnover and volume-weighted average price (VWAP) with relative tolerance `1e-9` and absolute tolerance `1e-8`. VWAP divides total turnover by total coin quantity at every level. For example, buying one coin at 100 and four at 150 gives an average of 140 per coin. The arithmetic average of the two prices would give 125.

| BTCUSDT, February 2025 | Rows contributing to the report | Aggregate-trade records represented | VWAP (USDT per BTC) |
|---|---:|---:|---:|
| Accepted aggregate trades | 48,342,373 | 48,342,373 | 93,200.894747 |
| Minute candles | 40,320 | 48,342,373 | 93,200.894747 |
| Hourly facts | 672 | 48,342,373 | 93,200.894747 |
| Daily totals | 28 | 48,342,373 | 93,200.894747 |
| Monthly total | 1 | 48,342,373 | 93,200.894747 |

All five levels returned 810,850.181300 BTC, 75,571,962,403.12 USDT turnover and a last trade of 84,349.94 USDT at the displayed precision. The proof also prints median query times for three runs per path using one DuckDB worker. These timings exclude opening databases and checking source freshness. The raw path includes resolving the symbol's partition keys. Cache state and machine load affect the timings.

**Historical reporting.** In the recorded build history, versioned reports start at build 5. A fresh installation will have its own build numbers. Add `--as-of 5` to the history command to retrieve the figures published then. Each later build records changed or removed daily and monthly totals and changes in the contributing candle days or their recorded archive metadata. This covers reports by publication time. Older builds 1–4 have build metadata only. A changed candle fingerprint with the same ZIP checksum indicates that the candle data changed while the recorded archive identity stayed the same. Source changes and report revisions are recorded separately because a correction can leave a monthly total unchanged.

For a SQL demonstration, open `data-binance/warehouse/insights.duckdb` directly in DuckDB. Use these two queries to connect a published total with the affected days and files.

```sql
SELECT trades, base_volume, quote_turnover, vwap, closing
FROM report_as_of(5)
WHERE symbol = 'BTCUSDT' AND grain = 'month' AND period_start = DATE '2025-02-01';

SELECT build_id, day, change_kind, old_fingerprint, new_fingerprint, old_archives, new_archives
FROM report_source_changes
WHERE symbol = 'BTCUSDT' AND day >= DATE '2025-02-01' AND day < DATE '2025-03-01'
ORDER BY build_id, day;
```

The isolated correction test changes one synthetic day's archive and trade count. The original monthly report still shows 14,400 records and the corrected report shows 14,402. The same test removes and restores a day, checks a checksum-only revision and verifies that a failed publication preserves the last good build. Run `.\.venv\Scripts\python.exe -m pytest -q tests/test_insights.py -k incremental` to reproduce it.

## OLAP operations

[The analytical query library](../sql/analytics.sql) includes roll-ups, cubes, grouping sets, windows and time-aware joins. Slice by one symbol or dice by a combination of symbols and dates. Then drill from the selected month to the hours and source batches. The proof command above tests whether each route gives the same answer.

## Baseline configuration

`horizon=5` min label, `exec_delay=1` bar, `embargo=5` min, `feature_lag_s=1`, `outlier_pct=0.05`, `n_splits=5`, `seed=42`.

The K-means regimes describe the full sample after the fact. They support slicing and reporting and are excluded from the predictive input columns.

These values apply to the minute-level pipeline. The hourly studies use separate labels, splits and metrics. [Configuration](../quantlake/config.py) also controls the source directory, symbols and archive months.
