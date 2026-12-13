"""Synthetic data generator that writes files in the SAME format as data.binance.vision, with injected defects
(duplicates across files, bad ticks, non-positive qty, trade-id gaps, microsecond timestamps, instrument change).
Used for offline development and automated tests. NOT real market data."""

import datetime as dt
import json
import zipfile

import numpy as np
import pandas as pd

from .config import Cfg
from .download import sha256

START = {"BTCUSDT": 90000.0, "ETHUSDT": 3300.0, "SOLUSDT": 190.0, "BNBUSDT": 650.0, "XRPUSDT": 2.4}
TICK = {"BTCUSDT": 0.01, "ETHUSDT": 0.01, "SOLUSDT": 0.01, "BNBUSDT": 0.01, "XRPUSDT": 0.0001}


def _zip(path, name, text):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, text)
    path.with_suffix(path.suffix + ".sha256").write_text(sha256(path))


def _day(rng, sym, day, p0, id0, tpm, defects):
    mins = 1440
    season = 1 + 0.6 * np.sin((np.arange(mins) / 1440 * 2 - 0.5) * np.pi)
    stress = np.ones(mins)
    for _ in range(rng.integers(0, 3)):
        a = rng.integers(0, mins - 180)
        stress[a : a + rng.integers(30, 180)] = 3.0
    lam = tpm * season * stress
    flow = np.zeros(mins)
    for i in range(1, mins):
        flow[i] = 0.9 * flow[i - 1] + rng.normal(0, 0.35)
    n = rng.poisson(lam)
    if rng.random() < 0.5:
        n[rng.integers(0, mins)] *= 25  # flash volume spike
    N = int(n.sum())
    m = np.repeat(np.arange(mins), n)
    t_ms = m * 60000 + rng.integers(0, 60000, N)
    order = np.argsort(t_ms, kind="stable")
    t_ms = t_ms[order]
    m = m[order]
    buy = rng.random(N) < (0.5 + 0.3 * np.tanh(flow[m]))
    qty = np.round(rng.lognormal(-3, 1, N) * 1, 5).clip(1e-5)
    sign = np.where(buy, 1.0, -1.0)
    lr = 4e-5 * np.sqrt(stress[m]) * rng.normal(size=N) + 2.5e-5 * sign * np.sqrt(qty / 0.05).clip(
        0, 4
    )
    price = p0 * np.exp(np.cumsum(lr))
    price = np.round(price / TICK[sym]) * TICK[sym]
    base = int(
        dt.datetime.combine(day, dt.time()).replace(tzinfo=dt.timezone.utc).timestamp() * 1000
    )
    ids = np.arange(id0, id0 + N)
    df = pd.DataFrame(
        {"a": ids, "p": price, "q": qty, "f": ids, "l": ids, "T": base + t_ms, "m": ~buy, "M": True}
    )
    return df, price[-1] if N else p0, id0 + N


def generate(cfg: Cfg, days=10, tpm=3.0, seed=7):
    rng = np.random.default_rng(seed)
    for k in ("aggTrades", "klines", "fundingRate", "exchange_info"):
        (cfg.raw / k).mkdir(parents=True, exist_ok=True)
    for sym in cfg.symbols:
        p, nid = START[sym], 1
        for month in cfg.months:
            y, mo = map(int, month.split("-"))
            frames = []
            for d in range(1, days + 1):
                df, p, nid = _day(rng, sym, dt.date(y, mo, d), p, nid, tpm, True)
                frames.append(df)
            full = pd.concat(frames, ignore_index=True)
            # klines from CLEAN data (what the exchange would publish)
            k = full.assign(open_time=(full["T"] // 60000) * 60000)
            g = k.groupby("open_time")
            kl = (
                pd.DataFrame(
                    {
                        "o": g["p"].first(),
                        "h": g["p"].max(),
                        "l": g["p"].min(),
                        "c": g["p"].last(),
                        "v": g["q"].sum(),
                        "ct": g["q"].size(),
                        "tb": k[~k["m"]].groupby("open_time")["q"].sum(),
                    }
                )
                .fillna(0)
                .reset_index()
            )
            kl["close_time"] = kl["open_time"] + 59999
            kl_out = pd.DataFrame(
                {
                    0: kl.open_time,
                    1: kl.o,
                    2: kl.h,
                    3: kl.l,
                    4: kl.c,
                    5: kl.v,
                    6: kl.close_time,
                    7: 0,
                    8: kl.ct,
                    9: kl.tb,
                    10: 0,
                    11: 0,
                }
            )
            _zip(
                cfg.raw / "klines" / f"{sym}-1m-{month}.zip",
                f"{sym}-1m-{month}.csv",
                kl_out.to_csv(header=False, index=False),
            )
            # daily overlap file = duplicate of day 2 (tests dedupe across files)
            day2 = full[
                (full["T"] >= int(dt.datetime(y, mo, 2, tzinfo=dt.timezone.utc).timestamp() * 1000))
                & (
                    full["T"]
                    < int(dt.datetime(y, mo, 3, tzinfo=dt.timezone.utc).timestamp() * 1000)
                )
            ]
            _zip(
                cfg.raw / "aggTrades" / f"{sym}-aggTrades-{month}-02.zip",
                f"{sym}-aggTrades-{month}-02.csv",
                day2.to_csv(header=False, index=False),
            )
            # ---- inject defects into the monthly file ----
            dirty = full.copy()
            i = rng.choice(len(dirty), 5, replace=False)
            dirty.loc[i, "p"] *= 1.5  # bad ticks
            j = rng.choice(len(dirty), 3, replace=False)
            dirty.loc[j, "q"] = 0  # non-positive qty
            dirty = dirty.drop(rng.choice(len(dirty), 20, replace=False))  # trade-id gaps
            dirty = pd.concat([dirty, dirty.sample(10, random_state=1)])  # in-file duplicates
            if sym == "XRPUSDT":
                dirty["T"] = dirty["T"] * 1000  # microseconds
            _zip(
                cfg.raw / "aggTrades" / f"{sym}-aggTrades-{month}.zip",
                f"{sym}-aggTrades-{month}.csv",
                dirty.sort_values("a").to_csv(header=False, index=False),
            )
            # funding: 3 per day, header present like the real files
            ts = pd.date_range(f"{month}-01", periods=days * 3, freq="8h", tz="UTC")
            fr = np.round(rng.normal(1e-4, 8e-5, len(ts)), 8)
            fdf = pd.DataFrame(
                {
                    "calc_time": (
                        (ts - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(milliseconds=1)
                    ),
                    "funding_interval_hours": 8,
                    "last_funding_rate": fr,
                }
            )
            _zip(
                cfg.raw / "fundingRate" / f"{sym}-fundingRate-{month}.zip",
                f"{sym}-fundingRate-{month}.csv",
                fdf.to_csv(index=False),
            )
    # two exchange-info snapshots; XRP tick size changes in the second -> real SCD2 history
    first = f"{cfg.months[0]}-01"
    for snap, xrp_tick in (
        (first, "0.00010000"),
        ((pd.Timestamp(first) + pd.Timedelta(days=5)).strftime("%Y-%m-%d"), "0.00001000"),
    ):
        syms = [
            {
                "symbol": s,
                "status": "TRADING",
                "baseAsset": s[:-4],
                "quoteAsset": "USDT",
                "filters": [
                    {
                        "filterType": "PRICE_FILTER",
                        "tickSize": xrp_tick if s == "XRPUSDT" else "0.01000000",
                    },
                    {"filterType": "LOT_SIZE", "stepSize": "0.00001000"},
                ],
            }
            for s in cfg.symbols
        ]
        (cfg.raw / "exchange_info" / f"{snap}.json").write_text(json.dumps({"symbols": syms}))
