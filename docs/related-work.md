# Related work and open questions

[QuantLake](../README.md) / [Timing study](sql-study.md) / [Warning results](warnings.md)

The projects below provide comparisons for individual research decisions. Their assets, time periods and metrics differ. This is a selected reading list, so it cannot establish priority for any method.

## Market data and time alignment

- [Market Data Lakehouse](https://github.com/ChleoH/Market-data-lakehouse) demonstrates how partitioned Parquet, DuckDB, dbt and Streamlit fit together for daily crypto and macroeconomic data. QuantLake uses individual aggregate trades to investigate how filtering can affect a published minute candle.
- [Crypto Market Data Research Engine](https://github.com/emschutt/crypto-market-data-research-engine) records Binance market events, order-book changes and receipt latency. Receipt timestamps would help test the one-second delay assumption in QuantLake.
- [Freqtrade's lookahead analysis](https://github.com/freqtrade/freqtrade/blob/develop/docs/lookahead-analysis.md) checks for future information by comparing backtests with different signal subsets. QuantLake's [controlled timing experiment](../sql/research/panel.sql) instead varies the input candle for a fixed price window and measures the resulting change in AUC.
- [Order Flow Research Engine](https://github.com/AaroNLaU0307/orderflow-research-engine) documents a preregistered investigation of order-flow signals on perpetual futures. Its [quality report](https://github.com/AaroNLaU0307/orderflow-research-engine/blob/master/reports/QA_SUMMARY.md) reconciles daily trade and candle volumes. QuantLake checks open, high, low, close and volume for each spot minute and identifies the rejected trades behind observed differences.

## Volatility and decision support

- [Intraday Volatility Research](https://github.com/waelsabri11/intraday-volatility-research) describes multiyear BTC and ETH forecasts, rolling evaluation and a position-sizing study with transaction costs. QuantLake currently evaluates alert quality in a single historical window.
- [BTC Volatility DL](https://github.com/sohjangra/btc-volatility-dl) compares neural volatility forecasts for Bitcoin using inputs that include Ethereum. QuantLake varies the set of visible coins, then compares a temporal network with a graph network on matched decisions.
- [Intraday Cryptocurrency Volatility Forecasting](https://github.com/Ashu-42/quant_research_crypto_volatility_forecasting) separates candle observations from the next 15-minute target and checks for gaps. The equivalent checks for this project's five-coin experiment are in [the panel builder](../quantlake/early_warning/panel.py).

## Research roadmap

The published run covers one test period and one neural seed. The experiments below are future work.

| Question | Experiment | Decision criterion |
|---|---|---|
| Does the cleaning rule change model rankings? | Compare two histories against one fixed outcome series. | Compare probability error at the same times and report how often the ranking changes. |
| Can a model catch more events at the same alert budget? | Set the threshold policy on earlier data. Compare the TCN with logistic regression at matched alert counts across several unseen periods. | Report hits, misses and false alarms by coin and week. |
| Does cross-market information help consistently? | Repeat the own-coin, Bitcoin and five-coin variants across rolling test periods with multiple neural seeds. | Estimate paired changes in Brier score and report variation across seeds and time periods. |
| Do the findings transfer to another exchange? | Freeze the pipeline before comparing a second venue. Record message arrival times when possible. | Measure how much performance changes under realistic data delays. |

### First experiment

**Can cleaning an extreme price move change which volatility model appears best?**

The [four observed disagreements](../reports/audit/candle-differences.csv) occupy just two minutes across two markets. They motivate the question but cannot establish a general effect.

1. Freeze the cleaning policies, thresholds, model versions, lag assumptions and main performance metric before evaluating another date range.
2. Build paired histories with the current 5% filter and a documented alternative. Preserve raw rows, rejection reasons and source checksums for both.
3. Hold the evaluation outcome fixed using a common reference series. Compare forecast errors on identical timestamps, both overall and around independently defined stressful periods.
4. Repeat on a second exchange. Quantify uncertainty over time blocks and report how many independent episodes support each result.
5. For alert decisions, compare the number of events captured at equal alert counts. Freeze the threshold-selection procedure on calibration data to avoid selecting winners on the test block.

This would connect an observable warehouse decision to a measurable change in model evaluation.
