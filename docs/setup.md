# Run QuantLake

[Overview](../README.md) / [Dashboard tour](gallery.md) / [Warehouse guide](warehouse.md) / [Optional model training](../notebooks/README.md)

Choose a path before starting. Commands use Windows PowerShell from the project root. On macOS or Linux, use `.venv/bin/python` and set environment variables with `export`.

| Goal | Requirements | What runs |
|---|---|---|
| Review the published results | Python 3.10+ | `python reports/verify.py` checks the archived source hashes and saved reports using the standard library |
| Reopen an existing warehouse | Base environment and local warehouse | Streamlit reads existing results |
| Explore the pipeline on generated trades | Base environment, CPU and temporary local disk | Synthetic ingestion, feature engineering, baseline models, queries, benchmark and SQL audit |
| Recreate the Binance study | Network, substantial local storage and time | Historical download, ETL, baseline models and research |
| Train the five-coin warning models | Published hourly snapshot and optional PyTorch dependencies | A separate local CPU or CUDA experiment, or Colab |

## Reopen an existing warehouse

Use this after restarting a laptop with the full local project. Leave the terminal open while using the app. Stop it with `Ctrl+C`.

```powershell
$env:QL_HOME = "data-binance"
$env:QL_WARNING_RUNS = "runs/early-warning"
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

The usual address is [localhost:8501](http://localhost:8501). Open [Early Warnings](http://localhost:8501/?page=warnings) to select a model. These commands start the viewer only. Your local predictions and weights remain in the run directory. If the warehouse is missing, use the setup steps below.

## Install from a checkout

For the closest match to the tested Windows environment, start with 64-bit Python 3.14 in an empty checkout. The [version lock](../requirements/py314.lock) records the Windows Python 3.14.4 packages, including transitive dependencies. Use it as a constraints file. Existing users can keep their working environment.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c requirements/py314.lock
.\.venv\Scripts\python.exe -m pip check
```

For a different platform or Python version, create a fresh virtual environment and install the [base requirements](../requirements.txt) without the Windows constraints. Versions may differ. The dashboard and local warehouse can run without PyTorch.

The [five-coin experiment](../notebooks/README.md) used a separate Python 3.13.18 Colab environment on a Tesla T4. The [study constraints](../requirements/colab-2025-study.txt) list the nine packages recorded in the [manifest](../reports/early-warning/inputs/manifest.json). They include a specific CUDA build of PyTorch. Use them only to check or recreate a compatible GPU environment. The original manifest does not describe the entire Colab image.

## Synthetic demo

Run the following in a fresh shell with the default symbols and months. The demo uses a separate `data` directory. If this directory already contains a warehouse you need, choose a new location for `QL_HOME`.

```powershell
$env:QL_HOME = "data"
.\.venv\Scripts\python.exe run_pipeline.py all --synth --days 10
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

The generator injects duplicate IDs, gaps, suspicious prices, mixed timestamp precision and an instrument change. It also creates artificial order-flow persistence. Use it for development. The gaps between partial months make it unsuitable for reproducing the historical hourly studies. The `all` command includes the benchmark, standard ML pipeline and SQL Research. It does **not** build `insights.duckdb` or train the five-coin warning experiment.

## Display the published warning results

A base warehouse with the five pairs must exist before the app can open. If you have a local or synthetic warehouse but no saved model run, point the viewer at the small research summary included here.

```powershell
$env:QL_WARNING_RUNS = "reports/early-warning"
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Keep `QL_HOME` pointed at the warehouse you chose. **Early Warnings now shows the recorded Binance study**, even if the other pages are showing generated data. This is for inspecting saved metrics. Dated prediction examples require the full local `summary/predictions.parquet`. Restore `QL_WARNING_RUNS` to `runs/early-warning` to see personal runs again.

## Rebuild with Binance data

The reported snapshot covers BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT and XRPUSDT, January–June 2025 UTC. The [downloader](../quantlake/download.py) retrieves 30 monthly archives each for spot aggregate trades, reference candles and USDⓈ-M futures funding. It verifies SHA-256 checksums and records exchange information. A missing archive, missing checksum or invalid instrument coverage can stop a run.

**Resource planning.** The recorded installation used approximately 11.24 GB of raw files, 8.75 GB of staging and 16.95 GB of warehouse files. This totals **36.94 GB** in decimal units. The optional SQLite benchmark adds another **48.47 GB**, bringing the total to **85.41 GB**. Reserve additional free space for temporary work. Actual disk consumption depends on the workload and file formats. Heavy steps can use substantial CPU and RAM. The SQL research and hourly publishers each set DuckDB to one thread and a 512 MB memory limit. That limit does not apply to the entire pipeline or every Python allocation.

Close dashboard readers before replacing a warehouse. These commands write local data. Use an empty `QL_HOME` for a fresh build. Stop at a failed step and investigate before continuing.

```powershell
$env:QL_HOME = "data-binance"
.\.venv\Scripts\python.exe run_pipeline.py download
.\.venv\Scripts\python.exe run_pipeline.py stage
.\.venv\Scripts\python.exe run_pipeline.py warehouse
.\.venv\Scripts\python.exe run_pipeline.py ml
.\.venv\Scripts\python.exe run_pipeline.py queries
.\.venv\Scripts\python.exe run_pipeline.py research
.\.venv\Scripts\python.exe run_pipeline.py insights
```

Rebuilding `warehouse` replaces trade partitions and resets derived features and regimes. Rerun `ml` after a rebuild. Refresh `research` and `insights` after upstream changes. The latter trains the separate CPU variance forecasts. Use `research-report` or `insights-report` to inspect a completed publication. For the five-coin warning study, follow the [experiment guide](../notebooks/README.md).

`QL_SYMBOLS` and `QL_MONTHS` accept comma-separated lists without spaces. Changing them changes the study. The early-warning panel expects all five pairs. The spot parser handles millisecond and microsecond Unix timestamps. Instrument history inferred from a later snapshot is flagged by `dim_symbol.spec_history_inferred`. The January–June study lacks independently verified historical tick and lot sizes for all five symbols.

## Benchmark

[Measured times](../reports/audit/benchmark.csv) are medians of three runs on the same trade population. [Storage figures](../reports/audit/storage.csv) compare the trade Parquet directory and indexed SQLite file. The benchmark projects the columns needed for each engine and excludes the row-store build from query timings.

| Workload | DuckDB / Parquet | Indexed SQLite |
|---|---:|---:|
| Totals by symbol | 2.133 s | 729.204 s |
| Hourly volume-weighted average price by symbol | 5.018 s | 1,176.032 s |
| One symbol on one day | 1.304 s | 0.086 s |
| Ten busiest minutes by volume | 3.918 s | 374.340 s |
| Disk use | 16.16 GB | 48.47 GB |

The indexed lookup favored SQLite. The broader scans favored the columnar layout. Timings depend on machine, caching, index design and workload. The two physical schemas differ, so these measurements cannot isolate the database engine alone.

The optional `.\.venv\Scripts\python.exe run_pipeline.py benchmark` rebuilds the row-store baseline. It can take considerable time. Without `QL_PG_DSN` it uses SQLite. An external PostgreSQL configuration is supported but was not tested in the reported comparison. Keep connection details outside Git.

## Tests

For an immediate check with no packages installed, run `python reports/verify.py` from the root. It checks source hashes, ingestion totals, candle differences, the weekly timing resamples and weekly model summaries. It cannot verify the contents of the private database or checkpoints.

To run the development checks on Windows, use the Python 3.14 environment above. These commands use test fixtures and the small published reports. They never launch the Binance downloader or train the historical models.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -c requirements/py314.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
$env:OMP_NUM_THREADS = "1"
$env:OPENBLAS_NUM_THREADS = "1"
$env:MKL_NUM_THREADS = "1"
.\.venv\Scripts\python.exe -m coverage run -m pytest -q tests
.\.venv\Scripts\python.exe -m coverage report
.\.venv\Scripts\python.exe -m coverage html
```

Open `htmlcov/index.html` to inspect statement coverage. The report covers Python code in the CLI, research modules, dashboard, verifier and notebook packager. The SQL tests check query results, while the coverage percentage measures Python statements only. Two neural tests skip when PyTorch is absent.

The [GitHub Actions workflow](../.github/workflows/checks.yml) runs the verifier on Linux and the development checks on Windows for pushes and pull requests. The Windows job saves HTML and XML coverage reports for 14 days. A manual run can also enable CPU neural tests on synthetic inputs. It needs no GPU, API keys or Drive connection.

### Preserving the research baseline

The [manifest](../reports/early-warning/inputs/manifest.json) records the exact bytes of `quantlake/early_warning/*.py` and `sql/early_warning_panel.sql`. Git uses LF line endings for these files on every platform. Ruff checks the Python modules for errors but leaves their formatting and import order intact. If you change the experiment, preserve the old code and results together in a versioned revision and associate new results with their own run manifest. Changing a hash alone would invalidate the research record.

## Why the study files are separate

The repository carries code and small reports. The [Git ignore rules](../.gitignore) exclude raw archives, Parquet trade partitions, local databases, generated Colab bundles, virtual environments, private working copies and full model runs. To restore the historical dashboard without rebuilding it, back up `data-binance/` and `runs/early-warning/` separately. Restore both directories beside the README and use the [reopening commands](#reopen-an-existing-warehouse). Keep the backup until you have tested the restored dashboard.
