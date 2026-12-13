"""Fit comparable variance forecasts for one coin at a time."""

import hashlib
import io

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.linear_model import LinearRegression

from .temporal import TemporalNet


def scaling(x, train, axes):
    mean = x[train].mean(axis=axes, keepdims=True)
    sd = np.maximum(x[train].std(axis=axes, keepdims=True), 1e-7)
    return mean, sd


def standardized(x, mean, sd):
    return ((x - mean) / sd).clip(-12, 12).astype("float32")


def replay_checkpoint(blob, raw_sequence, log_variance_history):
    """Reproduce a saved TCN variance forecast using only its past inputs."""
    with np.load(io.BytesIO(blob), allow_pickle=False) as ck:
        channels = int(ck["channels"])
        inputs = standardized(raw_sequence[:, :, :channels], ck["x_mean"], ck["x_sd"])
        context = standardized(log_variance_history, ck["ctx_mean"], ck["ctx_sd"])
        net = TemporalNet(channels, context.shape[1])
        net.params = [ck[f"weight_{i}"] for i in range(6)]
        scores = net.predict(inputs, context)
        return ck["calibration"] * np.exp(
            np.clip(ck["target_mean"] + ck["target_sd"] * scores, -35, 10)
        ).astype("float64")


def fit_symbol(db, symbol):
    frame = db.execute(
        """SELECT c.*,h.minute_returns,h.minute_pressure,h.minute_activity
        FROM forecast_cohort c JOIN fact_market_hour h USING(symbol,hr)
        WHERE symbol=? AND split<>'boundary' ORDER BY hr""",
        [symbol],
    ).fetchdf()
    train, val, test = [
        (frame.split == name).to_numpy() for name in ("train", "validation", "test")
    ]
    if train.sum() < 72 or val.sum() < 24 or test.sum() < 24:
        return None
    returns = np.stack(frame.minute_returns).astype("float32")
    x = np.stack(
        [
            returns,
            np.abs(returns),
            np.stack(frame.minute_activity),
            np.stack(frame.minute_pressure),
        ],
        axis=2,
    )
    x_mean, x_sd = scaling(x, train, (0, 1))
    x = standardized(x, x_mean, x_sd)
    raw_ctx = np.log(frame[["rv", "rv4", "rv24"]].to_numpy())
    ctx_mean, ctx_sd = scaling(raw_ctx, train, (0,))
    ctx = standardized(raw_ctx, ctx_mean, ctx_sd)
    actual = frame.actual.to_numpy()
    log_target = np.log(actual)
    mu, sd = log_target[train].mean(), max(log_target[train].std(), 1e-6)
    y = ((log_target - mu) / sd).astype("float32")
    predictions = {"Last hour": (frame.rv.to_numpy(), 0)}
    linear = LinearRegression().fit(ctx[train], y[train])
    tree_features = np.column_stack((ctx, x.reshape(len(x), -1)))
    tree = LGBMRegressor(
        n_estimators=70,
        num_leaves=9,
        min_child_samples=40,
        learning_rate=0.05,
        n_jobs=1,
        random_state=42,
        verbosity=-1,
        deterministic=True,
        force_col_wise=True,
    )
    tree.fit(tree_features[train], y[train])

    def variance(scores):
        return np.exp(np.clip(mu + sd * scores, -35, 10)).astype("float64")

    predictions["HAR-style regression"] = variance(linear.predict(ctx)), 0
    predictions["LightGBM"] = (
        variance(tree.predict(pd.DataFrame(tree_features, columns=tree.feature_name_))),
        0,
    )
    for name, channels in (("TCN price", 2), ("TCN price + activity", 4)):
        inputs = np.ascontiguousarray(x[:, :, :channels])
        net = TemporalNet(channels, ctx.shape[1])
        epoch = net.fit(inputs, ctx, y, train, val)
        predictions[name] = variance(net.predict(inputs, ctx)), epoch
        calibration = np.mean(actual[train] / predictions[name][0][train])
        archive = io.BytesIO()
        np.savez_compressed(
            archive,
            channels=channels,
            x_mean=x_mean[:, :, :channels],
            x_sd=x_sd[:, :, :channels],
            ctx_mean=ctx_mean,
            ctx_sd=ctx_sd,
            target_mean=mu,
            target_sd=sd,
            calibration=calibration,
            **{f"weight_{i}": p for i, p in enumerate(net.params)},
        )
        payload = archive.getvalue()
        db.execute(
            "INSERT INTO neural_checkpoints VALUES (?,?,?,?,?,?,?)",
            [
                symbol,
                name,
                epoch,
                int(train.sum()),
                sum(p.size for p in net.params),
                hashlib.sha256(payload).hexdigest(),
                payload,
            ],
        )
    rows = []
    for name, (pred, epoch) in predictions.items():
        # Fit once on training residuals to convert a log-scale forecast to variance units.
        if name != "Last hour":
            pred = pred * np.mean(actual[train] / pred[train])
        use = val | test
        out = frame.loc[
            use, ["symbol", "hr", "decision_ts", "target_start", "target_end", "split", "actual"]
        ].copy()
        out["model"], out["prediction"], out["epoch"] = name, pred[use], epoch
        rows.append(out)
    return pd.concat(rows, ignore_index=True)
