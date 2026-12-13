# QuantLake

**How much of a market signal survives when you use only what was known at decision time?**

QuantLake is an **AI-assisted learning project** in financial data warehousing and quantitative research. It rebuilds one-minute candles from 724 million Binance aggregate trade records and checks them against the exchange. A second experiment tests whether five cryptocurrency markets can warn of an unusually volatile hour.

![Python, SQL, DuckDB, Parquet, LightGBM, PyTorch and Streamlit](docs/assets/stack.svg)

[Check the results](#check-the-results) · [Dashboard gallery](docs/gallery.md) · [Run locally](docs/setup.md) · [Warehouse design](docs/warehouse.md) · [Study protocol](notebooks/README.md) · [Presentations](#presentations-and-handbook)

## One minute changed the conclusion

Buying pressure appeared to rank five-minute price moves well when the signal included the first minute of the move. Its AUC reached **0.610**. At the same decision times, the last available candle scored **0.488**, close to the random ranking reference of 0.500.

| At a 10:14:59 UTC decision | Candle opens | Information available at | Five-minute AUC |
|---|---|---|---:|
| Last usable candle | 10:13 | 10:14:01 | **0.488** |
| Previous candle used too soon | 10:14 | 10:15:01 | 0.488 |
| First minute of the outcome | 10:15 | 10:16:01 | **0.610** |

The [SQL experiment](sql/research/panel.sql) keeps the same future return and changes which candle supplies the score. Across **86,364 scored entries** and **181 matched days**, the apparent gain from seeing the first minute was **+0.122 AUC** (95% weekly bootstrap interval **+0.116 to +0.130**). AUC measures how often an up move ranks above a down move. The higher score uses information that arrived after the decision.

[Explore the daily scores](reports/audit/timing-days.csv) · [Read the timing study](docs/sql-study.md) · [Inspect the evaluation SQL](sql/research/evaluation.sql)

![SQL Research showing the timing comparison across all five markets and the Bitcoin horizon chart](docs/assets/sql-research.png)

## Check the results

From a fresh checkout, run this command with Python 3.10 or later. It uses only the standard library.

```console
python reports/verify.py
```

The [verifier](reports/verify.py) checks nine source files against the archived experiment, reconciles trade counts and repeats 2,000 weekly resamples. It compares weekly alerts with the full test period before ranking all 12 model configurations. It reads only the code and small reports in this repository.

You should see **four candle differences**, a **+0.122 AUC gap** and **189 high-volatility events** across 4,435 coin-hours. [Full reproduction](docs/setup.md#rebuild-with-binance-data) starts with the exchange files and requires substantial storage.

## Where the candles disagreed

The study covers **BTC, ETH, SOL, BNB and XRP** against USDT on Binance from **January through June 2025**. The loader verified [90 monthly archives](reports/audit/ingestion.csv) covering spot aggregate trades, one-minute reference candles and futures funding rates.

| Audit | Measured result |
|---|---:|
| Spot aggregate-trade rows read | 723,964,031 |
| Rows accepted after cleaning | 723,958,460 |
| Rebuilt candles matching exchange prices and volume within tolerance | 1,303,196 / 1,303,200 |

All **four discrepancies** occurred on ETH and XRP at 02:07 and 02:08 UTC on 3 February. The 5% outlier rule quarantined **5,571 rows** in those minutes. Their quantities explain the missing volume. A rule intended to remove bad prices can also remove trading activity during rapid moves.

[Inspect the four records](reports/audit/candle-differences.csv) · [Trace the reconciliation query](sql/research/quality.sql)

## Which model gave the most useful warnings?

The models estimate the chance that next-hour realized variance reaches the coin's training-period 80th percentile. Each model can issue up to ten alerts per coin per UTC week. We set thresholds on earlier data and score alerts in time order.

From **25 May to 30 June 2025**, the five markets shared 887 test hours each. Of 4,435 coin-hours, 189 met the event definition. The temporal convolutional network (TCN) had the lowest average probability error. Logistic regression caught **15 more events** at the cost of **22 more false alarms**.

![Comparison of correct warnings, false alarms and average probability error for five model configurations](docs/assets/warnings-comparison.svg)

The five-coin TCN caught **28 of 189 events**. Its 67 warnings were correct **41.8%** of the time, but it missed **161 events**. The graph neural network (GNN) added one hit and four false alarms relative to that TCN. The preferred model depends on how costly a missed event is compared with a false alarm.

These results cover one historical test window and one neural seed. They measure volatility risk. Profitability and performance on new markets remain untested.

[Compare all 12 variants](docs/warnings.md) · [Inspect the per-coin metrics](reports/early-warning/summary/metrics.csv) · [Open the experiment notebook](notebooks/QuantLake_Early_Warning.ipynb)

## What the warehouse does

```mermaid
flowchart TD
    A["Binance archives and symbol metadata"] --> B["Verify files, type fields and quarantine invalid trades"]
    B --> K["Build dimensions in DuckDB"]
    B --> R["Reference candles and quarantine records"]
    K --> T["Trade facts in partitioned Parquet"]
    K --> U["Funding rates in DuckDB"]
    T --> C["One-minute bars in DuckDB"]
    R --> D["SQL timing and candle audits"]
    C --> D
    C --> E["Hourly features and lineage"]
    E --> F["Pattern mining and volatility warnings"]
    C --> M["Minute features and model results"]
    U --> M
    D --> G["Streamlit dashboard"]
    C --> G
    E --> G
    F --> G
    M --> G
```

[Explore all 41 relationships in the warehouse ER diagram](docs/warehouse.md#shared-dimensions)

- **Warehouse engineering.** Versioned instrument records, batch checksums and shared dimensions connect trades to minute facts. An incremental hourly publication tracks corrections. [One Bitcoin report](docs/warehouse.md#one-bitcoin-report-at-five-levels-of-detail) reconciles 48,342,373 February trade records to one monthly total.
- **Pattern mining.** High volatility and a low hourly return on ETH preceded another volatile hour in 13 of 31 test occurrences. The usual rate in this [separate warehouse study](docs/historical-study.md) was 76 in 887. Small samples limit the conclusion.
- **Storage benchmark.** DuckDB over Parquet computed hourly VWAP in 5.018 seconds versus SQLite's 1,176.032 seconds. Indexed SQLite won the single-day lookup, 0.086 versus 1.304 seconds. [See the workload, storage and limitations](docs/setup.md#benchmark).

## Explore the dashboard

[![Market Overview with Bitcoin price, volume, return ranking and drawdown](docs/assets/market-overview.png)](docs/gallery.md)

[See five dashboard views](docs/gallery.md) · [Watch the dashboard tour](docs/assets/dashboard-tour.gif) · [Download the findings brief](reports/QuantLake_Findings.html)

**Already have the local Binance warehouse?** Run these PowerShell commands from the project root to reopen the dashboard with saved results.

```powershell
$env:QL_HOME = "data-binance"
$env:QL_WARNING_RUNS = "runs/early-warning"
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

**Starting from a clone?** Follow the [installation and demo guide](docs/setup.md). It separates synthetic demo data, the historical study and optional GPU training. The repository includes compact study summaries. Raw archives, local databases and trained checkpoints stay outside Git.

## Presentations and handbook

| What you want to explore | Start here |
|---|---|
| The research question and main findings | [Industry presentation](docs/presentations/QuantLake_Industry_Presentation.pptx) |
| How the warehouse stores and reconciles trades | [Data warehouse presentation](docs/presentations/QuantLake_Data_Warehouse.pptx) |
| How patterns become testable warnings | [Data mining presentation](docs/presentations/QuantLake_Data_Mining.pptx) |
| Schema diagrams, methods and detailed results | [Technical handbook](docs/documentation/QuantLake_Technical_Handbook.docx) |

## Validation and next experiments

[![Study verifier uses Python 3.10 or newer](https://img.shields.io/badge/Verifier-Python%203.10%2B-185767)](reports/verify.py)
[![Development environment uses Python 3.14](https://img.shields.io/badge/Development-Python%203.14-185767)](requirements/py314.lock)
[![Checks with pytest and Ruff](https://img.shields.io/badge/Checks-pytest%20%2B%20Ruff-076953)](.github/workflows/checks.yml)

The [test suite](tests) checks the warehouse, model inputs and dashboard using temporary fixtures and published summaries. The [GitHub workflow](.github/workflows/checks.yml) also checks formatting and produces coverage reports. [Run the checks locally](docs/setup.md#tests).

The data come from one venue and six months. The timing study assumes a one-second publication delay. The next test would freeze the signal, cleaning rules and alert thresholds before scoring a new period, then repeat with measured delays on a second venue. An equal alert budget would make the trade-off between missed events and false alarms easier to compare.

[Research roadmap](docs/related-work.md#research-roadmap) · [Related projects](docs/related-work.md) · [Changelog](CHANGELOG.md)

## Project and acknowledgements

**Maintainer** · Hammad Ahmed

I use QuantLake to learn how data quality and timing affect financial research. I directed the project and used Claude and Codex for code generation, debugging and documentation.

**Market data** · [Binance Public Data](https://github.com/binance/binance-public-data) · [Archive](https://data.binance.vision/)
