"""Read the small, published tables from a local study or its dashboard ZIP."""

import json
import os
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from quantlake.warning_export import EXAMPLES, SUMMARY_FILES

TABLES = {
    "metrics": "fold seed variant symbol period week hours events alerts correct_alerts false_alerts missed_events base_rate average_precision brier raw_brier",
    "reliability": "fold seed variant symbol score lower upper hours mean_prediction observed_frequency",
    "paired_comparisons": "model reference paired_coin_hours weeks mean_weekly_brier_difference lower_95 upper_95",
    "rule_stability": "fold target first_coin first_event second_coin second_event direction period hours matches hits events confidence base_rate lift",
}


def load_results(read):
    if read("summary/COMPLETE").strip() != b"complete":
        raise ValueError("The study has no completed summary.")
    manifest = json.loads(read("inputs/manifest.json"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("coverage"), dict):
        raise ValueError("The study manifest is missing its source coverage.")
    result = {"manifest": manifest}
    for name, fields in TABLES.items():
        frame = pd.read_csv(
            BytesIO(read(f"summary/{name}.csv")),
            dtype={"seed": str} if "seed" in fields.split() else None,
        )
        missing = set(fields.split()).difference(frame.columns)
        if missing:
            raise ValueError(f"{name}.csv is missing {', '.join(sorted(missing))}.")
        result[name] = frame
    metrics = result["metrics"]
    if metrics[metrics.period == "full fold"].empty:
        raise ValueError("The summary contains no completed test folds.")
    if metrics.duplicated(["fold", "seed", "variant", "symbol", "period", "week"]).any():
        raise ValueError("Duplicate score rows would double-count this run.")
    counts = metrics[
        ["hours", "events", "alerts", "correct_alerts", "false_alerts", "missed_events"]
    ].apply(pd.to_numeric)
    if (
        counts.isna().any().any()
        or (counts < 0).any().any()
        or (counts.events > counts.hours).any()
        or (counts.alerts > counts.hours).any()
        or (counts.correct_alerts + counts.false_alerts != counts.alerts).any()
        or (counts.correct_alerts + counts.missed_events != counts.events).any()
    ):
        raise ValueError("The event counts and alert totals do not reconcile.")
    return result


def read_archive(data):
    with ZipFile(BytesIO(data)) as archive:
        names = archive.namelist()
        expected = (*SUMMARY_FILES, EXAMPLES) if EXAMPLES in names else SUMMARY_FILES
        for file in expected:
            if names.count(file) != 1:
                raise ValueError(f"Expected one copy of {file} in the dashboard export.")
        # Read named summaries directly. Check expanded size before allocating memory.
        if sum(archive.getinfo(f).file_size for f in expected) > 48 * 1024**2:
            raise ValueError("The dashboard summary exceeds 48 MiB.")
        result = load_results(archive.read)
        if EXAMPLES in expected:
            examples = pd.read_csv(BytesIO(archive.read(EXAMPLES)), dtype={"seed": str})
            required = {
                "symbol",
                "fold",
                "variant",
                "seed",
                "decision_ts",
                "target_start",
                "target_end",
                "probability",
                "actual_variance",
                "outcome",
            }
            if not required.issubset(examples):
                raise ValueError(
                    "The alert examples are missing their selection, timing or outcome fields."
                )
            result["examples"] = examples
        return result


def local_runs(root):
    if (root / "summary" / "COMPLETE").is_file():
        return [root]
    if not root.is_dir():
        return []
    return sorted(
        (p.parent.parent for p in root.glob("*/summary/COMPLETE") if p.is_file()),
        key=lambda p: (p / "summary" / "COMPLETE").stat().st_mtime,
        reverse=True,
    )


def results_folders(project):
    custom = os.environ.get("QL_WARNING_RUNS")
    if custom:
        return [Path(custom).expanduser()]
    home = Path.home()
    mirrors = [home / "Google Drive", home / "Google Drive" / "My Drive", home / "My Drive"]
    if os.name == "nt":
        drives = os.listdrives() if hasattr(os, "listdrives") else [home.anchor, "G:/"]
        mirrors.extend(Path(drive) / "My Drive" for drive in drives)
    return [
        project / "runs" / "early-warning",
        *(folder / "QuantLake" / "runs" for folder in mirrors),
    ]


def available_runs(project):
    completed = {}
    for folder in results_folders(project):
        try:
            for path in local_runs(folder):
                completed[path] = (path / "summary" / "COMPLETE").stat().st_mtime
        except OSError:
            # A disconnected mount should not hide results in another location.
            continue
    return sorted(completed, key=completed.get, reverse=True)
