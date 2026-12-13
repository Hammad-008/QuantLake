"""Exercise all benchmark query shapes against three temporary trades."""

import duckdb

from quantlake import benchmark
from quantlake.config import Cfg


def test_small_rowstore_matches_duckdb_result_sizes(tmp_path, monkeypatch):
    monkeypatch.delenv("QL_PG_DSN", raising=False)
    cfg = Cfg(root=tmp_path)
    with duckdb.connect(config={"threads": 1}) as db:
        db.execute("CREATE TABLE dim_symbol AS SELECT 1 symbol_key, 'BTCUSDT' symbol")
        db.execute("""CREATE TABLE fact_trade AS
            SELECT 1 symbol_key, trade_id, event_ts, price::DOUBLE AS price, qty::DOUBLE AS qty
            FROM (VALUES
                (10, TIMESTAMP '2025-01-01 00:01:00', 100., 2.),
                (11, TIMESTAMP '2025-01-01 00:01:01', 102., 1.),
                (12, TIMESTAMP '2025-01-01 01:02:00', 105., 3.)
            ) t(trade_id, event_ts, price, qty)""")
        benchmark.run(db, cfg)
        sizes = db.execute("""SELECT query, COUNT(DISTINCT engine), MIN(rows_returned),
            MAX(rows_returned) FROM bench_result GROUP BY query ORDER BY query""").fetchall()
        assert sizes == [(name, 2, n, n) for name, n in zip(benchmark.Q, (1, 2, 1, 2))]
