"""Publish an incremental hourly data mart and reproducible downstream studies."""

import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from threading import Lock

import duckdb
from threadpoolctl import threadpool_limits

from .vol_forecasts import fit_symbol


def snapshot_path(cfg):
    return cfg.wh / "insights.duckdb"


_build_lock = Lock()


def build(cfg):
    if not cfg.db.is_file():
        raise FileNotFoundError(f"Run the warehouse step first: {cfg.db}")
    # Keep one publisher across threads and CLI processes while readers use the published snapshot.
    with (
        _build_lock,
        duckdb.connect(str(cfg.wh / "insights-publisher.duckdb"), config={"threads": 1}),
    ):
        return _publish(cfg)


def _publish(cfg):
    scripts = {
        p.stem: p.read_text(encoding="utf-8") for p in (cfg.sql_dir / "insights").glob("*.sql")
    }
    digest = hashlib.sha256()
    for name, sql in sorted(scripts.items()):
        digest.update((name + sql).encode())
    for name in ("insights", "vol_forecasts", "temporal"):
        digest.update(Path(__file__).with_name(name + ".py").read_bytes())
    import lightgbm
    import numpy
    import sklearn

    versions = f"DuckDB {duckdb.__version__}, NumPy {numpy.__version__}, sklearn {sklearn.__version__}, LightGBM {lightgbm.__version__}"
    digest.update(versions.encode())
    signature = digest.hexdigest()
    target = snapshot_path(cfg)
    with tempfile.TemporaryDirectory(dir=cfg.wh, prefix="insights-build-") as folder:
        pending = Path(folder) / target.name
        if target.is_file():
            shutil.copyfile(target, pending)
        with duckdb.connect(str(pending)) as db, threadpool_limits(limits=1):
            db.execute("SET threads=1")
            db.execute("SET memory_limit='512MB'")
            db.execute("SET max_temp_directory_size='2GB'")
            escaped = str(cfg.db.resolve()).replace("'", "''")
            db.execute(f"ATTACH '{escaped}' AS src (READ_ONLY)")
            db.execute("BEGIN")
            db.execute("""CREATE TABLE IF NOT EXISTS builds(run_id BIGINT PRIMARY KEY, built_at TIMESTAMPTZ,
                 code_sha256 VARCHAR, dependencies VARCHAR, aux_sha VARCHAR, refreshed_days INTEGER)""")
            db.execute(scripts["bar_input"])
            db.execute(scripts["inventory"])
            db.execute("""CREATE OR REPLACE TABLE batch_manifest AS SELECT batch_key,source,symbol,file_name,
                checksum,checksum_verified,rows_clean FROM src.main.dim_data_batch WHERE source IN ('aggTrades','klines')""")
            # Include the two independent inputs to the cleaning experiment in refresh detection.
            aux = str(
                db.execute("""SELECT
                (SELECT bit_xor(hash(symbol,open_time,high,low,volume,batch_key)) FROM src.main.ref_kline_1m),
                (SELECT bit_xor(hash(symbol,ts,trade_id,price,qty,batch_key)) FROM src.main.quarantine_trade WHERE reason='price_outlier'),
                (SELECT bit_xor(hash(batch_key,source,symbol,file_name,checksum,checksum_verified,rows_clean)) FROM batch_manifest)""").fetchone()
            )
            old = db.execute(
                "SELECT code_sha256,aux_sha FROM builds ORDER BY run_id DESC LIMIT 1"
            ).fetchone()
            if old and old[0] != signature:
                db.execute(
                    "CREATE OR REPLACE TEMP TABLE changed AS SELECT symbol,day FROM inventory UNION SELECT symbol,day FROM load_days"
                )
                # All hours are being regenerated. Recreate the table with the current column definitions.
                db.execute("DROP TABLE IF EXISTS fact_market_hour")
            changed = db.execute("SELECT count(*) FROM changed").fetchone()[0]
            if old == (signature, aux) and changed == 0:
                print("Inputs and study code unchanged; using the existing snapshot.")
                return target
            print(f"Refreshing {changed} symbol-day partitions", flush=True)
            for name in ("hourly", "cohort", "mining", "cleaning", "portfolio"):
                db.execute(scripts[name])
            db.execute("DROP TABLE IF EXISTS fact_hour_forecast")
            db.execute("""CREATE OR REPLACE TABLE neural_checkpoints(symbol VARCHAR,model VARCHAR,
                best_epoch INTEGER,training_hours INTEGER,parameters INTEGER,sha256 VARCHAR,
                weights_and_scalers BLOB,PRIMARY KEY(symbol,model))""")
            fitted = 0
            for (symbol,) in db.execute(
                "SELECT DISTINCT symbol FROM load_days ORDER BY symbol"
            ).fetchall():
                print(f"  Forecasting {symbol}", flush=True)
                output = fit_symbol(db, symbol)
                if output is None:
                    raise ValueError(
                        f"{symbol} needs at least 72 training, 24 validation and 24 test hourly examples. The previous snapshot is preserved."
                    )
                db.register("new_predictions", output)
                if fitted == 0:
                    db.execute("CREATE TABLE fact_hour_forecast AS SELECT * FROM new_predictions")
                else:
                    db.execute(
                        "INSERT INTO fact_hour_forecast BY NAME SELECT * FROM new_predictions"
                    )
                db.unregister("new_predictions")
                fitted += 1
            if not fitted:
                raise ValueError("No complete symbol history to study.")
            db.execute("CREATE UNIQUE INDEX forecast_grain ON fact_hour_forecast(symbol,hr,model)")
            db.execute(scripts["scorecards"])
            db.execute(scripts["report_versions"])
            observed, materialized = db.execute("""SELECT (SELECT sum(minutes) FROM load_days),
                (SELECT sum(minutes) FROM fact_market_hour)""").fetchone()
            if observed != materialized:
                raise RuntimeError("Hourly facts failed source-minute reconciliation.")
            missing = db.execute("""SELECT count(*) FROM fact_market_hour f,unnest(f.trade_batches) k(batch_key)
                ANTI JOIN batch_manifest b ON b.batch_key=k.batch_key""").fetchone()[0]
            if missing:
                raise RuntimeError("Hourly facts contain an unregistered source batch.")
            bad = db.execute("""SELECT count(*) FROM fact_hour_forecast WHERE NOT isfinite(prediction)
                OR prediction<=0 OR NOT(decision_ts<=target_start AND target_start<target_end)""").fetchone()[
                0
            ]
            if bad:
                raise RuntimeError(f"{bad} invalid forecast rows")
            db.execute(
                """INSERT INTO builds SELECT coalesce(max(run_id),0)+1,now(),?,?,?,? FROM builds""",
                [signature, versions, aux, changed],
            )
            db.execute(
                "CREATE OR REPLACE TABLE study_sql(name VARCHAR PRIMARY KEY,sql_text VARCHAR)"
            )
            db.executemany("INSERT INTO study_sql VALUES (?,?)", sorted(scripts.items()))
            db.execute("COMMIT")
        os.replace(pending, target)
    print(f"Published {target}", flush=True)
    return target


REPORT = {
    "Warehouse coverage": "SELECT count(*) AS symbol_hours,count(DISTINCT symbol) AS pairs,sum(minutes) AS minute_rows,min(hr) AS first_hour,max(hr) AS last_hour FROM fact_market_hour",
    "Time split": "FROM split_dates",
    "Busiest eight-hour window selected on training": "FROM busiest_session ORDER BY symbol",
    "Mining rules chosen on training, evaluated on test": "FROM validated_rules ORDER BY symbol",
    "Forecast choice made on validation": "FROM validation_choices ORDER BY symbol",
    "All test models, equal weight per symbol": """SELECT model,sum(forecasts) forecasts,avg(qlike) mean_qlike,
        avg(volatility_mae_bps) mean_error_bps FROM forecast_scores WHERE split='test' GROUP BY model ORDER BY mean_qlike""",
    "Cleaning sensitivity in affected hours": "FROM cleaning_hours ORDER BY symbol,hr",
    "Restored candle checks": "SELECT count(*) affected_minutes,count_if(restored_matches) matched_reference FROM cleaning_minutes",
    "Portfolio on test days": """SELECT btc_stress,count(*) AS days,avg(btc_return) btc_return,
        avg(portfolio_return) portfolio_return FROM portfolio_days WHERE split='test' GROUP BY btc_stress ORDER BY btc_stress""",
}


def report(cfg):
    if not snapshot_path(cfg).exists():
        raise SystemExit("Build the snapshot with run_pipeline.py insights first.")
    with duckdb.connect(str(snapshot_path(cfg)), read_only=True) as db:
        for title, sql in REPORT.items():
            print(f"\n{title}\n{db.execute(sql).fetchdf().to_string(index=False)}")
