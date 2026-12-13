# Hourly warehouse findings

[QuantLake](../README.md) / [Printable brief](../reports/QuantLake_Findings.html) / [Warehouse](warehouse.md)

This study forecasts the size of price variation and measures how often volatile hours follow selected patterns. The separate [early-warning experiment](../notebooks/README.md) estimates event probabilities and uses its own training window. The event counts can differ even on the same test dates.

**Market Overview → Compare returns** starts two coins at 100 on their first shared trading minute in the selected period. The overview also reports the largest decline between observed minute closes. **Warehouse Findings → Research brief** compares the selected trading window, pattern and validation-selected model, with links to the underlying counts and forecast scores. The pattern detail shows risk after the pattern, risk without it and the fraction of volatile hours the pattern preceded.

Open **Warehouse Findings** in the dashboard or open the [printable findings brief](../reports/QuantLake_Findings.html) directly in a browser. The brief includes the denominators, evaluation dates and competing results. Its tables are generated from the measured database snapshot.

The following commands rebuild the analytical snapshot and report, then start the dashboard. To view existing results, follow the [restart instructions](setup.md) instead.

```powershell
$env:QL_HOME = "data-binance"
.\.venv\Scripts\python.exe run_pipeline.py insights
.\.venv\Scripts\python.exe run_pipeline.py insights-report --html reports/QuantLake_Findings.html
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

The `insights` command is a separate, bounded refresh of an existing warehouse. It opens the market database read-only, uses one DuckDB worker and one numerical-library thread, and trains one coin at a time. No GPU, new framework, raw archive download or trade benchmark is required. It needs sufficient contiguous history for a 24-hour lookback and time-ordered training, validation and evaluation. The published file is `warehouse/insights.duckdb`.

## What the study measures

| Decision question | Data product and grain | Demonstration |
|---|---|---|
| When is monitoring capacity most useful? | `session_shares`, one pair / day / eight-hour UTC window | The window selected on training data, 08–16 UTC, remained the busiest on all five pairs in the final 37 days. |
| Which activity patterns precede large moves? | `rule_counts`, one pair / rule / split | For ETH, high volatility plus a low hourly return preceded a high-variance hour 13 times among 31 matches. The overall rate was 76 in 887 hours. |
| Which volatility forecast should analysts use? | `fact_hour_forecast`, one pair / observation hour / model | Compare persistence, HAR-style linear regression, LightGBM, and temporal convolution networks with price only or price plus activity. Review individual forecasts, weekly paired losses and models selected on validation. |
| Does cleaning change risk estimates? | `cleaning_minutes` and `cleaning_hours`, one affected pair-minute or pair-hour | Inspect three cleaning policies, official candle checks and source filenames. Review the two affected hours before drawing broader conclusions. |
| Does diversification help on bad Bitcoin days? | `portfolio_days`, one complete shared UTC day | Check stress-day counts alongside portfolio returns. Zero qualifying days in the final split means that period cannot answer the stress-day question. |
| Can we trace an aggregate and correct history? | `fact_market_hour`, `activity_rollup`, `hour_lineage`, `load_days` and `builds` | Drill down from month to day, hour, source batch and checksum. Inspect the number of symbol-day partitions refreshed. |

## Study protocol

- **Time.** Splits use the first 60%, next 20% and last 20% of calendar days. The real-data cutoffs are April 19 and May 25, 2025. At 11:00:01 an example uses the completed 10:00–11:00 hour and forecasts variance calculated from 60 close-to-close minute returns spanning 11:01–12:01. SQL requires complete observed history and target minutes, skips zero-variance targets, and purges examples straddling split boundaries. The extension fitted its models on earlier observations. Earlier project studies already examined the six-month dataset.
- **Mining.** Ten candidate rules consist of four individual conditions and six pairs. The top 20% of training variance, turnover or mean absolute trade imbalance, and the bottom 20% of training hourly return define the input conditions. The high-risk outcome is future realized variance at or above its training 80th percentile. The training winner maximizes lift subject to at least ten matches and 3% antecedent coverage. Test support is joint hits divided by all eligible hours. Confidence is hits divided by matches. Lift divides confidence by the period's overall event rate. Neighboring hours and coins may be dependent. The rules are observational.
- **Deep learning.** A CPU temporal convolutional network trains two three-tap convolution layers (dilations 1 and 4, eight channels) on ordered 60-minute sequences. It pools the earlier and later portions and adds past variance summaries over 1, 4 and 24 hours. Both neural models see minute returns and their magnitudes. The activity model also sees log quote turnover and signed volume imbalance. NumPy implements end-to-end backpropagation and Adam, with a numerical gradient test. Normalization and variance-scale correction use training data. Validation sets the stopping epoch, up to 16 epochs. Models use a fixed seed. LightGBM sees the same flattened sequence and historical summaries. The HAR-style model uses the three variance summaries.
- **Scoring.** QLIKE is `actual / forecast − log(actual / forecast) − 1` on positive variances. MAE measures absolute hourly volatility error in basis points. Every method scores the same eligible timestamps. Average test QLIKE across coins was 0.2438 for the full TCN, 0.2448 for HAR-style regression and 0.3044 for persistence. Persistence had the smallest absolute error (13.51 bp versus 14.32 bp for the full TCN). The tiny gap to HAR-style regression has no established statistical significance. Weekly, paired loss differences are available. A fresh period or exchange and multiple seeds are needed to establish generalization.
- **Cleaning.** The range-based hourly estimate is `sqrt(sum(log(high/low)^2)/(4 log(2)))`. The comparison restores only positive trades rejected for the original price-outlier reason in the same batch and minute. It reconstructs high, low and volume without guessing execution order. A third exploratory policy restores those trades only when the widest of the prior 15 nonempty minutes exceeds the 99th percentile from the preceding seven complete days. It relaxed filtering in the four observed cases. Exchange candles provide a same-venue reference. They do not prove every individual trade was valid.
- **Portfolio.** Daily returns use open-to-close moves, restored equal weights each day, shared complete days, no costs, and no overnight-gap adjustment. Drawdown restarts at unit wealth in each split. Stress means BTC at or below its training-period tenth percentile, about −3.16% here. There were 11 such training days, one validation day and zero final evaluation days.

SQL definitions live in [sql/insights](../sql/insights). The snapshot preserves the SQL, study code digest, input partitions, batch checksums, dependency versions and dated build history. Each fitted TCN has a record in `neural_checkpoints`, with its selected epoch, training count, trainable weights, normalization parameters and SHA-256 digest. A replay test compares a forecast from saved weights with its stored prediction. The real-data market findings apply to five Binance pairs during January–June 2025.
