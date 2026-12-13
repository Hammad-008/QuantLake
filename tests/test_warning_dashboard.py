"""Exercise the producer-to-dashboard summary handoff on a temporary, isolated study."""

from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import pytest

from dashboard.warning_results import local_runs, read_archive
from quantlake.early_warning.scoring import paired_comparisons, summarize_predictions
from quantlake.warning_export import export_dashboard


def test_completed_run_exports_scores_and_bounded_dated_examples(tmp_path):
    run = tmp_path / "experiment"
    inputs, summary = run / "inputs", run / "summary"
    inputs.mkdir(parents=True)
    summary.mkdir()
    assert local_runs(tmp_path) == []
    (inputs / "manifest.json").write_text('{"coverage":{"source_build":5}}')
    times = pd.date_range("2025-01-01", periods=9, freq="h")
    base = pd.DataFrame(
        dict(
            symbol="ETHUSDT",
            fold=1,
            seed="42",
            event=[1, 0, 1] * 3,
            alert=[True, True, False] * 3,
            probability=0.3,
            raw_probability=0.35,
            week=pd.Timestamp("2024-12-30"),
            decision_ts=times,
            target_start=times + pd.Timedelta(minutes=1),
            target_end=times + pd.Timedelta(minutes=61),
            actual_variance=0.0004,
        )
    )
    pred = pd.concat(
        [base.assign(variant=v) for v in ("gnn-all-rules", "tcn-all-rules")], ignore_index=True
    )
    pred.to_parquet(summary / "predictions.parquet", index=False)
    metrics, reliability = summarize_predictions(pred)
    metrics.to_csv(summary / "metrics.csv", index=False)
    reliability.to_csv(summary / "reliability.csv", index=False)
    paired_comparisons(pred).to_csv(summary / "paired_comparisons.csv", index=False)
    columns = "fold target first_coin first_event second_coin second_event direction period hours matches hits events confidence base_rate lift"
    pd.DataFrame(columns=columns.split()).to_csv(summary / "rule_stability.csv", index=False)
    with pytest.raises(ValueError, match="completed study"):
        export_dashboard(run)
    (summary / "COMPLETE").write_text("complete\n")
    assert local_runs(tmp_path) == [run]
    archive = export_dashboard(run)
    with ZipFile(archive) as z:
        assert not any(Path(name).suffix == ".parquet" for name in z.namelist())
    contents = read_archive(archive.read_bytes())
    assert contents["metrics"].seed.unique().tolist() == ["42"]
    examples = contents["examples"]
    assert set(examples.outcome) == {"Correct warning", "False alarm", "Missed event"}
    assert examples.groupby(["variant", "outcome"]).size().eq(2).all()
    assert pd.to_datetime(examples.decision_ts).max() == times[5]
