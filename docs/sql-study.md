# What did the signal know at decision time?

[QuantLake](../README.md) / [Data and setup](setup.md) / [Daily results](../reports/audit/timing-days.csv)

The time on a candle marks its opening. Using the final trade balance at that instant would let the model see the rest of the minute. This experiment moves the input timestamp while keeping the future return fixed.

**Can a researcher make buying pressure appear predictive by using a candle that finishes after the decision?** QuantLake tests this on the same coins, decision times and future returns. A second SQL study checks how closely the candles built from accepted trades reproduce the exchange's own candles.

To inspect an existing Binance study, run these commands in PowerShell.

```powershell
$env:QL_HOME = "data-binance"
.\.venv\Scripts\python.exe run_pipeline.py research-report
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Choose **SQL Research** in the dashboard. Open **Signal timing**, select a coin, compare the three horizons, then expand **Trace five decisions in UTC**. Under **Candle reconciliation**, choose ETHUSDT to see the discrepancy and original filenames. Both sections expose the exact SQL stored with the run.

To reproduce the study from an existing warehouse, run `python run_pipeline.py research` using the project virtual environment and the same `QL_HOME`. It reads the minute bars, reference candles, batch register and quarantine in a consistent read-only transaction. It builds one symbol at a time with one DuckDB worker, a 512 MB DuckDB memory setting and a 2 GB spill allowance. A successful build replaces `warehouse/research.duckdb` as a unit. Failed builds leave the last successful snapshot in place. Rebuild the snapshot after updating the source warehouse. The normal `all` command also publishes it at the end.

## Where SQL does the work

| Question | Implementation | What SQL contributes |
|---|---|---|
| How do raw trades become candles? | [minute_bars.sql](../sql/minute_bars.sql) | Groups trades by pair and minute, computes OHLC and volume, fills empty minutes with a flag, calculates buying pressure. The warehouse executes this file. |
| What does the ML model receive? | [feature_core.sql](../sql/feature_core.sql), [feature_store.sql](../sql/feature_store.sql) | Window functions build recent returns and trading measures. A time-aware funding join uses the latest available event. Each feature version receives an availability timestamp. |
| Did the cleaning rule change the market record? | [quality.sql](../sql/research/quality.sql) | Compares both feeds minute by minute using a full outer join. Preserves absent or duplicate reference keys and traces discrepancy examples to archive names and quarantined trades. |
| Is a timing comparison fair? | [panel.sql](../sql/research/panel.sql) | Puts all three signal readings and one shared outcome on the same row. Rejects unusable windows and records the reason. |
| How large and stable is the measured difference? | [evaluation.sql](../sql/research/evaluation.sql) | Computes tie-aware daily AUC, pairs the days across symbols and estimates an interval by resampling calendar weeks. |
| How can another person inspect the evidence? | [research_report.sql](../sql/research_report.sql) | Five reproducible result tables, readable through DuckDB or the report command. |

## Study design and results

The signal is the share of traded quantity attributable to buyer-initiated trades minus the share attributable to seller-initiated trades. Positive means stronger buying pressure. Its sign and definition stay fixed, and this experiment needs no fitted model. Every quarter hour supplies one entry for each of the 1-, 5- and 15-minute horizons. Targets run from the entry minute's open through the last minute's close. Outcomes at the same horizon do not overlap for a given coin.

For a **10:15 UTC entry**, the simulated decision is **10:14:59**. Three readings of the same signal are compared.

| Reading | One-minute candle opens | Complete and usable with the assumed one-second lag |
|---|---|---|
| Available before decision | 10:13 | 10:14:01 |
| Previous candle used too soon | 10:14 | 10:15:01 |
| First candle inside the target | 10:15 | 10:16:01 |

For the five-minute comparison, all three use the same return from the 10:15 open to the end of the 10:19 candle. SQL requires a complete target window and usable values for all three readings. It records flat returns separately because they have no up/down direction. Buying pressure is used as a ranking score. An AUC of 0.5 is the random-ranking reference.

**January–June 2025, five Binance pairs.** There were 86,880 scheduled five-minute entries, 86,364 scored entries, 511 flat returns and five entries with missing or empty signal history. The primary comparison weights symbols equally within each shared date, then weights dates equally.

| Future period | Available AUC | Previous candle used too soon | First candle inside the target |
|---|---:|---:|---:|
| 1 minute | 0.481 | 0.482 | 0.786 |
| **5 minutes (primary)** | **0.488** | **0.488** | **0.610** |
| 15 minutes | 0.487 | 0.492 | 0.565 |

The five-minute AUC difference for the overlapping candle versus the available candle was **+0.122**, with a **95% week-bootstrap interval of +0.116 to +0.130**. The comparison spans 181 matched dates and 27 calendar weeks. The largest apparent gain came from seeing trading activity *inside* the period being predicted. A prematurely used candle from the preceding minute produced a much smaller change. These scores describe a single signal. The Leakage Audit page separately compares the trained ML models, whose two setups also change the target window.

**Candle audit.** The two feeds agreed on open, high, low, close and volume in **1,303,196 of 1,303,200** symbol-minutes at the stated tolerance. Four had price differences and volume shortfalls. ETHUSDT and XRPUSDT both differed at **02:07 and 02:08 UTC on 3 February 2025**. Across those four rows the 5% price-outlier rule quarantined 5,571 aggregate-trade rows. The excluded quantities accounted for the volume differences within floating-point rounding. This identifies a cost of the cleaning policy during rapid price moves. The audit preserves both versions and the evidence for review.

**Reproduction details.** The candle tolerance is `1e-8 + 1e-7 × abs(reference)` for each field. Each minute receives one status, with price differences taking precedence over volume differences. Aggregate-trade counts and exchange execution counts have different definitions and are excluded from the field comparison. The time comparison uses only symbol-days with both positive and negative returns when calculating AUC. The primary estimate requires all study symbols on the same date. The interval uses 2,000 deterministic draws of observed calendar weeks with replacement, keeping all dates and coins in each selected week together. Fewer than eight represented weeks suppress the interval. The research database includes individual cohort rows, daily scores, exclusions, SQL text and hashes, the DuckDB version and the input batch checksums.

**External validity.** These are retrospective results from one venue and six months, using an assumed processing lag. The interval measures variation across the observed weeks and relies on weeks being suitable sampling units. A next study could freeze this protocol before collecting another period, replicate it on another exchange, and test whether the conclusion changes with measured delays, different block lengths, or a reviewed outlier policy. Any trading-profit question would additionally require execution costs and a separately evaluated strategy.

## Check the reported numbers

[The daily scores](../reports/audit/timing-days.csv) have one row per matched date. Run `python reports/verify.py` from the repository root to aggregate the dates and repeat the 2,000 weekly resamples with Python. The [SQL result](../reports/audit/timing-result.csv) contains the reference estimate. Recomputing each coin's daily AUC from individual observations requires the source warehouse.

The [entry counts](../reports/audit/timing-population.csv), [candle counts](../reports/audit/candle-counts.csv) and [four differences](../reports/audit/candle-differences.csv) are small exports of the [report queries](../sql/research_report.sql). Look at the two minutes on ETH first. The audit flags 2,006 and 659 trades respectively. XRP accounts for the remaining 2,906. Restoring every flagged trade without review would be a different cleaning assumption.
