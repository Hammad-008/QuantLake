"""Recalculate the portfolio figures from the published summaries with Python alone."""

import csv
import json
from collections import defaultdict
from datetime import date
from hashlib import md5, sha256
from math import isclose
from pathlib import Path
from statistics import fmean, quantiles

HERE = Path(__file__).resolve().parent


def rows(relative):
    with (HERE / relative).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_sources():
    """Verify the code fingerprints only. The original DuckDB snapshot stays local."""
    study = HERE / "early-warning"
    require((study / "summary/COMPLETE").is_file(), "Missing study completion marker")
    manifest = json.loads((study / "inputs/manifest.json").read_text(encoding="utf-8"))
    root = HERE.parent
    sources = [
        *(root / "quantlake/early_warning").glob("*.py"),
        root / "sql/early_warning_panel.sql",
    ]
    expected = manifest["source_sha256"]
    require({p.name for p in sources} == set(expected), "Study source list differs from manifest")
    for path in sources:
        digest = sha256(path.read_bytes()).hexdigest()
        require(digest == expected[path.name], f"Source hash mismatch for {path.name}")
    print(f"Source integrity: {len(sources)} files match the archived study manifest")


def audit():
    batches = rows("audit/ingestion.csv")
    trades = next(r for r in batches if r["source"] == "aggTrades")
    for r in batches:
        require(int(r["input_rows"]) == int(r["accepted"]) + int(r["rejected"]), r["source"])
        require(r["verified"] == r["batches"], "Unverified batch")
    counts = {r["status"]: int(r["symbol_minutes"]) for r in rows("audit/candle-counts.csv")}
    differences = rows("audit/candle-differences.csv")
    require(counts["price difference"] == len(differences), "Candle count mismatch")
    excluded = sum(int(r["outlier_trades"]) for r in differences)
    require(excluded == int(trades["rejected"]), "Outlier totals differ from rejection count")
    print(
        f"Aggregate trades: {int(trades['input_rows']):,} read, {int(trades['accepted']):,} accepted"
    )
    print(
        f"Candles: {counts['match']:,} matches in {sum(counts.values()):,} comparisons, "
        f"{len(differences)} differences involving {excluded:,} rows"
    )


def timing():
    """Mirror the ISO-week resampling in sql/research/evaluation.sql."""
    days = rows("audit/timing-days.csv")
    (result,) = rows("audit/timing-result.csv")
    weeks = defaultdict(list)
    for row in days:
        delta = float(row["overlap_auc"]) - float(row["usable_auc"])
        require(isclose(delta, float(row["paired_delta"]), abs_tol=1e-12), row["day"])
        weeks[date.fromisoformat(row["day"]).isocalendar()[:2]].append(delta)
    blocks = [(sum(weeks[k]), len(weeks[k])) for k in sorted(weeks)]
    n = len(blocks)
    require(
        len(days) == int(result["paired_days"]) and n == int(result["weeks"]), "Calendar mismatch"
    )
    estimates = []
    for rep in range(int(result["bootstrap_replicates"])):
        total, size = 0.0, 0
        for draw in range(n):
            # Match DuckDB md5_number_lower. The hash only indexes deterministic resamples.
            key = f"quantlake-v1/{rep}/{draw}".encode()
            index = int.from_bytes(md5(key, usedforsecurity=False).digest()[-8:], "little") % n
            value, count = blocks[index]
            total += value
            size += count
        estimates.append(total / size)
    cuts = quantiles(estimates, n=40, method="inclusive")
    known = fmean(float(row["usable_auc"]) for row in days)
    inside = fmean(float(row["overlap_auc"]) for row in days)
    for key, actual in (
        ("available_auc", known),
        ("overlap_auc", inside),
        ("auc_difference", inside - known),
        ("lower_95", cuts[0]),
        ("upper_95", cuts[-1]),
    ):
        require(isclose(actual, float(result[key]), abs_tol=1e-12), f"Timing mismatch for {key}")
    print(
        f"Five-minute AUC: {known:.3f} available, {inside:.3f} overlapping, "
        f"difference {inside - known:+.3f} (95% interval {cuts[0]:+.3f} to {cuts[-1]:+.3f})"
    )


def reconcile_weeks(fold, weeks):
    """Check each model and coin against its weekly rows without counting both twice."""
    label = f"{fold['variant']} / {fold['symbol']}"
    dates = [r["week"] for r in weeks]
    require(dates and all(dates) and len(set(dates)) == len(dates), f"Invalid weeks for {label}")
    require(all(0 <= int(r["alerts"]) <= 10 for r in weeks), f"Weekly alert limit for {label}")
    for field in ("hours", "events", "alerts", "correct_alerts", "false_alerts", "missed_events"):
        count = sum(int(r[field]) for r in weeks)
        require(count == int(fold[field]), f"Weekly {field} mismatch for {label}")
    loss = sum(int(r["hours"]) * float(r["brier"]) for r in weeks) / int(fold["hours"])
    require(
        isclose(loss, float(fold["brier"]), abs_tol=1e-12), f"Weekly Brier mismatch for {label}"
    )


def warning_models():
    """Aggregate one fold and neural seed. Weight each probability loss by coin-hours."""
    models = defaultdict(dict)
    weekly = defaultdict(list)
    for r in rows("early-warning/summary/metrics.csv"):
        if r["period"] == "week":
            weekly[r["variant"], r["symbol"], r["fold"], r["seed"]].append(r)
            continue
        require(r["period"] == "full fold", f"Unknown reporting period: {r['period']}")
        by_coin = models[r["variant"]]
        require(r["symbol"] not in by_coin, "Expected one result per variant and symbol")
        by_coin[r["symbol"]] = r
    require(len(models) == 12, "Expected 12 model variants in the published run")
    cohort = None
    ranking = []
    for name, by_coin in models.items():
        signature = {coin: (r["hours"], r["events"]) for coin, r in by_coin.items()}
        if cohort is None:
            cohort = signature
        require(len(by_coin) == 5 and cohort == signature, f"Different test counts for {name}")
        values = by_coin.values()
        for r in values:
            reconcile_weeks(r, weekly.pop((name, r["symbol"], r["fold"], r["seed"]), []))
            require(int(r["correct_alerts"]) + int(r["false_alerts"]) == int(r["alerts"]), name)
            require(int(r["correct_alerts"]) + int(r["missed_events"]) == int(r["events"]), name)
        hours, events, hits, false, missed = (
            sum(int(r[k]) for r in values)
            for k in ("hours", "events", "correct_alerts", "false_alerts", "missed_events")
        )
        loss = sum(int(r["hours"]) * float(r["brier"]) for r in values) / hours
        ranking.append((loss, name, hits, false, missed, events, hours))
    require(not weekly, "Found weekly rows with no matching model, coin, fold and seed")
    print(f"\n{ranking[0][-1]:,} coin-hours, {ranking[0][-2]} high-volatility events per variant")
    print(
        f"{'Variant':<26} {'Brier':>8} {'Hits':>6} {'False':>6} {'Missed':>7} {'Precision':>10} {'Recall':>8}"
    )
    for loss, name, hits, false, missed, events, _ in sorted(ranking):
        print(
            f"{name:<26} {loss:8.5f} {hits:6d} {false:6d} {missed:7d} "
            f"{hits / (hits + false):10.1%} {hits / events:8.1%}"
        )


if __name__ == "__main__":
    check_sources()
    audit()
    timing()
    warning_models()
