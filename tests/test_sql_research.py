"""Independent checks on time alignment, the AUC estimator, audit coverage and publication."""

import hashlib
from datetime import datetime, timedelta

import duckdb
import pytest
from sklearn.metrics import roc_auc_score

from quantlake import research
from quantlake.config import Cfg


@pytest.fixture
def study(tmp_path):
    cfg = Cfg(root=tmp_path)
    with duckdb.connect(str(cfg.db)) as c:
        c.execute("CREATE TABLE dim_symbol AS SELECT 1 symbol_key, 'TEST' symbol")
        c.execute("""CREATE TABLE dim_data_batch AS SELECT 1 batch_key, 'aggTrades' AS source,
            'TEST' symbol, 'test.zip' file_name, 'test' checksum, true checksum_verified,
            180 rows_raw, 180 rows_clean""")
        # Symmetric ups/downs and intentionally tied pressure scores.
        c.execute("""CREATE TABLE fact_bar_1m AS
            WITH x AS (SELECT i, TIMESTAMP '2025-01-01' + i*INTERVAL '1 minute' AS ts,
                100 + CASE WHEN (i//15)%2=0 THEN 1 ELSE -1 END AS last_price FROM range(180) t(i))
            SELECT 1 symbol_key, ts event_ts, ts+INTERVAL '1 minute' available_at,
            100 AS open, 101 high, 99 low, last_price AS close, 10 volume,
            ((i//30)%2)::DOUBLE AS ofi, false AS is_empty, 1 AS batch_key FROM x""")
        c.execute("""CREATE TABLE ref_kline_1m AS SELECT 'TEST' symbol, event_ts AS open_time,
            open, high, low, close, volume, batch_key FROM fact_bar_1m""")
        c.execute("""CREATE TABLE quarantine_trade(symbol VARCHAR, ts TIMESTAMP, batch_key INT,
            reason VARCHAR, qty DOUBLE)""")
        c.execute("DELETE FROM fact_bar_1m WHERE event_ts='2025-01-01 00:47'")
        c.execute("DELETE FROM ref_kline_1m WHERE open_time='2025-01-01 01:08'")
        c.execute("UPDATE ref_kline_1m SET volume=11 WHERE open_time='2025-01-01 01:11'")
        c.execute(
            "INSERT INTO quarantine_trade VALUES ('TEST','2025-01-01 01:11:05',1,'price_outlier',1)"
        )
        c.execute(
            "INSERT INTO ref_kline_1m SELECT * FROM ref_kline_1m WHERE open_time='2025-01-01 01:12'"
        )
    return cfg, research.build(cfg)


def test_matched_targets_and_gaps(study):
    _, path = study
    with duckdb.connect(str(path), read_only=True) as c:
        entry = datetime(2025, 1, 1, 0, 15)
        row = c.execute(
            """SELECT decision_ts, available_ts, early_ts, overlap_ts, exit_ts, entry_price, exit_price
            FROM study_panel WHERE entry_ts=? AND horizon_min=5""",
            [entry],
        ).fetchone()
        second = timedelta(seconds=1)
        assert row == (
            entry - second,
            entry - 59 * second,
            entry + second,
            entry + 61 * second,
            entry + 300 * second,
            100,
            99,
        )
        assert c.execute("""SELECT horizon_min, status FROM study_panel WHERE entry_ts='2025-01-01 00:45'
                            ORDER BY horizon_min""").fetchall() == [
            (1, "scored"),
            (5, "missing target minutes"),
            (15, "missing target minutes"),
        ]
        assert c.execute("SELECT count(*) FROM study_panel").fetchone()[0] == 12 * 3


def test_sql_auc_handles_ties_and_insufficient_weeks(study):
    _, path = study
    with duckdb.connect(str(path), read_only=True) as c:
        for arm, value in c.execute(
            "SELECT arm, auc FROM daily_auc WHERE horizon_min=5"
        ).fetchall():
            rows = c.execute(f"""SELECT exit_price>entry_price, {arm} FROM study_panel
                                WHERE horizon_min=5 AND status='scored'""").fetchall()
            labels, scores = zip(*rows)
            assert value == pytest.approx(roc_auc_score(labels, scores))
        assert c.execute(
            "SELECT paired_days, lower_95, bootstrap_replicates FROM primary_result"
        ).fetchone() == (1, None, 0)


def test_audit_includes_unmatched_rows_and_quarantine(study):
    _, path = study
    with duckdb.connect(str(path), read_only=True) as c:
        counts = dict(
            c.execute("SELECT status, sum(minutes) FROM quality_daily GROUP BY status").fetchall()
        )
        assert counts == {
            "match": 176,
            "duplicate reference": 1,
            "missing rebuilt candle": 1,
            "missing reference": 1,
            "volume difference": 1,
        }
        assert c.execute("""SELECT outlier_trades, unexplained_qty FROM quality_examples
            WHERE status='volume difference'""").fetchone() == (1, 0)


def test_duplicate_bar_preserves_previous_publication(study):
    cfg, path = study
    saved_digest = hashlib.sha256(path.read_bytes()).digest()
    with duckdb.connect(str(cfg.db)) as c:
        c.execute("INSERT INTO fact_bar_1m SELECT * FROM fact_bar_1m LIMIT 1")
    with pytest.raises(duckdb.Error):
        research.build(cfg)
    assert hashlib.sha256(path.read_bytes()).digest() == saved_digest


def test_week_resampling_uses_paired_days_and_equal_symbol_weights(tmp_path):
    cfg = Cfg(root=tmp_path)
    with duckdb.connect() as c:
        c.execute("CREATE TABLE study_symbols AS SELECT * FROM (VALUES ('A'), ('B')) s(symbol)")
        # A's overlapping score is perfect, B's is reversed, both available scores are tied.
        # B has twice as many observations and only one outcome class on day zero.
        c.execute("""CREATE TABLE study_panel AS SELECT symbol,
            TIMESTAMP '2025-01-06' + i*INTERVAL '7 days' + j*INTERVAL '15 minutes' AS entry_ts,
            5 AS horizon_min, 100 AS entry_price,
            CASE WHEN symbol='B' AND i=0 THEN 101 WHEN j%2=0 THEN 99 ELSE 101 END AS exit_price,
            0 AS available_score, 0 AS early_score,
            CASE WHEN symbol='A' THEN j%2 ELSE 1-j%2 END AS overlap_score, 'scored' AS status
            FROM study_symbols, range(9) dates(i), range(4) slots(j)
            WHERE symbol='B' OR j<2""")
        c.execute((cfg.sql_dir / "research" / "evaluation.sql").read_text())
        assert c.execute("""SELECT paired_days, weeks, available_auc, overlap_auc, lower_95, upper_95,
                            bootstrap_replicates FROM primary_result""").fetchone() == (
            8,
            8,
            0.5,
            0.5,
            0,
            0,
            2000,
        )
