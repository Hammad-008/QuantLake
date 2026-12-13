# Dashboard gallery

[QuantLake](../README.md) / [Animated tour](assets/dashboard-tour.gif) / [Local setup](setup.md)

These screenshots use the recorded January–June 2025 Binance warehouse. The selected pair is BTCUSDT. The sidebar changes the pair on individual-market pages. Some research summaries combine all five markets and label the scope.

## Market Overview

Bitcoin rose 14.50% from the opening price over the chosen interval, yet its largest decline from a previous peak reached 31.67%. The period return alone hides that drawdown. Use **Compare returns** to start two markets at the same value on their first shared minute.

![Bitcoin history with price, volume, return comparisons, VWAP and drawdown](assets/market-overview.png)

## Intraday Patterns

The darkest cell in this view is Monday at 14:00 UTC. It accumulated 79.94 thousand BTC of volume over the sample. This measure adds quantities across all occurrences of a time slot. The calendar can contain more of one weekday than another.

![Heat map of total Bitcoin volume by weekday and UTC hour](assets/intraday-patterns.png)

## SQL Research

**Signal timing** holds the future return constant and changes the input time. The headline covers five markets. The chart underneath follows the selected pair. In **Candle reconciliation**, select ETHUSDT or XRPUSDT to trace the exceptions to the source files.

![The available signal scores 0.488 and the overlapping signal scores 0.610 across five pairs](assets/sql-research.png)

## Warehouse Findings

**Research brief** shows the busiest session, a pattern selected on historical data and a model chosen on validation data. Use **Inspect pattern** to compare the number of occurrences with the number of later volatile hours. The BTC pattern occurred 23 times and preceded six events.

![Hourly Bitcoin study and table of patterns for all five coins](assets/findings.png)

## Early Warnings

This view uses **LightGBM · all five coins + rules** for Bitcoin. Six of 24 alerts were correct. The model missed 26 of 32 unusually volatile hours. Switch to **Model comparisons** to examine probability error, or **Probability calibration** to compare predicted risks with actual frequencies. The [five-market comparison](warnings.md) pools all five selected pairs.

![LightGBM Bitcoin alert outcomes showing correct alerts, false alarms and missed events by week](assets/warnings.png)

## Other pages

| Page | Question to investigate |
|---|---|
| Anomalies | Which unusual trading episodes warrant inspection? |
| Funding and Volatility | What happened to spot volatility around extreme futures funding rates? |
| Regimes | How often did markets occupy each descriptive liquidity state? |
| Signal Research | How well did directional and volatility forecasts perform on later data? |
| Leakage Audit | How do the naive and time-aware ML setups differ when both feature timing and target alignment change? |
| Performance Benchmark | Which workloads favored columnar scans or indexed lookups? |
| Data Quality and Lineage | Which source files contributed rows and why were some trades rejected? |

The [dashboard entry point](../dashboard/app.py) maps these pages to the existing warehouse and research outputs.
