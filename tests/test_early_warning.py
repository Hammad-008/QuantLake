"""Focused regression checks for the Colab experiment. Uses isolated in-memory or temporary inputs."""

from types import SimpleNamespace

import duckdb
import numpy as np
import pandas as pd
import pytest

from quantlake.early_warning.panel import SYMBOLS, load_panel, make_folds, standardize
from quantlake.early_warning.patterns import mine
from quantlake.early_warning.scoring import calibrate_and_score


def calendar(days):
    hrs = pd.date_range("2025-01-01", periods=24 * days, freq="h")
    return SimpleNamespace(
        hours=hrs,
        decisions=hrs + pd.Timedelta(hours=1, seconds=1),
        starts=hrs + pd.Timedelta(hours=1, minutes=1),
        ends=hrs + pd.Timedelta(hours=2, minutes=1),
        default_test=pd.Timestamp("2025-03-01"),
    )


def test_split_purges_boundaries_and_fits_scale_on_training_only():
    panel = calendar(110)
    folds = list(make_folds(panel, 3))
    tests = []
    for fold in folds:
        for left, right in (("train", "tune"), ("tune", "calibrate"), ("calibrate", "test")):
            assert panel.ends[fold[left]].max() <= panel.decisions[fold[right]].min()
        tests.extend(fold["test"])
    assert len(tests) == len(set(tests))
    x = np.arange(100, dtype="float32")[:, None]
    z, mean, _ = standardize(x, np.arange(5), (0,))
    assert mean.item() == 2 and z[-1, 0] == 12


def test_sql_rejects_missing_preceding_hours_and_late_peer(tmp_path):
    database = tmp_path / "insights.duckdb"
    with duckdb.connect(str(database)) as db:
        db.execute("""CREATE TABLE split_dates AS SELECT DATE '2025-01-01' AS first_day,
            DATE '2025-01-02' AS end_day,DATE '2025-01-01' AS test_start;
            CREATE TABLE builds AS SELECT 1 AS run_id""")
        db.execute(
            """CREATE TABLE fact_market_hour AS
            SELECT symbol,hr,hr+INTERVAL '1 hour 1 second' AS decision_ts,60 AS minutes,
                   60 AS returns_seen,0 AS empty_minutes,1.0 AS rv,12.0 AS turnover,10 AS open,
                   11 AS close,repeat([0.01::FLOAT],60) AS minute_returns,
                   repeat([1.0::FLOAT],60) AS minute_activity,repeat([0.2::FLOAT],60) AS minute_pressure
            FROM unnest(?) AS s(symbol) CROSS JOIN generate_series(TIMESTAMP '2025-01-01',
                 TIMESTAMP '2025-01-01 05:00',INTERVAL '1 hour') AS h(hr)""",
            [list(SYMBOLS)],
        )
        db.execute("""DELETE FROM fact_market_hour WHERE symbol='ETHUSDT' AND hr='2025-01-01 03:00';
            CREATE TABLE forecast_cohort AS SELECT symbol,hr,decision_ts,rv,rv AS rv4,rv AS rv24,
                turnover,2 AS trades,.01 AS hour_return,.02 AS actual,
                hr+INTERVAL '1 hour 1 minute' AS target_start,hr+INTERVAL '2 hours 1 minute' AS target_end
                FROM fact_market_hour;
            UPDATE forecast_cohort SET decision_ts=target_start+INTERVAL '1 second'
                WHERE symbol='BTCUSDT' AND hr='2025-01-01 02:00'""")
    panel = load_panel(database)
    assert list(panel.hours.hour) == [1, 5]
    assert panel.minute.shape == (2, 5, 4, 60)
    assert (panel.decisions <= panel.starts).all()


def test_frozen_patterns_and_order_controls():
    panel = calendar(25)
    rng = np.random.default_rng(7)
    n = len(panel.hours)
    ctx = rng.normal(size=(n, 5, 11)).astype("float32")
    ctx[1:, :, 7:11] = ctx[:-1, :, [0, 3, 5, 6]]
    signal = (ctx[:, :, 8] > 0.7) & (ctx[:, :, 5] < -0.7)
    panel.context = ctx
    panel.actual = rng.uniform(0.1, 0.5, size=(n, 5)) + signal
    indices = dict(train=np.arange(400), test=np.arange(430, n))
    _, features, limits, rules, stability = mine(panel, indices)
    assert set(stability.direction) == {"selected", "reverse"}
    selected = rules[rules.feature_slot.notna()].iloc[0]
    assert (
        features[
            indices["train"],
            SYMBOLS.index(selected.target),
            SYMBOLS.index(selected.first_coin),
            int(selected.feature_slot),
        ].sum()
        == selected.matches
    )
    panel.actual[indices["test"]] += 100
    _, again, new_limits, new_rules, _ = mine(panel, indices)
    np.testing.assert_array_equal(features, again)
    pd.testing.assert_frame_equal(limits, new_limits)
    pd.testing.assert_frame_equal(rules, new_rules)


def test_alert_budget_runs_in_time_order_and_resets_by_week():
    panel = calendar(20)
    n = len(panel.hours)
    panel.actual = np.ones((n, 5))
    y = np.tile((np.arange(n) % 4 == 0)[:, None], (1, 5))
    indices = dict(calibrate=np.arange(100), test=np.arange(100, n))
    scores = {key: np.full((len(idx), 5), 0.25) for key, idx in indices.items()}
    pred, _ = calibrate_and_score(panel, y, indices, scores, "prevalence", 1, "fixed")
    for _, group in pred.groupby(["symbol", "week"]):
        assert group.alert.sum() == min(len(group), 10)
        assert group.alert.iloc[:10].all() and not group.alert.iloc[10:].any()


def test_own_coin_network_cannot_read_peer_activity():
    torch = pytest.importorskip("torch")
    from quantlake.early_warning.neural import WarningNet, historical_graph, peer_mask

    torch.manual_seed(4)
    graph = historical_graph(np.random.default_rng(8).normal(size=(200, 5)))
    np.testing.assert_allclose(graph.sum(axis=1), 1, rtol=1e-6)
    assert np.all(np.count_nonzero(graph, axis=1) == 2) and np.all(graph.diagonal() == 0)
    net = WarningNet(
        dict(model="TCN", width=8, channels=4, context=11, slots=2), peer_mask("own", 5), graph
    ).eval()
    x, ctx, rules = torch.randn(3, 5, 4, 60), torch.randn(3, 5, 11), torch.randn(3, 5, 5, 2)
    with torch.no_grad():
        before = net(x, ctx, rules)
        x[:, 1:] += 20
        ctx[:, 1:] -= 10
        rules[:, 0, 1:] += 10
        after = net(x, ctx, rules)
    torch.testing.assert_close(before[:, 0], after[:, 0])


def test_graph_training_returns_replayable_probabilities():
    torch = pytest.importorskip("torch")
    from quantlake.early_warning.neural import WarningNet, historical_graph, peer_mask, train_net

    rng = np.random.default_rng(17)
    x, ctx, rules = (
        rng.normal(size=shape).astype("float32")
        for shape in [(40, 5, 4, 60), (40, 5, 11), (40, 5, 5, 2)]
    )
    graph = historical_graph(ctx[:20, :, 6])
    y = (ctx[:, :, 0] > 0).astype("float32")
    parts = dict(
        train=np.arange(20),
        tune=np.arange(20, 26),
        calibrate=np.arange(26, 33),
        test=np.arange(33, 40),
    )
    scores, checkpoint = train_net(
        "GNN", "all", (x, ctx, rules), y, parts, graph, 11, torch.device("cpu"), 1
    )
    restored = WarningNet(checkpoint["parameters"], peer_mask("all", 5), graph)
    restored.load_state_dict(checkpoint["state_dict"])
    restored.eval()
    with torch.no_grad():
        replay = torch.sigmoid(
            restored(*(torch.from_numpy(a[parts["test"]]) for a in (x, ctx, rules)))
        )
    np.testing.assert_allclose(scores["test"], replay.numpy(), rtol=1e-6)
