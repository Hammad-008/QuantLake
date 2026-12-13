"""Automated validation suite (Section L of the proposal). Builds a small synthetic warehouse once, then asserts."""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from quantlake import ml, queries, stage, synth, warehouse
from quantlake.config import Cfg


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    cfg = Cfg(
        root=tmp_path_factory.mktemp("ql"),
        symbols=["BTCUSDT", "ETHUSDT", "XRPUSDT"],
        months=["2025-01"],
    )
    synth.generate(cfg, days=8)
    con = stage.connect(cfg)
    stage.run(con, cfg)
    warehouse.run(con, cfg)
    ml.run(con, cfg)
    try:
        yield cfg, con
    finally:
        con.close()


def test_dashboard_navigation_on_synthetic_warehouse(env, monkeypatch):
    """Open each page in memory using the same temporary trades as the warehouse tests."""
    cfg, con = env

    # DuckDB cannot open the same file in two modes. Keep the temporary staging views
    # available to the other tests and give each dashboard query a separate cursor.
    def connect_to_fixture(database, *, read_only):
        assert read_only and Path(database) == cfg.db
        return con.cursor()

    monkeypatch.setattr(duckdb, "connect", connect_to_fixture)
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("QL_HOME", str(cfg.root))
    monkeypatch.setenv("QL_WARNING_RUNS", str(root / "reports/early-warning"))
    app = AppTest.from_file(str(root / "dashboard/app.py"), default_timeout=20).run()
    assert not app.exception and not app.error
    pages = [label.split(": ")[-1] for label in app.sidebar.radio[0].options]
    assert len(pages) == 12
    assert app.sidebar.radio[0].value == "Market Overview"
    for page in pages[1:]:
        app.sidebar.radio[0].set_value(page).run()
        assert not app.exception and not app.error, page
        assert app.sidebar.radio[0].value == page


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def test_record_counts_reconcile(env):
    cfg, con = env
    assert (
        one(con, "select count(*) from dim_data_batch where rows_raw <> rows_clean + rows_rejected")
        == 0
    )
    assert one(
        con, "select sum(rows_rejected) from dim_data_batch where source='aggTrades'"
    ) == one(con, "select count(*) from quarantine_trade")
    clean_distinct = one(
        con, "select count(*) from (select distinct symbol, trade_id from stg_trade)"
    )
    assert clean_distinct == one(
        con, "select count(*) from fact_trade"
    )  # cross-file duplicates removed


def test_integrity(env):
    cfg, con = env
    assert one(con, "select count(*) from dim_data_batch where not checksum_verified") == 0
    assert (
        one(
            con,
            "select count(*) from (select symbol_key, trade_id from fact_trade group by 1,2 having count(*)>1)",
        )
        == 0
    )
    reasons = {r[0] for r in con.execute("select distinct reason from quarantine_trade").fetchall()}
    assert {"duplicate_trade_id", "nonpositive_price_or_qty", "price_outlier"} <= reasons
    assert one(con, "select count(*) from dq_trade_gap") > 0  # documented, not hidden


def test_mixed_timestamp_precision_normalised(env):
    cfg, con = env
    assert {
        r[0] for r in con.execute("select distinct ts_precision from dq_profile").fetchall()
    } == {"ms", "us"}
    assert (
        one(
            con,
            "select count(*) from fact_trade where event_ts < '2025-01-01' or event_ts >= '2025-02-01'",
        )
        == 0
    )


def test_volume_reconciliation_and_klines(env):
    cfg, con = env
    a, b = (
        one(con, "select sum(volume) from fact_bar_1m"),
        one(con, "select sum(qty) from fact_trade"),
    )
    assert abs(a - b) / b < 1e-9
    df = con.execute("""select b.close, k.close kc, b.volume, k.volume kv from v_bar b join dim_symbol d using(symbol_key)
        join (select distinct on (symbol, open_time) * from ref_kline_1m) k on k.symbol = b.symbol and k.open_time = b.bar_ts
        where not b.is_empty""").df()
    assert len(df) > 1000
    assert (np.abs(df.close / df.kc - 1) < 1e-3).mean() > 0.98
    assert (np.abs(df.volume - df.kv) <= 1e-3 * df.kv + 1e-9).mean() > 0.97


def test_ohlc_sanity(env):
    cfg, con = env
    assert (
        one(
            con,
            "select count(*) from fact_bar_1m where low > open or low > close or high < open or high < close or low <= 0",
        )
        == 0
    )
    assert one(con, "select count(*) from fact_trade where price <= 0 or qty <= 0") == 0


def test_referential_integrity(env):
    cfg, con = env
    checks = {
        "fact_trade": ["symbol_key", "date_key", "time_key", "market_key", "batch_key"],
        "fact_bar_1m": [
            "symbol_key",
            "date_key",
            "time_key",
            "market_key",
            "regime_key",
            "batch_key",
        ],
        "fact_funding_rate": ["symbol_key", "date_key", "time_key", "market_key", "batch_key"],
        "fact_feature_1m": [
            "symbol_key",
            "date_key",
            "time_key",
            "market_key",
            "regime_key",
            "feature_set_key",
            "batch_key",
        ],
        "fact_prediction": [
            "symbol_key",
            "date_key",
            "time_key",
            "market_key",
            "regime_key",
            "feature_set_key",
            "model_key",
            "batch_key",
        ],
        "fact_model_fold": ["symbol_key", "date_key", "feature_set_key", "model_key", "batch_key"],
        "fact_anomaly_event": ["symbol_key", "date_key", "time_key", "market_key", "batch_key"],
    }
    dims = {
        "symbol_key": "dim_symbol",
        "date_key": "dim_date",
        "time_key": "dim_time_of_day",
        "market_key": "dim_market",
        "regime_key": "dim_liquidity_regime",
        "feature_set_key": "dim_feature_set",
        "model_key": "dim_model",
        "batch_key": "dim_data_batch",
    }
    for fact, cols in checks.items():
        assert one(con, f"select count(*) from {fact}") > 0, fact
        for c in cols:
            n = one(
                con,
                f"select count(*) from {fact} f left join {dims[c]} d on d.{c} = f.{c} where d.{c} is null",
            )
            assert n == 0, f"orphans {fact}.{c}"


def test_scd2(env):
    cfg, con = env
    v = con.execute(
        "select symbol, valid_from, valid_to, is_current from dim_symbol order by symbol, valid_from"
    ).df()
    for sym, g in v.groupby("symbol"):
        assert (g.valid_to.iloc[:-1].values == g.valid_from.iloc[1:].values).all(), (
            sym
        )  # no gaps, no overlaps
        assert g.is_current.sum() == 1 and g.is_current.iloc[-1]
    assert len(v[v.symbol == "XRPUSDT"]) == 2  # the tick-size change created history
    # facts resolve to the version valid on the event date
    assert (
        one(
            con,
            """select count(*) from fact_trade f join dim_symbol d using (symbol_key)
                       where f.event_ts::date < d.valid_from or f.event_ts::date >= d.valid_to""",
        )
        == 0
    )


def test_point_in_time(env):
    cfg, con = env
    audit = (
        con.execute("select feature_set, violations from v_feature_audit")
        .df()
        .set_index("feature_set")
        .violations
    )
    assert audit["pit_v1"] == 0
    assert audit["naive_event_time_v0"] > 0  # the control must violate
    pit = ml.dataset(con, cfg, "pit")
    assert (pit.decision_ts <= pit.label_start).all()  # label starts after decision
    assert (
        pit.decision_ts >= pit.event_ts + pd.Timedelta(minutes=1)
    ).all()  # feature built on a closed bar
    naive = ml.dataset(con, cfg, "naive")
    assert (naive.decision_ts > naive.label_start).any() or (
        naive.label_start <= naive.decision_ts
    ).all()
    assert (naive.label_start <= naive.event_ts).all()  # naive label overlaps the feature bar


def test_idempotent_rebuild(tmp_path):
    # Rebuilding clears regime labels. Keep the shared analytics fixture intact
    # even when an assertion or warehouse step fails.
    cfg = Cfg(root=tmp_path, symbols=["BTCUSDT", "ETHUSDT", "XRPUSDT"], months=["2025-01"])
    synth.generate(cfg, days=8)
    tables = ("fact_bar_1m", "fact_trade", "dim_data_batch")
    with stage.connect(cfg) as con:
        con.execute("SET threads = 1")
        stage.run(con, cfg)
        warehouse.run(con, cfg)
        for table in tables:
            con.execute(f"CREATE TEMP TABLE before_{table} AS SELECT * FROM {table}")

        con.execute("SET threads = 2")
        assert stage.run(con, cfg) == 0
        warehouse.run(con, cfg)
        for table in tables:
            # Compare all columns and duplicate counts, independent of physical row order.
            diff = con.execute(f"""
                (SELECT * FROM before_{table} EXCEPT ALL SELECT * FROM {table})
                UNION ALL
                (SELECT * FROM {table} EXCEPT ALL SELECT * FROM before_{table})
                LIMIT 1
            """).fetchone()
            assert diff is None, f"{table} changed on rebuild, example row {diff}"


def test_hand_calculated_bar():
    con = duckdb.connect()
    con.execute("""create table v_trade_for_bars as select * from (values
      ('X',1,timestamp '2025-01-01 00:00:05',100.0,1.0,100.0,1.0),('X',2,timestamp '2025-01-01 00:00:15',101.0,2.0,202.0,2.0),
      ('X',3,timestamp '2025-01-01 00:00:25',100.0,1.0,100.0,-1.0),('X',4,timestamp '2025-01-01 00:00:35',102.0,3.0,306.0,3.0))
      t(symbol, trade_id, event_ts, price, qty, quote_volume_dummy, signed_qty)""")
    con.execute(
        "create or replace table v_trade_for_bars as select symbol, trade_id, event_ts, price, qty, price*qty quote_qty, signed_qty from v_trade_for_bars"
    )
    from quantlake.warehouse import build_bar_core

    build_bar_core(con)
    r = con.execute("select * from bar_core").df().iloc[0]
    assert (r.open, r.high, r.low, r.close, r.volume, r.trade_count) == (100, 102, 100, 102, 7, 4)
    assert r.ofi == pytest.approx((6 - 1) / 7)
    assert r.vwap == pytest.approx(708 / 7)
    assert r.realized_var == pytest.approx(
        np.log(101 / 100) ** 2 + np.log(100 / 101) ** 2 + np.log(102 / 100) ** 2
    )


def test_dashboard_views_match_sql(env):
    cfg, con = env
    v = (
        con.execute("select symbol, sum(volume) v from v_hour_weekday group by 1")
        .df()
        .set_index("symbol")
        .v
    )
    f = (
        con.execute(
            "select d.symbol, sum(volume) v from fact_bar_1m b join dim_symbol d using(symbol_key) group by 1"
        )
        .df()
        .set_index("symbol")
        .v
    )
    assert np.allclose(v.sort_index(), f.sort_index())


def test_all_analytical_queries_run(env):
    cfg, con = env
    res = queries.run_all(con, cfg, export=False)
    assert len(res) == 20
    empty = [name for name, df in res.items() if df.empty and name != "q19_anomaly_summary"]
    assert not empty, f"Unexpected empty queries {empty}"


def test_purged_walk_forward_has_no_overlap():
    ts = pd.date_range("2025-01-01", periods=3000, freq="min")
    gap = pd.Timedelta(minutes=12)
    folds = ml.purged_walk_forward(ts, 5, gap)
    assert len(folds) == 5
    for tr, va in folds:
        assert ts[tr].max() + gap <= ts[va].min()
        assert len(set(tr) & set(va)) == 0


def test_models_are_reproducible():
    rng = np.random.default_rng(0)
    X, y = rng.normal(size=(1500, 5)), rng.integers(0, 2, 1500)
    a = ml.GBC(42).fit(X, y).predict_proba(X)
    b = ml.GBC(42).fit(X, y).predict_proba(X)
    assert np.allclose(a, b)


def test_leakage_experiment_shows_inflation(env):
    cfg, con = env
    df = (
        con.execute("select algorithm, pipeline, rank_ic from v_leakage")
        .df()
        .pivot(index="algorithm", columns="pipeline", values="rank_ic")
    )
    assert (df["naive"] > df["pit"]).all()
