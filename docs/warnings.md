# Five-coin volatility warnings

[QuantLake](../README.md) / [Run the study](../notebooks/README.md) / [Manifest](../reports/early-warning/inputs/manifest.json) / [View the dashboard](gallery.md#early-warnings)

The model estimates whether the next hour will be unusually volatile. It does not predict which direction the price will move. Each coin has its own event threshold, fixed at the 80th percentile of its future hourly variance in training. A quieter evaluation period can have far fewer than 20% events.

## What each model could see

The [SQL panel](../sql/early_warning_panel.sql) aligns all five markets to common decision times. Each input uses completed history. For a decision at 11:00:01 UTC, the target covers 60 future one-minute returns from 11:01 through 12:01. At 4,318 of 4,344 calendar hours the inputs and targets met the eligibility checks. Three more rows per coin fell on split boundaries.

| Phase | UTC decision dates in 2025 | Hours per coin | Purpose |
|---|---|---:|---|
| Train | 2 Jan – 26 Apr | 2,758 | Fit models, scales, event thresholds, pattern rules and graph weights |
| Tune | 27 Apr – 10 May | 335 | Choose the stopping epoch or number of trees |
| Calibrate | 11 May – 24 May | 335 | Fit probability calibration and set alert thresholds |
| Test | 25 May – 30 Jun | 887 | Score predictions against future observations |

The [historical warehouse study](historical-study.md) ends training earlier and selects a different risk threshold. Its ETH pattern study counts 76 events. This experiment counts 79 for ETH over the same 887 test hours. Use the denominator and threshold belonging to each study.

## Model comparison

![Correct warnings, false alarms and Brier scores for five configurations](assets/warnings-comparison.svg)

**Brier score** averages squared probability errors across all coin-hours. Lower is better. **Precision** is the share of alerts that were right. **Recall** is the share of actual events that triggered an alert. An alert requires reaching a calibration-period threshold, with at most ten alerts per coin per UTC week in arrival order. Models can issue fewer.

| Variant | Brier ↓ | Correct | False | Missed | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|
| TCN · all + rules | 0.03454 | 28 | 39 | 161 | 41.8% | 14.8% |
| GNN · all + rules | 0.03514 | 29 | 43 | 160 | 40.3% | 15.3% |
| TCN · own + rules | 0.03523 | 30 | 48 | 159 | 38.5% | 15.9% |
| TCN · own and BTC + rules | 0.03535 | 32 | 44 | 157 | 42.1% | 16.9% |
| Logistic · own + rules | 0.03539 | 39 | 58 | 150 | 40.2% | 20.6% |
| Logistic · own | 0.03544 | 43 | 61 | 146 | 41.3% | 22.8% |
| LightGBM · own + rules | 0.03619 | 33 | 46 | 156 | 41.8% | 17.5% |
| LightGBM · own | 0.03623 | 33 | 47 | 156 | 41.2% | 17.5% |
| LightGBM · all + rules | 0.03628 | 33 | 48 | 156 | 40.7% | 17.5% |
| LightGBM · all | 0.03629 | 35 | 52 | 154 | 40.2% | 18.5% |
| LightGBM · own and BTC + rules | 0.03643 | 32 | 44 | 157 | 42.1% | 16.9% |
| Historical event frequency | 0.06562 | 3 | 347 | 186 | 0.9% | 1.6% |

The historical frequency baseline assigns every hour of a coin the same score. All tied scores reach its threshold, so the chronological limit takes the earliest eligible hours. Its alert precision is a consequence of that policy and is a poor estimate of random alert performance. The relevant overall event frequency was **189 / 4,435 = 4.26%**.

## How to interpret the trade-off

- **Fewer interruptions.** The five-coin TCN produced 67 alerts, versus 104 for single-coin logistic regression. Precision was similar. The TCN raised 22 fewer false alarms and missed 15 more events.
- **Adding other markets.** Moving from the single-coin TCN to the five-coin TCN reduced Brier error from 0.03523 to 0.03454. Adding BTC alone did not produce the same improvement. When BTC is the target, the own and own-plus-BTC input sets coincide.
- **Graph connections.** The GNN exchanged information between each coin and its two strongest neighbors by absolute training return correlation. It scored worse than the all-coin TCN on probability error in this run.
- **Data mining.** The [miner](../quantlake/early_warning/patterns.py) checks events in consecutive hours, including reversed order. Adding mined rules to all-coin LightGBM changed pooled Brier error by less than 0.00001. Giving each week equal weight instead slightly favored the version without rules. This small effect is sensitive to aggregation.

## Reproduce the comparison

Run `python reports/verify.py` from the repository root. The table pools alert counts and weights Brier scores by hours. [Full metrics](../reports/early-warning/summary/metrics.csv) include one full-fold row per model and coin as well as weekly rows. Summing both would double-count observations. [Paired comparisons](../reports/early-warning/summary/paired_comparisons.csv) give each represented week equal weight. [Calibration bins](../reports/early-warning/summary/reliability.csv) and [rule stability](../reports/early-warning/summary/rule_stability.csv) support the remaining views.

This run used one fold and neural seed 42 on a Tesla T4. Seven calendar weeks are represented, including partial weeks. The code requires eight weeks for a resampled model-comparison interval, so those bounds are blank. The longer **SQL timing study** has its own 27-week interval. The six-month dataset has been examined before. Testing a frozen model on a new period would give stronger evidence of generalization.
