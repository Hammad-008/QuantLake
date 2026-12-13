# Run the five-coin volatility study

[QuantLake](../README.md) / [Published results](../docs/warnings.md) / [Local setup](../docs/setup.md)

Reading the published results requires no GPU. Use this guide to train a new experiment from a previously built five-coin warehouse.

## Prepare the two inputs

From the repository root, run `python notebooks/package_code.py` to make a fresh bundle. Git excludes the generated ZIP. Build the hourly snapshot with the [historical pipeline](../docs/setup.md#rebuild-with-binance-data) if needed.

Open [QuantLake Early Warning](QuantLake_Early_Warning.ipynb) in VS Code. Select Google's **Colab** kernel and a runtime with an NVIDIA GPU. Cells execute on that runtime. [Google's VS Code extension](https://marketplace.visualstudio.com/items?itemName=Google.colab)

The notebook uses [training requirements](../requirements-early-warning.txt) compatible with multiple runtime images. To compare an environment with the original T4 run, check the [recorded package versions](../requirements/colab-2025-study.txt) and [manifest](../reports/early-warning/inputs/manifest.json). Keep the Windows dependency lock out of Colab.

Only upload these two files to a runtime or storage location you control.

| File from your laptop | Purpose |
|---|---|
| `notebooks/quantlake_colab_code.zip` | A small bundle of the Python modules, SQL input query and ML requirements |
| `data-binance/warehouse/insights.duckdb` | Your published snapshot with the full five-coin hourly histories and minute sequences |

## Option A · Temporary Colab storage

On a fresh Colab server, upload both inputs into the same directory, either `/content/` or `/content/QuantLake/`, **before** running the setup cells. With both files present and Drive unmounted, the notebook can use runtime storage directly. Check the printed GPU name, then run the training cell.

Download the completed `/content/QuantLake-<run-id>.zip` before releasing the server. Extract it under `runs/early-warning/` so that `runs/early-warning/<run-id>/summary/COMPLETE` and `runs/early-warning/<run-id>/inputs/manifest.json` exist. Verify the files locally before disconnecting. A temporary runtime loses its files on release.

## Option B · Persistent Google Drive storage

Create `My Drive/QuantLake/` and upload both inputs there. Run setup, connect Drive, check the printed GPU name and run the training cell. The notebook copies the snapshot to the runtime and saves results under `My Drive/QuantLake/runs/`. Completed models can be reused with the same inputs, code, environment and settings. An interrupted model starts again. A different snapshot, package version, accelerator or experimental configuration creates a separate result directory.

After training, let Google Drive for desktop sync `My Drive/QuantLake/runs/` to your laptop, then open or refresh **Early Warnings**. The dashboard looks in standard Windows Drive locations and in the project's `runs/early-warning/` folder. If your Drive folder has a custom location, set `QL_WARNING_RUNS` to the local path of its `QuantLake/runs` directory before starting Streamlit. You can also copy a completed run folder into `runs/early-warning/`.

## Option C · Local training

Install `requirements-early-warning.txt` in the target environment. The example assumes a CUDA-capable PyTorch installation. Use `--device cpu` for CPU training.

```text
python run_pipeline.py early-warning --snapshot data-binance/warehouse/insights.duckdb --output runs/early-warning --device cuda --folds 1 --seeds 42
```

The standalone module accepts the same flags through `python -m quantlake.early_warning`. For replication across date ranges and initial weights, use `--folds 3 --seeds 11 42 73`. Read the first run before budgeting time for replication. If you update the study modules, rebuild the code bundle from the project root with `python notebooks/package_code.py`.

## Study design

The outcome is a future hour whose realized variance reaches the coin's training-period 80th percentile. The snapshot defines the outcome window using 60 future close-to-close minute returns. For example, a decision at 11:00:01 uses observations available then and the target spans 11:01–12:01 UTC. SQL joins the previous observation by its exact hour. All five coins share the same evaluation hours, have complete histories for the selected features and have published eligible, positive-variance targets. Metrics describe this research cohort. The coverage counts show how many hours enter it. The notebook operates on saved historical observations.

For each fold, earlier dates train the models. The next 14 calendar days select the stopping epoch or tree count. A separate 14 days fit probability calibration and alert thresholds. The last block measures performance. Target windows must finish inside their own block. Features, normalization, event thresholds, rules and graph edges use training data when fitted. Growing training windows can include earlier test dates when those dates become historical. Interior test folds start on Mondays. The original January–June 2025 dataset has already been studied. For a prospective evaluation, fix the experiment, supply an extended snapshot and set `TEST_START` to the first previously unexamined date.

### What the models compare

| Experiment | Question |
|---|---|
| Historical event frequency and logistic regression | How much does a simple probability estimate explain? |
| LightGBM with and without mined rules | Do ordered patterns help once the underlying recent activity is already available? |
| Own coin, own coin plus BTC, all five coins | Which coins add predictive information at the same decision time? Neural encoders learn shared weights across training coins. A target's input mask controls which coins it can see when making a prediction. BTC's own and own-plus-BTC inputs coincide. |
| Cross-coin TCN | Can a residual, dilated temporal convolution learn early warnings from ordered return, magnitude, turnover and signed-pressure sequences? |
| Temporal GNN versus all-coin TCN | Does exchanging information between connected coins improve on giving the TCN the same five histories? The GNN uses a shared minute encoder and two weighted neighbor-aggregation layers. Each node receives messages from its two strongest absolute return correlations in training. |

For each source/target pair SQL supplies the preceding and current market observations. The miner enumerates ordered pairs of high volatility, high turnover, selling pressure and low return. Each of the two positions is one hour apart. Rules need at least 20 matches, at least 3% training coverage and lift above one. Up to two rules per source/target pair become model inputs. The same-coin patterns test ordering within one market. Cross-coin rules test an event on one coin followed by an event on the target coin. The reverse-order control swaps both events and coins. Monthly test tables report occurrences, hits, the usual event rate, confidence and lift. Adjacent hours and different coins can be dependent.

### Reading the outputs

| Output under a run directory | What it tells you |
|---|---|
| `inputs/manifest.json`, `fold-*/design/` | Snapshot and code hashes, coverage, timestamps, outcome thresholds, candidate rules, selected feature slots, scaling and graph weights |
| `summary/rule_stability.csv` | Whether a training rule still occurs and precedes volatility in each later month, including its reverse-order control |
| `summary/metrics.csv` | Alert counts, misses, precision, recall, average precision and Brier scores before and after calibration by coin, fold, model, seed and week |
| `summary/reliability.csv` | Actual event frequency versus the model's mean predicted probability in each occupied probability band |
| `summary/paired_comparisons.csv` | Differences in squared probability error on shared coin-hours. A negative difference favors the first model. The comparison weights weeks equally and reports a week-resampling interval when there are at least eight observed weeks. |
| `summary/predictions.parquet` | Every scored decision, future outcome interval, observed value, event label, raw and calibrated probability, and alert |
| Per-model directories in `fold-*/` | Saved classical estimators or PyTorch weights, probability calibration parameters, alert thresholds and completed test predictions |

Alerts are issued chronologically when a probability passes its calibration-period threshold, up to ten alerts per coin and UTC calendar week. Each model can issue fewer. The test score is never used to rank future alerts within a week. A Brier score is the mean squared error between predicted probability and the event outcome. Lower is better. Average precision summarizes how well a model prioritizes volatile hours. Compare it with the event rate. The study evaluates early warnings. Trading profitability would require a separate test.
