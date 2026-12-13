"""Build the SQL timing experiment and candle audit from a read-only warehouse."""

import hashlib
import os
import tempfile
from pathlib import Path

import duckdb


def database_path(cfg):
    return cfg.wh / "research.duckdb"


def report(cfg):
    path = database_path(cfg)
    if not path.is_file():
        raise SystemExit("Run the research step with the same QL_HOME first.")
    with duckdb.connect(str(path), read_only=True) as con:
        sql = (cfg.sql_dir / "research_report.sql").read_text(encoding="utf-8")
        for query in con.extract_statements(sql):
            print(con.execute(query).fetchdf().to_string(index=False), end="\n\n")


def build(cfg):
    if not cfg.db.is_file():
        raise FileNotFoundError(f"Build the QuantLake warehouse first: {cfg.db}")
    scripts = {
        p.stem: p.read_text(encoding="utf-8") for p in (cfg.sql_dir / "research").glob("*.sql")
    }
    target = database_path(cfg)
    with tempfile.TemporaryDirectory(dir=cfg.wh, prefix="research-build-") as folder:
        pending = Path(folder) / target.name
        with duckdb.connect(str(pending)) as con:
            con.execute("SET threads=1")
            con.execute("SET memory_limit='512MB'")
            con.execute("SET max_temp_directory_size='2GB'")
            path_sql = str(cfg.db.resolve()).replace("'", "''")
            con.execute(f"ATTACH '{path_sql}' AS source (READ_ONLY)")
            con.execute("BEGIN")
            con.execute(scripts["source"])
            symbols = con.sql("SELECT symbol FROM study_symbols ORDER BY symbol").fetchall()
            if not symbols:
                raise ValueError("The source contains no candle data.")
            for i, (symbol,) in enumerate(symbols):
                print(f"  SQL study: {symbol}", flush=True)
                con.execute("DELETE FROM current_symbol")
                con.execute("INSERT INTO current_symbol VALUES (?)", [symbol])
                con.execute(scripts["bars"])
                con.execute(scripts["panel"])
                con.execute(scripts["quality"])
                results = {
                    "study_panel": "SELECT * FROM candidate",
                    "quality_daily": """SELECT symbol, ts::DATE AS day, status, count(*) AS minutes
                                        FROM candle_check GROUP BY ALL""",
                    "quality_examples": "SELECT * FROM evidence",
                }
                for table, query in results.items():
                    statement = f"CREATE TABLE {table} AS " if i == 0 else f"INSERT INTO {table} "
                    con.execute(statement + query)
                for table in ("candidate", "evidence", "candle_check", "study_bars"):
                    con.execute(f"DROP TABLE {table}")

            con.execute(scripts["evaluation"])
            con.execute(
                "CREATE UNIQUE INDEX panel_key ON study_panel(symbol, entry_ts, horizon_min)"
            )
            if not con.execute("SELECT count(*) FROM study_panel WHERE status='scored'").fetchone()[
                0
            ]:
                raise ValueError(
                    "No matched, non-flat study samples. Inspect the source minute bars."
                )
            # Save the exact SQL alongside the measured results, including for dashboard inspection.
            con.execute(
                "CREATE TABLE study_sql(script VARCHAR PRIMARY KEY, sql_text VARCHAR, sha256 VARCHAR)"
            )
            con.executemany(
                "INSERT INTO study_sql VALUES (?, ?, ?)",
                [
                    (name, sql, hashlib.sha256(sql.encode()).hexdigest())
                    for name, sql in sorted(scripts.items())
                ],
            )
            con.execute("""CREATE TABLE run_info AS SELECT current_timestamp AS built_at, version() AS duckdb_version,
                min(entry_ts) AS first_entry, max(entry_ts) AS last_entry, count(DISTINCT symbol) AS symbols,
                count(*) AS candidate_horizons FROM study_panel""")
            con.execute("COMMIT")
        os.replace(pending, target)
    print(f"  Saved {target}", flush=True)
    return target
