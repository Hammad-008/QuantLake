"""Make a small dashboard handoff from an already completed research run."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import duckdb

SUMMARY_FILES = (
    "inputs/manifest.json",
    "summary/COMPLETE",
    "summary/metrics.csv",
    "summary/reliability.csv",
    "summary/paired_comparisons.csv",
    "summary/rule_stability.csv",
)
EXAMPLES = "summary/alert_examples.csv"


def alert_examples(parquet, trial=None):
    conditions = ""
    params = [str(parquet)]
    if trial is not None:
        conditions = "AND symbol=? AND fold=? AND variant=? AND seed=?"
        params.extend(trial)
    with duckdb.connect(config={"threads": 1}) as db:
        return db.execute(
            f"""WITH cases AS (
            SELECT symbol,fold,variant,seed,decision_ts,target_start,target_end,probability,actual_variance,
                   CASE WHEN alert AND event=1 THEN 'Correct warning'
                        WHEN alert THEN 'False alarm' ELSE 'Missed event' END AS outcome
            FROM read_parquet(?) WHERE (alert OR event=1) {conditions}
        )
        SELECT * FROM cases QUALIFY row_number() OVER (
            PARTITION BY symbol,fold,variant,seed,outcome ORDER BY decision_ts)<=2
        ORDER BY symbol,fold,variant,seed,decision_ts""",
            params,
        ).fetchdf()


def export_dashboard(run):
    run = Path(run)
    if not (run / "summary/COMPLETE").is_file():
        raise ValueError("Select a completed study directory containing summary/COMPLETE.")
    output = run.parent / f"QuantLake_dashboard_{run.name}.zip"
    cases = alert_examples(run / "summary/predictions.parquet")
    with TemporaryDirectory(dir=run.parent) as temp:
        staged = Path(temp) / output.name
        with ZipFile(staged, "w", compression=ZIP_DEFLATED) as archive:
            for name in SUMMARY_FILES:
                archive.write(run / name, name)
            archive.writestr(EXAMPLES, cases.to_csv(index=False))
        staged.replace(output)
    return output
