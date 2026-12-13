"""Storage-design benchmark: DuckDB over partitioned Parquet (columnar) vs a conventional indexed row store.
Row store = PostgreSQL when QL_PG_DSN is set, otherwise SQLite (so the benchmark always runs). Results go to bench_* tables."""

import os
import sqlite3
import statistics
import time

import pandas as pd

from .config import Cfg

Q = {  # {HR}/{MN}: integer bucket expressions that differ per engine
    "B1 totals per symbol": "SELECT symbol, count(*), sum(qty), avg(price) FROM {t} GROUP BY symbol",
    "B2 hourly VWAP per symbol": "SELECT symbol, {HR} h, sum(price*qty)/sum(qty) FROM {t} GROUP BY symbol, {HR}",
    "B3 one symbol, one day": "SELECT count(*), sum(qty), max(price) FROM {t} WHERE symbol='BTCUSDT' AND ts >= {d0} AND ts < {d0}+86400",
    "B4 busiest 10 minutes": "SELECT {MN} m, sum(qty) v FROM {t} GROUP BY {MN} ORDER BY v DESC LIMIT 10",
}


def _dir_size(p):
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def _time(fn, reps=3):
    ts = []
    for _ in range(reps):
        t = time.perf_counter()
        n = len(fn())
        ts.append(time.perf_counter() - t)
    return statistics.median(ts), n


def run(con, cfg: Cfg):
    con.execute("""create or replace view bench_trade as select d.symbol, f.trade_id, epoch(f.event_ts)::bigint ts, f.price, f.qty
                   from fact_trade f join dim_symbol d using (symbol_key)""")
    d0 = con.execute("select min(ts) from bench_trade where symbol='BTCUSDT'").fetchone()[0]
    d0 = d0 - d0 % 86400
    res, storage = [], []
    # --- columnar
    for name, sql in Q.items():
        s = sql.format(t="bench_trade", HR="(ts // 3600)", MN="(ts // 60)", d0=d0)
        sec, n = _time(lambda query=s: con.execute(query).fetchall())
        res.append(("duckdb_parquet", name, sec, n))
    storage.append(("duckdb_parquet", _dir_size(cfg.fact_trade_dir)))
    # --- row store
    dsn = os.environ.get("QL_PG_DSN")
    if dsn:
        import psycopg

        eng, rc = "postgresql", psycopg.connect(dsn, autocommit=True)
        cur = rc.cursor()
        cur.execute(
            "CREATE TEMP TABLE bench_trade(symbol text, trade_id bigint, ts bigint, price double precision, qty double precision) ON COMMIT PRESERVE ROWS"
        )
        loaded, next_report = 0, 25_000_000
        load_started = time.perf_counter()
        with cur.copy("COPY bench_trade FROM STDIN") as cp:
            for b in con.sql("select * from bench_trade").to_arrow_reader(200_000):
                frame = b.to_pandas()
                for row in frame.itertuples(index=False, name=None):
                    cp.write_row(row)
                loaded += len(frame)
                if loaded >= next_report:
                    print(
                        f"  postgresql row-store loaded {loaded:,} rows ({time.perf_counter() - load_started:.0f}s)",
                        flush=True,
                    )
                    next_report = (loaded // 25_000_000 + 1) * 25_000_000
        cur.execute("CREATE INDEX ON bench_trade(symbol, ts)")
        cur.execute("ANALYZE bench_trade")

        def run_q(query):
            def fetch():
                cur.execute(query)
                return cur.fetchall()

            return fetch

        cur.execute("select pg_total_relation_size('bench_trade')")
        storage.append((eng, cur.fetchone()[0]))
    else:
        eng, path = "sqlite_rowstore", cfg.wh / "bench_rowstore.sqlite"
        if path.exists():
            path.unlink()
        rc = sqlite3.connect(path)
        # This baseline is a rebuildable benchmark artifact. Disable journaling
        # for the bulk load so a hundreds-of-millions-row copy does not write a
        # second full-size rollback journal.
        rc.execute("PRAGMA journal_mode=OFF")
        rc.execute("PRAGMA synchronous=OFF")
        rc.execute(
            "CREATE TABLE bench_trade(symbol TEXT, trade_id INTEGER, ts INTEGER, price REAL, qty REAL)"
        )
        loaded, next_report = 0, 25_000_000
        load_started = time.perf_counter()
        for b in con.sql("select * from bench_trade").to_arrow_reader(200_000):
            frame = b.to_pandas()
            rc.executemany("INSERT INTO bench_trade VALUES (?,?,?,?,?)", frame.values.tolist())
            loaded += len(frame)
            if loaded >= next_report:
                print(
                    f"  sqlite row-store loaded {loaded:,} rows ({time.perf_counter() - load_started:.0f}s)",
                    flush=True,
                )
                next_report = (loaded // 25_000_000 + 1) * 25_000_000
        rc.execute("CREATE INDEX ix ON bench_trade(symbol, ts)")
        rc.commit()
        rc.execute("ANALYZE")

        def run_q(query):
            return lambda: rc.execute(query).fetchall()

        storage.append((eng, path.stat().st_size))
    for name, sql in Q.items():
        s = sql.format(t="bench_trade", HR="(ts / 3600)", MN="(ts / 60)", d0=d0)
        sec, n = _time(run_q(s))
        res.append((eng, name, sec, n))
    rc.close()
    df = pd.DataFrame(res, columns=["engine", "query", "seconds", "rows_returned"])
    st = pd.DataFrame(storage, columns=["engine", "bytes"])
    con.register("br", df)
    con.execute("create or replace table bench_result as select * from br")
    con.unregister("br")
    con.register("bs", st)
    con.execute("create or replace table bench_storage as select * from bs")
    con.unregister("bs")
    piv = df.pivot(index="query", columns="engine", values="seconds")
    piv["speedup_x"] = piv[eng] / piv["duckdb_parquet"]
    print(piv.round(4).to_string())
    print(st.to_string(index=False))
    return piv
