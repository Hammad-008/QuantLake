"""Regimes, bitemporal feature store, anomaly detection, purged walk-forward models, leakage experiment."""

import json
import warnings

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.cluster import KMeans
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import r2_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .config import Cfg

warnings.filterwarnings("ignore", message=".*ConstantInputWarning.*")
warnings.filterwarnings("ignore", category=UserWarning)

try:
    import lightgbm as lgb

    def GBC(seed):
        return lgb.LGBMClassifier(
            n_estimators=150,
            learning_rate=0.05,
            num_leaves=15,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.8,
            min_child_samples=100,
            random_state=seed,
            verbose=-1,
        )

    def GBR(seed):
        return lgb.LGBMRegressor(
            n_estimators=150,
            learning_rate=0.05,
            num_leaves=15,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.8,
            min_child_samples=20,
            random_state=seed,
            verbose=-1,
        )
except ImportError:  # fallback keeps the pipeline runnable
    from sklearn.ensemble import HistGradientBoostingClassifier as _C
    from sklearn.ensemble import HistGradientBoostingRegressor as _R

    def GBC(seed):
        return _C(max_iter=150, learning_rate=0.05, random_state=seed)

    def GBR(seed):
        return _R(max_iter=150, learning_rate=0.05, random_state=seed)


FEATS = [
    "ret_1",
    "ret_5",
    "ret_15",
    "vol_15",
    "ofi_1",
    "ofi_5",
    "ofi_15",
    "log_vol",
    "trades_5",
    "spread_15",
    "funding_rate",
]


# ------------------------------------------------------------------ regimes (descriptive, fitted ex post)
def regimes(con, cfg: Cfg):
    df = (
        con.execute("""select symbol, symbol_key, bar_ts,
        sqrt(sum(ret_1m*ret_1m) over w) rv15, ln(1+avg(quote_volume) over w) lv15, coalesce(avg(spread_proxy) over w,0) sp15
        from v_bar window w as (partition by symbol order by bar_ts rows between 14 preceding and current row)
        qualify row_number() over (partition by symbol order by bar_ts) > 15""")
        .df()
        .dropna()
    )
    z = (
        pd.DataFrame({"a": np.log(df.rv15 + 1e-9), "b": df.lv15, "c": df.sp15})
        .groupby(df.symbol)
        .transform(lambda s: (s - s.mean()) / (s.std() + 1e-12))
    )
    km = KMeans(3, n_init=10, random_state=cfg.seed).fit(z)
    order = pd.Series(df.rv15.groupby(km.labels_).mean()).sort_values().index.tolist()
    rk = {c: i + 1 for i, c in enumerate(order)}
    df["regime_key"] = [rk[c] for c in km.labels_]
    names = {1: "calm", 2: "active", 3: "stressed"}
    th = df.groupby("regime_key")[["rv15", "lv15"]].mean().round(6).to_dict("index")
    con.execute("delete from dim_liquidity_regime where regime_key > 0")
    for k in (1, 2, 3):
        con.execute(
            "insert into dim_liquidity_regime values (?,?,?)",
            [
                k,
                names[k],
                json.dumps({"mean_rv15": th[k]["rv15"], "mean_log_quote_vol15": th[k]["lv15"]}),
            ],
        )
    con.register("rg", df[["symbol_key", "bar_ts", "regime_key"]])
    con.execute("update fact_bar_1m set regime_key = 0")
    con.execute(
        "update fact_bar_1m set regime_key = rg.regime_key from rg where fact_bar_1m.symbol_key = rg.symbol_key and fact_bar_1m.event_ts = rg.bar_ts"
    )
    con.unregister("rg")


# ------------------------------------------------------------------ bitemporal feature store
def build_features(con, cfg: Cfg):
    sql = (cfg.sql_dir / "feature_core.sql").read_text(encoding="utf-8")
    con.execute(sql, {"feature_lag_s": cfg.feature_lag_s})
    con.execute((cfg.sql_dir / "feature_store.sql").read_text(encoding="utf-8"))


def dataset(con, cfg: Cfg, pipeline: str):
    """PIT: features at decision time (bar close + lag); label = return from close of bar i+d to close of bar i+d+h
    (d = execution delay). NAIVE: features stamped with event time; label = return over bars i..i+h-1 measured from bar i's open."""
    h, d = cfg.horizon, cfg.exec_delay
    if pipeline == "pit":
        lab = f"ln(lead(close,{d + h}) over w / lead(close,{d}) over w) y, lead(available_at,{d}) over w label_start, lead(available_at,{d + h}) over w label_end"
        fs = 1
    else:
        lab = f"ln(lead(close,{h - 1}) over w / open) y, bar_ts label_start, lead(available_at,{h - 1}) over w label_end"
        fs = 0
    q = f"""with lab as (select symbol, bar_ts, {lab} from v_bar window w as (partition by symbol order by bar_ts))
    select d.symbol, f.symbol_key, f.date_key, f.time_key, f.regime_key, f.batch_key, f.feature_set_key, f.event_ts,
           f.available_at decision_ts, lab.label_start, lab.label_end, lab.y, {", ".join("f." + c for c in FEATS)}
    from fact_feature_1m f join dim_symbol d using (symbol_key) join lab on lab.symbol = d.symbol and lab.bar_ts = f.event_ts
    where f.feature_set_key = {fs} and lab.y is not null order by d.symbol, f.event_ts"""
    return con.execute(q).df().dropna(subset=FEATS)


def purged_walk_forward(ts, n_splits, gap, init_frac=0.4, min_train=100):
    """Expanding-window walk-forward. Train rows must end `gap` (label span + embargo) before the validation block starts."""
    ts = pd.DatetimeIndex(ts)
    n = len(ts)
    cuts = np.linspace(int(n * init_frac), n, n_splits + 1).astype(int)
    out = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        tr = np.where(ts <= ts[a] - gap)[0]
        if len(tr) >= min_train and b > a:
            out.append((tr, np.arange(a, b)))
    return out


def _models_dim(cfg):
    spec = [
        ("logreg", "direction_ret", "pit"),
        ("lgbm", "direction_ret", "pit"),
        ("logreg", "direction_ret", "naive"),
        ("lgbm", "direction_ret", "naive"),
        ("har_rv", "log_rv_1h", "pit"),
        ("lgbm", "log_rv_1h", "pit"),
    ]
    win = f"expanding walk-forward, {cfg.n_splits} folds, purge={cfg.horizon + cfg.exec_delay + 1}min, embargo={cfg.embargo}min"
    hp = {
        "logreg": {"C": 1.0},
        "lgbm": {"n_estimators": 150, "lr": 0.05, "leaves": 15, "seed": cfg.seed},
        "har_rv": {"lags": "1h,4h,24h"},
    }
    rows = [
        (i + 1, f"{a}_{t}_{p}", a, t, p, json.dumps(hp[a]), win) for i, (a, t, p) in enumerate(spec)
    ]
    return rows


def run_models(con, cfg: Cfg):
    rows = _models_dim(cfg)
    mk = {(r[2], r[3], r[4]): r[0] for r in rows}
    con.execute("delete from dim_model")
    con.executemany("insert into dim_model values (?,?,?,?,?,?,?)", rows)
    preds, folds = [], []
    gap = pd.Timedelta(minutes=cfg.horizon + cfg.exec_delay + 1 + cfg.embargo)
    # Both runs use expanding folds. Their feature timestamps and return windows differ.
    for pipe in ("pit", "naive"):
        ds = dataset(con, cfg, pipe)
        ds = ds[ds.y != 0]
        for sym, g in ds.groupby("symbol"):
            g = g.sort_values("event_ts").reset_index(drop=True)
            X, y, yb = g[FEATS].values, g.y.values, (g.y.values > 0).astype(int)
            for algo in ("logreg", "lgbm"):
                mkey = mk[(algo, "direction_ret", pipe)]
                for f, (tr, va) in enumerate(purged_walk_forward(g.event_ts, cfg.n_splits, gap)):
                    if len(set(yb[tr])) < 2 or len(set(yb[va])) < 2:
                        continue
                    m = (
                        make_pipeline(StandardScaler(), LogisticRegression(max_iter=300))
                        if algo == "logreg"
                        else GBC(cfg.seed)
                    )
                    m.fit(X[tr], yb[tr])
                    p = m.predict_proba(X[va])[:, 1]
                    v = g.iloc[va]
                    folds.append(
                        dict(
                            model_key=mkey,
                            feature_set_key=int(v.feature_set_key.iloc[0]),
                            symbol_key=int(v.symbol_key.iloc[0]),
                            date_key=int(v.date_key.iloc[0]),
                            fold=f,
                            val_start=v.event_ts.iloc[0],
                            val_end=v.event_ts.iloc[-1],
                            n_train=len(tr),
                            n_val=len(va),
                            accuracy=float(((p > 0.5) == yb[va]).mean()),
                            auc=float(roc_auc_score(yb[va], p)),
                            ic=float(spearmanr(p, y[va])[0]),
                            r2=np.nan,
                            batch_key=int(v.batch_key.iloc[0]),
                        )
                    )
                    preds.append(
                        pd.DataFrame(
                            dict(
                                symbol_key=v.symbol_key.values,
                                date_key=v.date_key.values,
                                time_key=v.time_key.values,
                                market_key=1,
                                regime_key=v.regime_key.values,
                                feature_set_key=v.feature_set_key.values,
                                model_key=mkey,
                                batch_key=v.batch_key.values,
                                event_ts=v.event_ts.values,
                                y_pred=p,
                                y_true=y[va],
                            )
                        )
                    )
    # ---- hourly volatility: HAR-RV baseline vs gradient boosting
    rv = con.execute("select * from v_rv_hourly order by symbol, hr").df()
    for sym, g in rv.groupby("symbol"):
        g = g.sort_values("hr").reset_index(drop=True)
        log_rv = np.log(g.rv + 1e-12)
        d = pd.DataFrame(
            {
                "har_d": log_rv,
                "har_w": np.log(g.rv.rolling(4).mean() + 1e-12),
                "har_m": np.log(g.rv.rolling(24).mean() + 1e-12),
                "lvol": np.log1p(g.volume),
                "spr": g.avg_spread.fillna(0),
                "aofi": g.abs_ofi,
                "hs": np.sin(2 * np.pi * g.hr.dt.hour / 24),
                "hc": np.cos(2 * np.pi * g.hr.dt.hour / 24),
            }
        )
        d["y"] = log_rv.shift(-1)
        d["hr"] = g.hr
        d["sk"] = g.symbol_key
        d["bk"] = g.batch_key
        d["rk"] = g.regime_key
        d = d.dropna().reset_index(drop=True)
        for algo, cols in (
            ("har_rv", ["har_d", "har_w", "har_m"]),
            ("lgbm", ["har_d", "har_w", "har_m", "lvol", "spr", "aofi", "hs", "hc"]),
        ):
            mkey = mk[(algo, "log_rv_1h", "pit")]
            for f, (tr, va) in enumerate(
                purged_walk_forward(
                    d.hr, cfg.n_splits, pd.Timedelta(hours=2), init_frac=0.4, min_train=30
                )
            ):
                if len(tr) < 30:
                    continue
                m = LinearRegression() if algo == "har_rv" else GBR(cfg.seed)
                m.fit(d.loc[tr, cols], d.y[tr])
                p = m.predict(d.loc[va, cols])
                v = d.iloc[va]
                ts0 = v.hr.iloc[0]
                folds.append(
                    dict(
                        model_key=mkey,
                        feature_set_key=1,
                        symbol_key=int(v.sk.iloc[0]),
                        date_key=int(ts0.strftime("%Y%m%d")),
                        fold=f,
                        val_start=ts0,
                        val_end=v.hr.iloc[-1],
                        n_train=len(tr),
                        n_val=len(va),
                        accuracy=np.nan,
                        auc=np.nan,
                        ic=float(spearmanr(p, v.y)[0]),
                        r2=float(r2_score(v.y, p)),
                        batch_key=int(v.bk.iloc[0]),
                    )
                )
                preds.append(
                    pd.DataFrame(
                        dict(
                            symbol_key=v.sk.values,
                            date_key=v.hr.dt.strftime("%Y%m%d").astype(int).values,
                            time_key=(v.hr.dt.hour * 60).values,
                            market_key=1,
                            regime_key=v.rk.values,
                            feature_set_key=1,
                            model_key=mkey,
                            batch_key=v.bk.values,
                            event_ts=v.hr.values,
                            y_pred=p,
                            y_true=v.y.values,
                        )
                    )
                )
    con.register("fo", pd.DataFrame(folds))
    con.execute("create or replace table fact_model_fold as select * from fo")
    con.unregister("fo")
    P = pd.concat(preds, ignore_index=True)
    con.register("pr", P)
    con.execute("create or replace table fact_prediction as select * from pr")
    con.unregister("pr")


# ------------------------------------------------------------------ anomalies
def _rz(x, win=60):
    med = x.shift(1).rolling(win, min_periods=30).median()
    mad = (x.shift(1) - med).abs().rolling(win, min_periods=30).median()
    return (x - med) / (1.4826 * mad + 1e-9)


def anomalies(con, cfg: Cfg, z_thr=8.0, contamination=0.001):
    df = con.execute("""select symbol, symbol_key, date_key, time_key, batch_key, bar_ts, volume, ret_1m, spread_proxy, trade_count
                        from v_bar where not is_empty order by symbol, bar_ts""").df()
    out = []
    for sym, g in df.groupby("symbol"):
        g = g.reset_index(drop=True)
        g["z_vol"] = _rz(np.log1p(g.volume))
        g["z_ret"] = _rz(g.ret_1m.abs())
        g = g.dropna(subset=["z_vol", "z_ret"]).reset_index(drop=True)
        if len(g) < 200:
            continue
        X = np.c_[g.z_vol, g.z_ret, g.spread_proxy.fillna(0), np.log1p(g.trade_count)]
        iso = IsolationForest(
            n_estimators=200, contamination=contamination, random_state=cfg.seed
        ).fit(X)
        g["iso"] = -iso.score_samples(X)
        g["f_iso"] = iso.predict(X) == -1
        g["f_z"] = (g.z_vol > z_thr) | (g.z_ret > z_thr)
        g = g[g.f_iso | g.f_z].copy()
        if g.empty:
            continue
        g["grp"] = (g.bar_ts.diff() > pd.Timedelta(minutes=5)).cumsum()
        for _, e in g.groupby("grp"):
            meth = (
                "both"
                if e.f_iso.any() and e.f_z.any()
                else ("iforest" if e.f_iso.any() else "robust_z")
            )
            out.append(
                dict(
                    symbol_key=int(e.symbol_key.iloc[0]),
                    date_key=int(e.date_key.iloc[0]),
                    time_key=int(e.time_key.iloc[0]),
                    market_key=1,
                    batch_key=int(e.batch_key.iloc[0]),
                    start_ts=e.bar_ts.iloc[0],
                    end_ts=e.bar_ts.iloc[-1],
                    duration_min=int(
                        (e.bar_ts.iloc[-1] - e.bar_ts.iloc[0]).total_seconds() // 60 + 1
                    ),
                    severity=float(max(e.z_vol.max(), e.z_ret.max())),
                    iso_score=float(e.iso.max()),
                    method=meth,
                    peak_volume=float(e.volume.max()),
                )
            )
    res = pd.DataFrame(
        out,
        columns=[
            "symbol_key",
            "date_key",
            "time_key",
            "market_key",
            "batch_key",
            "start_ts",
            "end_ts",
            "duration_min",
            "severity",
            "iso_score",
            "method",
            "peak_volume",
        ],
    )
    con.register("an", res)
    con.execute("create or replace table fact_anomaly_event as select * from an")
    con.unregister("an")


def run(con, cfg: Cfg):
    regimes(con, cfg)
    con.execute((cfg.sql_dir / "views.sql").read_text())  # refresh views that expose regime labels
    build_features(con, cfg)
    anomalies(con, cfg)
    run_models(con, cfg)
    con.execute((cfg.sql_dir / "views_ml.sql").read_text())
