from datetime import datetime

import duckdb
import pytest

from quantlake import reporting


@pytest.mark.parametrize(
    "start,end,grain",
    [
        ("2025-01-01", "2025-03-01", "month"),
        ("2025-01-31", "2025-02-02", "day"),
        ("2025-01-31T23:00", "2025-02-01T02:00", "hour"),
        ("2025-01-31T23:59", "2025-02-01T02:00", "minute"),
    ],
)
def test_calendar_alignment_controls_navigation(start, end, grain):
    assert reporting.route_for(datetime.fromisoformat(start), datetime.fromisoformat(end)) == grain


def test_weighted_price_and_empty_minutes():
    with duckdb.connect() as db:
        db.execute("""CREATE TEMP TABLE bars AS SELECT 'TEST' AS symbol, * FROM (VALUES
            (TIMESTAMP '2025-01-01 01:00',1,1,100,100),
            (TIMESTAMP '2025-01-01 01:01',1,4,600,150),
            (TIMESTAMP '2025-01-01 01:02',0,0,0,150)
        ) t(ts,trade_count,volume,quote_volume,close)""")

        def query(lo, hi):
            return reporting.totals(
                db, "minute", "TEST", datetime(2025, 1, 1, 1, lo), datetime(2025, 1, 1, 1, hi)
            )

        assert query(0, 3) == (3, 3, 2, 5, 700, 140, 150)
        assert query(2, 3) == (1, 1, 0, 0, 0, None, None)
