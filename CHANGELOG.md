# QuantLake changelog

## Unreleased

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
