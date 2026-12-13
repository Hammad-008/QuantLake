from datetime import datetime, timedelta

import duckdb
import numpy as np
import pytest

from quantlake import insights, reporting
from quantlake.config import Cfg
from quantlake.temporal import TemporalNet
from quantlake.vol_forecasts import replay_checkpoint


def test_temporal_gradients_match_numerical_derivative():
    rng = np.random.default_rng(3)
    net = TemporalNet(2, 3, width=3)
    x, ctx = rng.normal(size=(4, 18, 2)), rng.normal(size=(4, 3))
    net.params = [p.astype(float) for p in net.params]
    y = np.array([1, -0.5, 1.3, 0.2])
    pred, cache = net.forward(x, ctx)
    grads = net.gradients(cache, pred - y)
    for param, grad in zip(net.params, grads):
        i = np.unravel_index(np.abs(grad).argmax(), grad.shape)
        v = param[i]
        param[i] = v + 1e-6
        hi = np.mean((net.forward(x, ctx)[0] - y) ** 2)
        param[i] = v - 1e-6
        lo = np.mean((net.forward(x, ctx)[0] - y) ** 2)
        param[i] = v
        assert grad[i] == pytest.approx((hi - lo) / 2e-6, abs=1e-6)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    cfg = Cfg(root=tmp_path_factory.mktemp("insights"))
    with duckdb.connect(str(cfg.db)) as c:
        c.execute("""CREATE TABLE dim_symbol AS SELECT 1 symbol_key,'BTCUSDT' symbol;
            CREATE TABLE dim_data_batch AS SELECT 1 batch_key,'aggTrades' AS source,'BTCUSDT' symbol,
                'example.zip' file_name,'abc' checksum,true checksum_verified,14400 rows_clean;
            CREATE TABLE fact_bar_1m AS WITH grid AS (
                SELECT TIMESTAMP '2025-01-01' + i*INTERVAL '1 minute' AS ts,i FROM range(14400) t(i))
            SELECT 1 symbol_key,ts AS event_ts,ts+INTERVAL '1 minute' AS available_at,1 batch_key,
                   100.0 AS open,101.0 AS high,99.0 AS low,100.0 AS close,i+1.0 AS quote_volume,
                   1.0 AS volume,1 AS trade_count,cos(i) AS ofi,.001*(1+i%11) AS ret_1m,false AS is_empty FROM grid;
            CREATE TABLE quarantine_trade AS SELECT 'BTCUSDT' symbol,TIMESTAMP '2025-01-09 01:00:02' ts,
                1 trade_id,110.0 price,2.0 qty,1 batch_key,'price_outlier' reason;
            CREATE TABLE ref_kline_1m AS SELECT 'BTCUSDT' symbol,TIMESTAMP '2025-01-09 01:00' open_time,
                1 batch_key,110.0 high,99.0 low,3.0 volume""")
    return cfg, insights.build(cfg)


def test_targets_rules_and_lineage(built):
    cfg, path = built
    with duckdb.connect(str(path), read_only=True) as c:
        hr = datetime(2025, 1, 3, 5)
        decision, start, end, actual = c.execute(
            """SELECT decision_ts,target_start,target_end,actual
            FROM forecast_cohort WHERE hr=?""",
            [hr],
        ).fetchone()
        assert decision < start and end - start == timedelta(hours=1)
        first = int((start - datetime(2025, 1, 1)).total_seconds() // 60)
        expected = sum((0.001 * (1 + i % 11)) ** 2 for i in range(first, first + 60))
        assert float(actual) == pytest.approx(expected)
        assert (
            c.execute("""SELECT count(*) FROM forecast_cohort,split_dates WHERE
            (split='train' AND target_end>validation_start) OR (split='test' AND decision_ts<test_start)""").fetchone()
            == (0,)
        )
        assert c.execute(
            "SELECT count(*) FROM hour_lineage WHERE file_name='example.zip'"
        ).fetchone() == (240,)
        assert c.execute("SELECT sum(trades) FROM activity_rollup WHERE monthly=1").fetchone() == (
            14400,
        )
        assert c.execute("SELECT restored_matches FROM cleaning_minutes").fetchone() == (True,)
        assert c.execute("SELECT relaxed FROM adaptive_cleaning").fetchone() == (False,)
        assert c.execute("SELECT count(DISTINCT model) FROM fact_hour_forecast").fetchone() == (5,)
        sample = c.execute("""SELECT h.minute_returns,h.minute_activity,h.minute_pressure,f.rv,f.rv4,f.rv24,
            p.prediction,n.weights_and_scalers FROM fact_hour_forecast p JOIN forecast_cohort f USING(symbol,hr)
            JOIN fact_market_hour h USING(symbol,hr) JOIN neural_checkpoints n USING(symbol,model)
            WHERE p.split='test' AND p.model='TCN price + activity' LIMIT 1""").fetchone()
        returns = np.array(sample[0], dtype="float32")
        raw = np.stack((returns, abs(returns), sample[1], sample[2]), axis=1).astype("float32")[
            None
        ]
        expected = replay_checkpoint(
            sample[7], raw, np.log(np.array(sample[3:6], dtype=float))[None]
        )[0]
        assert expected == pytest.approx(sample[6], rel=1e-5, abs=1e-10)
        rates = c.execute("""SELECT t.future_volatile,quantile_cont(actual,.8) FROM forecast_cohort c
            JOIN rule_thresholds t USING(symbol) WHERE split='train' GROUP BY t.future_volatile""").fetchone()
        assert rates[0] == pytest.approx(rates[1])


def test_incremental_correction_and_failure_preserve_grain(built):
    cfg, path = built
    insights.build(cfg)
    with duckdb.connect(str(path), read_only=True) as c:
        assert c.execute("SELECT count(*) FROM builds").fetchone() == (1,)
    with duckdb.connect(str(cfg.db)) as source:
        source.execute("""INSERT INTO dim_data_batch VALUES
            (2,'aggTrades','BTCUSDT','corrected-day.zip','def',true,1442);
            UPDATE fact_bar_1m SET batch_key=2 WHERE event_ts::DATE='2025-01-05'""")
        source.execute("UPDATE fact_bar_1m SET trade_count=3 WHERE event_ts='2025-01-05 10:05'")
    with pytest.raises(ValueError, match="Source candles changed"):
        reporting.warehouse_query(
            cfg, "BTCUSDT", datetime(2025, 1, 5, 10, 5), datetime(2025, 1, 5, 10, 6)
        )
    insights.build(cfg)
    with duckdb.connect(str(path), read_only=True) as c:
        assert c.execute(
            "SELECT refreshed_days FROM builds ORDER BY run_id DESC LIMIT 1"
        ).fetchone() == (1,)
        assert c.execute(
            "SELECT trades FROM fact_market_hour WHERE hr='2025-01-05 10:00'"
        ).fetchone() == (62,)
        assert c.execute("SELECT sum(trades) FROM activity_rollup WHERE monthly=1").fetchone() == (
            14402,
        )
        for build, expected in [(1, 14400), (2, 14402)]:
            assert c.execute(
                "SELECT trades FROM report_as_of(?) WHERE grain='month'", [build]
            ).fetchone() == (expected,)
        assert c.execute(
            "SELECT count(*) FROM report_period_versions WHERE build_id=2"
        ).fetchone() == (2,)
        source_change = c.execute("""SELECT change_kind, old_archives::JSON->0->>'file_name',
                new_archives::JSON->0->>'checksum',old_fingerprint<>new_fingerprint
            FROM report_source_changes WHERE build_id=2""").fetchall()
        assert source_change == [("bars changed", "example.zip", "def", True)]
    with duckdb.connect(str(cfg.db)) as source:
        source.execute("""CREATE TABLE saved_day AS SELECT * FROM fact_bar_1m WHERE event_ts::DATE='2025-01-01';
            DELETE FROM fact_bar_1m WHERE event_ts::DATE='2025-01-01'""")
    insights.build(cfg)
    with duckdb.connect(str(path), read_only=True) as c:
        day = " WHERE grain='day' AND period_start='2025-01-01'"
        assert c.execute("SELECT trades FROM report_as_of(2)" + day).fetchall() == [(1440,)]
        assert c.execute("SELECT trades FROM report_as_of(3)" + day).fetchall() == []
        assert c.execute(
            "SELECT change_kind FROM report_source_changes WHERE build_id=3"
        ).fetchall() == [("removed",)]
    with duckdb.connect(str(cfg.db)) as source:
        source.execute("INSERT INTO fact_bar_1m SELECT * FROM saved_day")
        source.execute("UPDATE dim_data_batch SET checksum='def-updated' WHERE batch_key=2")
    insights.build(cfg)
    with duckdb.connect(str(path), read_only=True) as c:
        assert c.execute("SELECT trades FROM report_as_of(4)" + day).fetchall() == [(1440,)]
        assert c.execute("""SELECT change_kind FROM report_source_changes WHERE build_id=4
            ORDER BY day""").fetchall() == [("added",), ("archive metadata changed",)]
    with duckdb.connect(str(cfg.db)) as source:
        source.execute("INSERT INTO fact_bar_1m SELECT * FROM fact_bar_1m LIMIT 1")
    with pytest.raises(duckdb.Error):
        insights.build(cfg)
    with duckdb.connect(str(path), read_only=True) as c:
        assert c.execute("SELECT count(*) FROM builds").fetchone() == (4,)
        assert c.execute("SELECT max(build_id) FROM report_source_changes").fetchone() == (4,)
