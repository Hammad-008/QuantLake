from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd


SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")
PANEL_SQL = Path(__file__).resolve().parents[2] / "sql" / "early_warning_panel.sql"
CONTEXT = ("log_rv", "log_rv4", "log_rv24", "log_turnover", "log_trades",
           "signed_pressure", "hour_return", "previous_log_rv", "previous_log_turnover",
           "previous_signed_pressure", "previous_hour_return")


@dataclass
class Panel:
    hours: pd.DatetimeIndex
    decisions: pd.DatetimeIndex
    starts: pd.DatetimeIndex
    ends: pd.DatetimeIndex
    actual: np.ndarray
    minute: np.ndarray             # hour, coin, channel, minute
    context: np.ndarray            # hour, coin, named context measure
    default_test: pd.Timestamp
    coverage: dict


def load_panel(snapshot):
    with duckdb.connect(str(snapshot), read_only=True, config={"threads": 1}) as db:
        calendar = db.execute("SELECT first_day,end_day,test_start FROM split_dates").fetchone()
        build = db.execute("SELECT max(run_id) FROM builds").fetchone()[0]
        df = db.execute(PANEL_SQL.read_text(encoding="utf-8"), {"symbols": list(SYMBOLS)}).fetchdf()
    if df.empty or df.duplicated(["hr","symbol"]).any():
        raise ValueError("Expected unique, nonempty symbol-hours in the published forecast cohort.")
    eligible = df.groupby("hr").agg(coins=("symbol","nunique"), latest=("decision_ts","max"),
                                    first_target=("target_start","min"), starts=("target_start","nunique"),
                                    ends=("target_end","nunique"))
    common = eligible[(eligible.coins==len(SYMBOLS)) & (eligible.latest<=eligible.first_target)
                      & (eligible.starts==1) & (eligible.ends==1)]
    if common.empty:
        raise ValueError("No synchronized hours have valid inputs and targets for all five coins.")
    hours = pd.DatetimeIndex(common.index)
    order = pd.MultiIndex.from_product([hours,SYMBOLS], names=["hr","symbol"])
    rows = df.set_index(["hr","symbol"]).loc[order]
    shape = (len(hours),len(SYMBOLS))

    def numeric(name):
        return rows[name].to_numpy(dtype=np.float64).reshape(shape)

    def sequence(name):
        return np.stack(rows[name]).astype("float32").reshape(*shape,60)

    returns, activity, pressure = [sequence(k) for k in ("minute_returns","minute_activity","minute_pressure")]
    minute = np.stack((returns,abs(returns),activity,pressure),axis=2)
    context = np.stack((np.log(numeric("rv")),np.log(numeric("rv4")),np.log(numeric("rv24")),
                        np.log1p(numeric("turnover")),np.log1p(numeric("trades")),
                        pressure.mean(axis=-1),numeric("hour_return"),
                        np.log(np.maximum(numeric("previous_rv"),1e-18)),np.log1p(numeric("previous_turnover")),
                        numeric("previous_pressure"),numeric("previous_return")),axis=-1).astype("float32")
    actual = numeric("actual")
    if not all(np.isfinite(a).all() for a in (actual,minute,context)) or (actual<=0).any():
        raise ValueError("Nonfinite features or nonpositive variance in the eligible panel.")
    coverage = {"source_build": int(build), "calendar_hours": (calendar[1]-calendar[0]).days*24,
                "eligible_before_alignment": {s:int((df.symbol==s).sum()) for s in SYMBOLS},
                "paired_hours": len(hours)}
    target_ends = rows["target_end"].to_numpy().reshape(shape)[:,0]
    return Panel(hours,pd.DatetimeIndex(common.latest),pd.DatetimeIndex(common.first_target),
                 pd.DatetimeIndex(target_ends),actual,minute,context,pd.Timestamp(calendar[2]),coverage)


def make_folds(panel, count, test_start=None):
    """Expanding training, then 14 days for stopping, 14 for calibration, then disjoint tests."""
    first = pd.Timestamp(test_start) if test_start else panel.default_test
    if first.tzinfo is not None or first != first.normalize():
        raise ValueError("Use a UTC calendar date for test_start (YYYY-MM-DD).")
    end = panel.ends.max().ceil("D")
    if count < 1 or first >= end:
        raise ValueError("The requested folds need test dates inside the snapshot.")
    # Interior cuts start on Mondays, so a weekly alert budget never resets midweek.
    mondays = pd.date_range(first+pd.Timedelta(days=1),end-pd.Timedelta(days=1),freq="W-MON")
    if count>1 and len(mondays)<count-1:
        raise ValueError("Too few complete weeks for this number of test folds.")
    cuts = [first]
    for i in range(1,count):
        ideal = first+(end-first)*i/count
        available = mondays[mondays>cuts[-1]]
        remaining = count-i-1
        choices = available[:len(available)-remaining]
        cuts.append(min(choices,key=lambda date: abs(date-ideal)))
    for lo,hi in zip(cuts,cuts[1:]+[end]):
        calibration = lo-pd.Timedelta(days=14)
        tuning = calibration-pd.Timedelta(days=14)
        def between(a,b):
            return np.flatnonzero((panel.decisions>=a) & (panel.ends<=b))
        indices = dict(train=np.flatnonzero(panel.ends<=tuning), tune=between(tuning,calibration),
                       calibrate=between(calibration,lo),test=between(lo,hi))
        for name,index in indices.items():
            if len(index)<(168 if name=="train" else 24):
                raise ValueError(f"Too few eligible {name} hours before {hi.date()}: {len(index)}")
        yield indices


def standardize(values, train, axes):
    mean = values[train].mean(axis=axes,keepdims=True,dtype=np.float64).astype("float32")
    scale = values[train].std(axis=axes,keepdims=True,dtype=np.float64).clip(1e-7).astype("float32")
    return np.clip((values-mean)/scale,-12,12), mean, scale
