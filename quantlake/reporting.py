"""Read published warehouse measures, check their rollups and inspect revisions."""

import calendar
from contextlib import contextmanager
from datetime import datetime, timedelta
from math import isclose
from statistics import median
from time import perf_counter

import duckdb


def month_bounds(month):
    if not month:
        raise ValueError("Supply a UTC calendar month with --month YYYY-MM.")
    start = datetime.strptime(month, "%Y-%m")
    return start, start + timedelta(days=calendar.monthrange(start.year, start.month)[1])


def route_for(start, end):
    if end <= start or any(t.tzinfo or t.second or t.microsecond for t in (start, end)):
        raise ValueError("Use increasing UTC minute boundaries without a timezone suffix.")
    if start.minute or end.minute:
        return "minute"
    if start.hour or end.hour:
        return "hour"
    if start.day != 1 or end.day != 1:
        return "day"
    return "month"


@contextmanager
def reader(cfg, with_source=False):
    path = cfg.wh / "insights.duckdb"
    if not path.exists():
        raise ValueError("Publish the reporting mart with run_pipeline.py insights first.")
    with duckdb.connect(config={"threads": 1, "memory_limit": "512MB"}) as db:
        for name, file in [("mart", path)] + ([("src", cfg.db)] if with_source else []):
            escaped = str(file.resolve()).replace("'", "''")
            db.execute(f"ATTACH '{escaped}' AS {name} (READ_ONLY)")
        if not db.execute("""SELECT count(*) FROM information_schema.tables
                WHERE table_catalog='mart' AND table_name='report_period_versions'""").fetchone()[
            0
        ]:
            raise ValueError("Refresh with run_pipeline.py insights to enable versioned reporting.")
        if with_source:
            db.execute((cfg.sql_dir / "insights" / "bar_input.sql").read_text(encoding="utf-8"))
        db.execute("USE mart")
        db.execute("BEGIN")
        yield db


def check_minutes(db, symbol, start, end):
    # Minute queries read the original candle table. Verify the days touched still match publication.
    mismatch = db.execute(
        """WITH live AS (
            SELECT * FROM source_day_inventory WHERE symbol=$symbol AND day BETWEEN $lo AND $hi
        ), published AS (
            SELECT * FROM mart.load_days WHERE symbol=$symbol AND day BETWEEN $lo AND $hi
        )
        SELECT day FROM live l FULL JOIN published p USING(symbol,day)
        WHERE (l.minutes,l.fingerprint) IS DISTINCT FROM (p.minutes,p.fingerprint) LIMIT 1""",
        {"symbol": symbol, "lo": start.date(), "hi": (end - timedelta(minutes=1)).date()},
    ).fetchone()
    if mismatch:
        raise ValueError(
            f"Source candles changed on {mismatch[0]}. Refresh with run_pipeline.py insights."
        )


# Normalize each physical source to the same measures. The selected query reads one grain.
SOURCES = {
    "minute": """SELECT ts, 1 AS minutes, trade_count AS trades, volume AS base_volume,
        quote_volume AS quote_turnover, close AS closing FROM bars WHERE symbol=$symbol""",
    "hour": """SELECT hr AS ts, minutes,trades,base_volume,turnover AS quote_turnover,close AS closing
        FROM mart.fact_market_hour WHERE symbol=$symbol""",
    "day": """SELECT day AS ts, minutes,trades,base_volume,quote_turnover,closing
        FROM mart.activity_rollup WHERE monthly=0 AND symbol=$symbol""",
    "month": """SELECT month AS ts, minutes,trades,base_volume,quote_turnover,closing
        FROM mart.activity_rollup WHERE monthly=1 AND symbol=$symbol""",
}


def totals(db, grain, symbol, start, end):
    sql = f"""SELECT count(*) AS input_rows,coalesce(sum(minutes),0) AS minutes,
          coalesce(sum(trades),0) AS trades,sum(base_volume) AS base_volume,
          sum(quote_turnover) AS turnover,turnover/nullif(sum(base_volume),0) AS vwap,
          arg_max(closing,ts) FILTER (WHERE trades>0) AS last_trade_price
        FROM ({SOURCES[grain]}) facts WHERE ts >= $start AND ts < $end"""
    return db.execute(sql, {"symbol": symbol, "start": start, "end": end}).fetchone()


def raw_totals(db, symbol, start, end):
    # Literal partition keys allow the external Parquet reader to skip unrelated coin files.
    keys = db.execute("SELECT symbol_key FROM src.dim_symbol WHERE symbol=?", [symbol]).fetchall()
    if not keys:
        raise ValueError(f"Unknown symbol {symbol}.")
    partitions = ",".join(str(int(row[0])) for row in keys)
    return db.execute(
        f"""SELECT count(*) AS input_rows, NULL AS minutes,count(*) AS trades,
            fsum(qty) AS base_volume,fsum(quote_qty) AS turnover,turnover/nullif(fsum(qty),0) AS vwap,
            arg_max(price, (date_trunc('minute',event_ts),trade_id)) AS last_trade_price
        FROM src.fact_trade WHERE symbol_key IN ({partitions})
          AND date_key BETWEEN ? AND ? AND event_ts>=? AND event_ts<?""",
        [
            int(start.strftime("%Y%m%d")),
            int((end - timedelta(minutes=1)).strftime("%Y%m%d")),
            start,
            end,
        ],
    ).fetchone()


def warehouse_query(cfg, symbol, start, end):
    grain = route_for(start, end)
    with reader(cfg, with_source=grain == "minute") as db:
        if grain == "minute":
            check_minutes(db, symbol, start, end)
        rows, minutes, trades, base, turnover, vwap, last = totals(db, grain, symbol, start, end)
    possible = (end - start) // timedelta(minutes=1)
    print(f"{symbol} | {start} to {end} UTC (end excluded)")
    print(
        f"Selected {grain} grain | input rows {rows:,} | {minutes:,}/{possible:,} calendar minutes present"
    )
    if minutes:
        print(
            f"Aggregate trades {trades:,} | coin volume {base:,.8f} | quote turnover {turnover:,.4f}"
        )
        print(f"Volume-weighted average price {vwap} | last traded price {last}")
    else:
        print("No published observations in this range.")


def verify_month(cfg, symbol, month, repetitions=3):
    start, end = month_bounds(month)
    grains = ["trade", "minute", "hour", "day", "month"]
    times = {grain: [] for grain in grains}
    answers = {}
    with reader(cfg, with_source=True) as db:
        check_minutes(db, symbol, start, end)
        for run in range(repetitions):
            # Alternate order so the monthly path does not always follow a trade scan.
            for grain in grains if run % 2 == 0 else reversed(grains):
                tick = perf_counter()
                if grain == "trade":
                    result = raw_totals(db, symbol, start, end)
                else:
                    result = totals(db, grain, symbol, start, end)
                times[grain].append(perf_counter() - tick)
                answers[grain] = result
    raw = answers["trade"]
    if not raw[2]:
        raise ValueError(f"No accepted aggregate trades for {symbol} in {month}.")
    print(
        f"{symbol} | {month} UTC | median query time across {repetitions} runs on one DuckDB worker"
    )
    print(
        "Grain      Input rows       Trades       Coin quantity      Quote turnover           VWAP      Last price     Time (ms)"
    )
    for grain in grains:
        rows, minutes, trades, base, turnover, vwap, last = answers[grain]
        print(
            f"{grain:7} {rows:13,} {trades:12,} {base:19,.6f} {turnover:19,.2f} {vwap:14,.6f} {last:15,.6f} {1000 * median(times[grain]):13,.3f}"
        )
        if grain == "trade":
            continue
        if minutes != (end - start) // timedelta(minutes=1):
            raise ValueError(f"{grain} does not cover the full calendar month.")
        if (
            trades != raw[2]
            or last != raw[6]
            or any(
                value is None or not isclose(value, expected, rel_tol=1e-9, abs_tol=1e-8)
                for value, expected in zip((base, turnover, vwap), raw[3:6])
            )
        ):
            raise ValueError(f"Reconciliation failed at {grain} grain.")
    print(
        "PASS | Counts and last prices match exactly. Volumes and VWAP match within floating-point tolerance."
    )
    return answers


def show_history(cfg, symbol, month, as_of=None):
    start, end = month_bounds(month)
    with reader(cfg) as db:
        baseline, latest = (
            db.execute("""SELECT (SELECT min(build_id) FROM mart.report_period_versions),
            (SELECT max(run_id) FROM mart.builds)""").fetchone()
        )
        build = latest if as_of is None else as_of
        if (
            build < baseline
            or not db.execute("SELECT 1 FROM mart.builds WHERE run_id=?", [build]).fetchone()
        ):
            raise ValueError(
                f"Select a recorded build from {baseline} through {latest}. Version history starts at {baseline}."
            )
        print(f"{symbol} | {month} UTC | as of build {build} | first versioned build {baseline}")
        row = db.execute(
            """SELECT build_id AS last_revision,minutes,trades,base_volume,quote_turnover,vwap,closing
            FROM mart.report_as_of(?) WHERE symbol=? AND grain='month' AND period_start=?""",
            [build, symbol, start.date()],
        ).fetchdf()
        print(row.to_string(index=False) if not row.empty else "No published month at this build.")
        for title, sql, args in [
            (
                "Published monthly revisions",
                """SELECT build_id,removed,trades,base_volume,quote_turnover,closing
                FROM mart.report_period_versions WHERE symbol=? AND grain='month' AND period_start=?
                AND build_id<=? ORDER BY build_id""",
                [symbol, start.date(), build],
            ),
            (
                "Changed source days and recorded archives",
                """SELECT build_id,change_kind,count(*) AS days,
                min(day) AS first_day,max(day) AS last_day,old_archives,new_archives FROM mart.report_source_changes
                WHERE symbol=? AND day>=? AND day<? AND build_id<=?
                GROUP BY build_id,change_kind,old_archives,new_archives ORDER BY build_id,first_day""",
                [symbol, start.date(), end.date(), build],
            ),
        ]:
            print(f"\n{title}")
            print(db.execute(sql, args).fetchdf().to_string(index=False))
