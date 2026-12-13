# QuantLake changelog

## v1.0.0 — 13 December 2026

### Warehouse reliability

- Sum trades in ID order within each minute so parallel rebuilds preserve candle values and hourly refresh fingerprints.
- Compare all trade, candle and batch columns across single-threaded and parallel rebuilds in a separate test warehouse. The analytical queries keep their market regime labels even if the rebuild fails.
- Document all 41 logical joins in the [warehouse ER diagram](docs/warehouse.md#shared-dimensions) and show the dimension-first build order in the technical handbook.

### Research baseline

- Rebuilt and reconciled January–June 2025 Binance candles for five USDT markets. [Four candles differed from the reference](reports/audit/candle-differences.csv).
- Compared available and overlapping market signals on the same dates. The [SQL timing study](docs/sql-study.md) measured a 0.122 AUC gap.
- Published the [five-coin warning comparison](docs/warnings.md) with 12 configurations and a single historical test window.

### Repository preparation

- Added a Windows Python 3.14 dependency lock and separate version constraints for the recorded Colab study.
- Added automated source integrity, reporting, formatting and test checks, including an optional CPU job for the neural tests.
- Added tests for the public summaries, dashboard views and three-trade benchmark fixture.
- Moved the [presentations and handbook](README.md#presentations-and-handbook) under `docs/` and cleared notebook output for a clean checkout.
- Preserved the published experiment source hashes and original result tables. This update does not introduce a new model run.
